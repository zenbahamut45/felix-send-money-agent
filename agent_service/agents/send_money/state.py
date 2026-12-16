"""Transfer draft: the agent's internal state and the deterministic rules over it.

Design rule: the LLM decides *what the user meant*; this module decides *what
is valid, what is missing and what to ask next*. Nothing here calls a model,
so every rule is unit-testable and the flow cannot drift between runs.

The draft lives in ADK session state under ``STATE_KEY`` as plain JSON, so it
survives across turns, is persisted by whatever SessionService ADK is
configured with, and is visible to any client through the session REST API.
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field

from . import catalog

STATE_KEY = "transfer"

FIELD_ORDER = ("beneficiary", "country", "amount", "delivery_method")
FIELD_LABELS = {
    "beneficiary": "Recipient",
    "country": "Destination country",
    "amount": "Amount",
    "delivery_method": "Delivery method",
}

Status = Literal["collecting", "ready_for_review", "confirmed", "cancelled"]


class BeneficiaryRef(BaseModel):
    full_name: str
    id: str | None = None  # set when it's a saved beneficiary
    country: str | None = None  # saved beneficiaries are tied to a country
    preferred_method: str | None = None

    @property
    def saved(self) -> bool:
        return self.id is not None


class Option(BaseModel):
    id: str
    label: str


class Clarification(BaseModel):
    field: str
    question: str
    options: list[Option] = Field(default_factory=list)


class Correction(BaseModel):
    field: str
    old: Any
    new: Any


class TransferDraft(BaseModel):
    beneficiary: BeneficiaryRef | None = None
    country: str | None = None
    amount: float | None = None
    amount_currency: str = catalog.SOURCE_CURRENCY
    delivery_method: str | None = None
    pending_clarification: Clarification | None = None
    status: Status = "collecting"
    corrections: list[Correction] = Field(default_factory=list)
    confirmation: dict | None = None


class UpdateResult(BaseModel):
    applied: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


# --------------------------------------------------------------------------
# Persistence helpers (session state <-> model)
# --------------------------------------------------------------------------


def load(state: Any) -> TransferDraft:
    raw = state.get(STATE_KEY) if state is not None else None
    return TransferDraft.model_validate(raw) if raw else TransferDraft()


def save(state: Any, draft: TransferDraft) -> None:
    # Assigning (not mutating) is what makes ADK record a state_delta.
    state[STATE_KEY] = draft.model_dump(mode="json")


# --------------------------------------------------------------------------
# Derived views
# --------------------------------------------------------------------------


def _corridor(draft: TransferDraft) -> catalog.Corridor | None:
    return catalog.CORRIDORS.get(draft.country) if draft.country else None


def send_amount_usd(draft: TransferDraft) -> float | None:
    """Amount in USD the sender pays out (before fee), if computable."""
    if draft.amount is None:
        return None
    if draft.amount_currency == catalog.SOURCE_CURRENCY:
        return round(draft.amount, 2)
    corridor = _corridor(draft)
    if corridor and corridor.currency == draft.amount_currency:
        return round(draft.amount / corridor.fx_rate, 2)
    return None


def quote(draft: TransferDraft) -> dict | None:
    corridor = _corridor(draft)
    send_usd = send_amount_usd(draft)
    if corridor is None or send_usd is None:
        return None
    receive = round(send_usd * corridor.fx_rate, 2)
    return {
        "send_amount": send_usd,
        "send_currency": catalog.SOURCE_CURRENCY,
        "fee": corridor.fee_usd,
        "total_charged": round(send_usd + corridor.fee_usd, 2),
        "fx_rate": corridor.fx_rate,
        "receive_amount": receive,
        "receive_currency": corridor.currency,
    }


def missing_fields(draft: TransferDraft) -> list[str]:
    missing = []
    if draft.beneficiary is None:
        missing.append("beneficiary")
    if draft.country is None:
        missing.append("country")
    if draft.amount is None:
        missing.append("amount")
    if draft.delivery_method is None:
        missing.append("delivery_method")
    return missing


def next_step(draft: TransferDraft) -> dict:
    """Single source of truth for 'what should the agent do next'."""
    if draft.status == "confirmed":
        return {"action": "done", "hint": "Transfer is confirmed. Offer to start a new one."}
    if draft.status == "cancelled":
        return {"action": "done", "hint": "Transfer was cancelled. Offer to start a new one."}
    if draft.pending_clarification:
        c = draft.pending_clarification
        return {"action": "clarify", "field": c.field, "hint": c.question}

    missing = missing_fields(draft)
    if not missing:
        return {"action": "review_and_confirm", "hint": "Show the summary and ask the user to confirm."}

    field_name = missing[0]
    step = {"action": f"ask_{field_name}", "field": field_name}
    corridor = _corridor(draft)
    if field_name == "beneficiary":
        step["hint"] = "Ask who they are sending money to."
    elif field_name == "country":
        step["hint"] = "Ask which country the money is going to."
        step["options"] = [c.name for c in catalog.CORRIDORS.values()]
    elif field_name == "amount":
        step["hint"] = "Ask how much they want to send (USD, or the recipient's local currency)."
    elif field_name == "delivery_method" and corridor:
        step["hint"] = "Ask how the recipient should receive the money."
        step["options"] = [catalog.DELIVERY_METHODS[m]["label"] for m in corridor.delivery_methods]
        if draft.beneficiary and draft.beneficiary.preferred_method in corridor.delivery_methods:
            step["suggestion"] = catalog.DELIVERY_METHODS[draft.beneficiary.preferred_method]["label"]
    return step


def public_view(draft: TransferDraft) -> dict:
    """Compact, model- and UI-friendly snapshot of the draft."""
    corridor = _corridor(draft)
    method = draft.delivery_method
    return {
        "status": draft.status,
        "collected": {
            "beneficiary": draft.beneficiary.full_name if draft.beneficiary else None,
            "beneficiary_is_saved_contact": draft.beneficiary.saved if draft.beneficiary else None,
            "country": corridor.name if corridor else None,
            "amount": None if draft.amount is None else f"{draft.amount:,.2f} {draft.amount_currency}",
            "delivery_method": catalog.DELIVERY_METHODS[method]["label"] if method else None,
        },
        "missing": missing_fields(draft),
        "pending_clarification": draft.pending_clarification.model_dump() if draft.pending_clarification else None,
        "next_step": next_step(draft),
        "quote": quote(draft),
        "corrections_made": len(draft.corrections),
        # Present once submitted, so the reference number is grounded state.
        "confirmation": draft.confirmation,
    }


# --------------------------------------------------------------------------
# Mutations
# --------------------------------------------------------------------------

_CURRENCY_WORDS = {
    "usd": "USD", "$": "USD", "dollar": "USD", "dollars": "USD", "us dollars": "USD", "dolares": "USD",
    "mxn": "MXN", "gtq": "GTQ", "quetzal": "GTQ", "quetzales": "GTQ", "hnl": "HNL", "lempira": "HNL",
    "lempiras": "HNL", "cop": "COP", "dop": "DOP",
}


def _resolve_currency(raw: str, draft: TransferDraft) -> tuple[str | None, str | None]:
    """Returns (iso_code, error)."""
    key = catalog.normalize(raw)
    if key in _CURRENCY_WORDS:
        return _CURRENCY_WORDS[key], None
    if key in {"peso", "pesos"}:
        corridor = _corridor(draft)
        if corridor and corridor.currency in {"MXN", "COP", "DOP"}:
            return corridor.currency, None
        return None, "'Pesos' is ambiguous until the destination country is known (MXN, COP or DOP). Ask which country, or record the amount in USD."
    if len(key) == 3 and key.upper() in {c.currency for c in catalog.CORRIDORS.values()}:
        return key.upper(), None
    return None, f"Unsupported currency '{raw}'. Amounts can be in USD or the recipient's local currency."


def _record(draft: TransferDraft, field_name: str, old: Any, new: Any) -> None:
    if old is not None and old != new:
        draft.corrections.append(Correction(field=field_name, old=old, new=new))


def _check_limits(draft: TransferDraft, amount: float, currency: str, method: str | None) -> str | None:
    probe = draft.model_copy(update={"amount": amount, "amount_currency": currency})
    usd = send_amount_usd(probe)
    if usd is None:
        return None  # can't check until country is known; re-checked then
    if usd < catalog.MIN_SEND_USD:
        return f"Minimum transfer is {catalog.MIN_SEND_USD:.2f} USD."
    if usd > catalog.MAX_SEND_USD:
        return f"Maximum per transfer is {catalog.MAX_SEND_USD:,.2f} USD (this is about {usd:,.2f} USD)."
    cap = catalog.DELIVERY_METHODS.get(method or "", {}).get("max_usd")
    if cap and usd > cap:
        return f"{catalog.DELIVERY_METHODS[method]['label']} is limited to {cap:,.2f} USD per transfer."
    return None


def _apply_country(draft: TransferDraft, raw: str, result: UpdateResult) -> None:
    corridor = catalog.find_corridor(raw)
    if corridor is None:
        supported = ", ".join(c.name for c in catalog.CORRIDORS.values())
        result.errors.append(f"We don't send to '{raw}'. Supported countries: {supported}.")
        return
    if draft.country == corridor.code:
        return
    _record(draft, "country", _corridor(draft).name if draft.country else None, corridor.name)
    draft.country = corridor.code
    result.applied.append("country")

    # Cascade: anything that depended on the old country is re-validated.
    ben = draft.beneficiary
    if ben and ben.saved and ben.country != corridor.code:
        result.notes.append(
            f"{ben.full_name} is a saved recipient in {catalog.CORRIDORS[ben.country].name}, "
            f"so they were removed. Ask who should receive the money in {corridor.name}."
        )
        draft.beneficiary = None
    if draft.delivery_method and draft.delivery_method not in corridor.delivery_methods:
        label = catalog.DELIVERY_METHODS[draft.delivery_method]["label"]
        result.notes.append(f"{label} isn't available in {corridor.name}, so the delivery method was cleared.")
        draft.delivery_method = None
    if draft.amount is not None and draft.amount_currency not in {catalog.SOURCE_CURRENCY, corridor.currency}:
        result.notes.append(
            f"The amount was in {draft.amount_currency}, which doesn't match {corridor.name}. Ask for the amount again."
        )
        draft.amount = None
        draft.amount_currency = catalog.SOURCE_CURRENCY
    elif draft.amount is not None:
        err = _check_limits(draft, draft.amount, draft.amount_currency, draft.delivery_method)
        if err:
            result.notes.append(f"The previous amount is no longer valid: {err} Ask for a new amount.")
            draft.amount = None


def _set_beneficiary(draft: TransferDraft, ben: BeneficiaryRef, result: UpdateResult) -> None:
    _record(draft, "beneficiary", draft.beneficiary.full_name if draft.beneficiary else None, ben.full_name)
    draft.beneficiary = ben
    draft.pending_clarification = None
    result.applied.append("beneficiary")
    if ben.saved and draft.country != ben.country:
        if draft.country is None:
            result.notes.append(f"Country set to {catalog.CORRIDORS[ben.country].name} from the saved recipient.")
        else:
            result.notes.append(
                f"{ben.full_name} receives in {catalog.CORRIDORS[ben.country].name}, so the country was updated."
            )
        _apply_country(draft, ben.country, result)


_NAME_WITH_HINT = re.compile(r"^(?P<name>.*?)\s*\((?P<hint>[^)]*)\)\s*$")
_VALID_NEW_NAME = re.compile(r"^[^\W\d_]+(?:[ '\-][^\W\d_]+)+$")


def _apply_beneficiary(draft: TransferDraft, raw: str, result: UpdateResult) -> None:
    raw = raw.strip()

    # A saved-recipient id (the clarification options carry these) is exact.
    by_id = catalog.get_beneficiary(raw)
    if by_id:
        matches = [by_id]
    else:
        # "John Rivera (Honduras)" — echoing an option label — is a name plus
        # a country hint, not a new recipient called "John Rivera (Honduras)".
        hint_country = None
        if m := _NAME_WITH_HINT.match(raw):
            raw = m.group("name").strip()
            corridor = catalog.find_corridor(m.group("hint"))
            hint_country = corridor.code if corridor else None
        matches = catalog.search_beneficiaries(raw)

        # Narrow ambiguous matches with what we know: the hint, then the draft's country.
        for code in (hint_country, draft.country):
            if len(matches) > 1 and code:
                in_country = [b for b in matches if b.country == code]
                if len(in_country) == 1:
                    result.notes.append(
                        f"Matched {in_country[0].full_name} as the only '{raw}' in {catalog.CORRIDORS[code].name}."
                    )
                    matches = in_country

    if len(matches) == 1:
        m = matches[0]
        _set_beneficiary(
            draft,
            BeneficiaryRef(full_name=m.full_name, id=m.id, country=m.country, preferred_method=m.preferred_method),
            result,
        )
        return

    if len(matches) > 1:
        draft.pending_clarification = Clarification(
            field="beneficiary",
            question=f"More than one saved recipient matches '{raw}'. Ask which one they mean.",
            options=[Option(id=m.id, label=f"{m.full_name} ({catalog.CORRIDORS[m.country].name})") for m in matches],
        )
        result.notes.append("Recipient is ambiguous; clarification needed before continuing.")
        return

    # No saved match: treat as a new recipient, but require a plausible full name.
    if len(raw.split()) < 2 or not _VALID_NEW_NAME.match(raw):
        draft.pending_clarification = Clarification(
            field="beneficiary",
            question=f"'{raw}' isn't a saved recipient. Ask for their full name (first and last) as it appears on their ID.",
        )
        result.notes.append("New recipient needs a full name.")
        return
    _set_beneficiary(draft, BeneficiaryRef(full_name=" ".join(w.capitalize() for w in raw.split())), result)
    result.notes.append(f"{draft.beneficiary.full_name} is a new recipient (not in saved contacts).")


def _apply_amount(draft: TransferDraft, amount: float, currency: str | None, result: UpdateResult) -> None:
    if amount <= 0:
        result.errors.append("Amount must be greater than zero.")
        return
    iso = catalog.SOURCE_CURRENCY
    if currency:
        iso, err = _resolve_currency(currency, draft)
        if err:
            result.errors.append(err)
            return
    corridor = _corridor(draft)
    if corridor and iso not in {catalog.SOURCE_CURRENCY, corridor.currency}:
        result.errors.append(f"For {corridor.name}, amounts can be in USD or {corridor.currency}, not {iso}.")
        return
    err = _check_limits(draft, amount, iso, draft.delivery_method)
    if err:
        result.errors.append(err)
        return
    old = None if draft.amount is None else f"{draft.amount:,.2f} {draft.amount_currency}"
    _record(draft, "amount", old, f"{amount:,.2f} {iso}")
    draft.amount, draft.amount_currency = float(amount), iso
    result.applied.append("amount")


def _apply_delivery_method(draft: TransferDraft, raw: str, result: UpdateResult) -> None:
    code = catalog.find_delivery_method(raw)
    if code is None:
        labels = ", ".join(m["label"] for m in catalog.DELIVERY_METHODS.values())
        result.errors.append(f"Unknown delivery method '{raw}'. Options: {labels}.")
        return
    corridor = _corridor(draft)
    if corridor and code not in corridor.delivery_methods:
        labels = ", ".join(catalog.DELIVERY_METHODS[m]["label"] for m in corridor.delivery_methods)
        result.errors.append(
            f"{catalog.DELIVERY_METHODS[code]['label']} isn't available in {corridor.name}. Available: {labels}."
        )
        return
    if draft.amount is not None:
        err = _check_limits(draft, draft.amount, draft.amount_currency, code)
        if err:
            result.errors.append(err)
            return
    old = catalog.DELIVERY_METHODS[draft.delivery_method]["label"] if draft.delivery_method else None
    _record(draft, "delivery_method", old, catalog.DELIVERY_METHODS[code]["label"])
    draft.delivery_method = code
    result.applied.append("delivery_method")


def apply_updates(
    draft: TransferDraft,
    *,
    beneficiary: str | None = None,
    country: str | None = None,
    amount: float | None = None,
    currency: str | None = None,
    delivery_method: str | None = None,
) -> UpdateResult:
    """Apply any subset of field values. Order matters: country first so it
    can disambiguate the recipient and gate delivery methods; amount before
    delivery method so cash-pickup limits are checked against the new amount."""
    result = UpdateResult()
    if draft.status in ("confirmed", "cancelled"):
        result.errors.append(f"This transfer is already {draft.status}. Start a new transfer to make changes.")
        return result

    if country:
        _apply_country(draft, country, result)
    if beneficiary:
        _apply_beneficiary(draft, beneficiary, result)
    if amount is not None:
        _apply_amount(draft, amount, currency, result)
    elif currency:
        result.errors.append("A currency was given without an amount.")
    if delivery_method:
        _apply_delivery_method(draft, delivery_method, result)

    draft.status = "ready_for_review" if not missing_fields(draft) and not draft.pending_clarification else "collecting"
    return result


def confirm(draft: TransferDraft) -> tuple[dict | None, str | None]:
    """Finalize a complete draft. Returns (confirmation, error)."""
    if draft.status == "confirmed":
        return draft.confirmation, None
    if draft.status != "ready_for_review":
        missing = ", ".join(FIELD_LABELS[f] for f in missing_fields(draft)) or "a pending clarification"
        return None, f"Transfer isn't complete yet. Still needed: {missing}."
    corridor = _corridor(draft)
    q = quote(draft)
    if q is None:
        return None, "Couldn't price this transfer; re-check the amount and country."
    ben = draft.beneficiary
    draft.confirmation = {
        "reference": f"FLX-{uuid.uuid4().hex[:8].upper()}",
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "status": "submitted",
        "beneficiary": {"name": ben.full_name, "saved_contact_id": ben.id},
        "destination": {"country": corridor.name, "country_code": corridor.code},
        "delivery": {
            "method": draft.delivery_method,
            "label": catalog.DELIVERY_METHODS[draft.delivery_method]["label"],
            "eta": catalog.DELIVERY_METHODS[draft.delivery_method]["eta"],
        },
        "amounts": q,
    }
    draft.status = "confirmed"
    return draft.confirmation, None
