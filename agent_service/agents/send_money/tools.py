"""ADK function tools. Thin adapters: read the draft from session state, call
the pure rules in ``state.py``, write the draft back, and return a snapshot
that tells the model exactly what changed and what to do next."""

from __future__ import annotations

from typing import Optional

from google.adk.tools.tool_context import ToolContext

from . import catalog
from . import state as st


def update_transfer(
    tool_context: ToolContext,
    beneficiary: Optional[str] = None,
    country: Optional[str] = None,
    amount: Optional[float] = None,
    currency: Optional[str] = None,
    delivery_method: Optional[str] = None,
) -> dict:
    """Record or correct any transfer details the user has mentioned.

    Call this every time the user provides or changes a detail, passing ONLY
    the fields they mentioned in this message. Calling it again with a new
    value is how corrections are made (e.g. "actually send it to Guatemala").

    Args:
        beneficiary: Recipient name exactly as the user said it (e.g. "John",
            "Maria Lopez"). To resolve a pending clarification, pass the `id`
            of the option the user picked (e.g. "ben_002").
        country: Destination country name (e.g. "Mexico").
        amount: Numeric amount to send, no symbols (e.g. 200 or 5000).
        currency: Currency of the amount if the user stated one: an ISO code
            (USD, MXN, GTQ, HNL, COP, DOP) or a word like "pesos". Omit to mean USD.
        delivery_method: How the recipient gets the money, e.g. "bank deposit",
            "cash pickup" or "mobile wallet".

    Returns:
        applied/errors/notes for this call, plus the full transfer snapshot
        including `missing` fields and the `next_step` to take.
    """
    draft = st.load(tool_context.state)
    if draft.status in ("confirmed", "cancelled"):
        # Any new details after a finished transfer begin a fresh one.
        draft = st.TransferDraft()
    result = st.apply_updates(
        draft,
        beneficiary=beneficiary,
        country=country,
        amount=amount,
        currency=currency,
        delivery_method=delivery_method,
    )
    st.save(tool_context.state, draft)
    return {**result.model_dump(), "transfer": st.public_view(draft)}


def get_transfer_status(tool_context: ToolContext) -> dict:
    """Return the current transfer snapshot without changing anything.

    Use when the user asks what has been entered so far, or to re-check state.
    """
    return st.public_view(st.load(tool_context.state))


def get_corridor_info(country: Optional[str] = None) -> dict:
    """Answer questions about where we send money, rates, fees, delivery
    options and limits. Read-only; does not change the transfer.

    Args:
        country: A destination country to get details for. Omit to list all
            supported countries.
    """
    if not country:
        return {
            "supported_countries": [c.name for c in catalog.CORRIDORS.values()],
            "limits_usd": {"min": catalog.MIN_SEND_USD, "max": catalog.MAX_SEND_USD},
        }
    corridor = catalog.find_corridor(country)
    if corridor is None:
        return {"error": f"We don't send to '{country}'.", "supported_countries": [c.name for c in catalog.CORRIDORS.values()]}
    return {
        "country": corridor.name,
        "currency": corridor.currency,
        "fx_rate": f"1 USD = {corridor.fx_rate} {corridor.currency}",
        "fee_usd": corridor.fee_usd,
        "delivery_methods": [
            {
                "method": catalog.DELIVERY_METHODS[m]["label"],
                "eta": catalog.DELIVERY_METHODS[m]["eta"],
                **({"max_usd": catalog.DELIVERY_METHODS[m]["max_usd"]} if "max_usd" in catalog.DELIVERY_METHODS[m] else {}),
            }
            for m in corridor.delivery_methods
        ],
        "limits_usd": {"min": catalog.MIN_SEND_USD, "max": catalog.MAX_SEND_USD},
    }


def confirm_transfer(tool_context: ToolContext) -> dict:
    """Submit the transfer. ONLY call after you have shown the user the full
    summary and they have explicitly said yes (e.g. "yes", "confirm", "send it").
    """
    draft = st.load(tool_context.state)
    confirmation, error = st.confirm(draft)
    st.save(tool_context.state, draft)
    if error:
        return {"error": error, "transfer": st.public_view(draft)}
    return {"confirmation": confirmation}


def cancel_transfer(tool_context: ToolContext) -> dict:
    """Cancel the in-progress transfer when the user says they no longer want
    to send money. Details mentioned later start a fresh transfer."""
    draft = st.load(tool_context.state)
    if draft.status == "confirmed":
        return {"error": "This transfer was already submitted and can't be cancelled here."}
    draft.status = "cancelled"
    draft.pending_clarification = None
    st.save(tool_context.state, draft)
    return {"status": "cancelled"}


def start_new_transfer(tool_context: ToolContext) -> dict:
    """Discard everything and start a brand-new transfer (e.g. "start over",
    or "send another one" after a confirmation)."""
    draft = st.TransferDraft()
    st.save(tool_context.state, draft)
    return {"transfer": st.public_view(draft)}


ALL_TOOLS = [
    update_transfer,
    get_transfer_status,
    get_corridor_info,
    confirm_transfer,
    cancel_transfer,
    start_new_transfer,
]
