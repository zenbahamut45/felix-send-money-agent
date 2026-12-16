"""Mock reference data: corridors, delivery methods, saved beneficiaries.

Everything here is simulated, as the assignment allows. In production these
would be lookups against pricing, compliance and contacts services. Keeping
them in one module makes the swap obvious.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field

SOURCE_CURRENCY = "USD"
MIN_SEND_USD = 1.0
MAX_SEND_USD = 2999.0

DELIVERY_METHODS: dict[str, dict] = {
    "bank_deposit": {
        "label": "Bank deposit",
        "eta": "within 1 business day",
        "aliases": ["bank", "bank account", "deposit", "account", "transfer", "bank transfer", "deposito", "depósito"],
    },
    "cash_pickup": {
        "label": "Cash pickup",
        "eta": "within minutes",
        "aliases": ["cash", "pickup", "pick up", "cash pick up", "efectivo", "retiro"],
        "max_usd": 1500.0,
    },
    "mobile_wallet": {
        "label": "Mobile wallet",
        "eta": "within minutes",
        "aliases": ["wallet", "mobile", "phone", "app", "billetera"],
    },
}


@dataclass(frozen=True)
class Corridor:
    code: str
    name: str
    currency: str
    fx_rate: float  # units of local currency per 1 USD (mocked)
    fee_usd: float
    delivery_methods: tuple[str, ...]
    aliases: tuple[str, ...] = field(default_factory=tuple)


CORRIDORS: dict[str, Corridor] = {
    c.code: c
    for c in [
        Corridor("MX", "Mexico", "MXN", 18.45, 2.99, ("bank_deposit", "cash_pickup", "mobile_wallet"), ("mexico", "mex", "mx")),
        Corridor("GT", "Guatemala", "GTQ", 7.72, 3.99, ("bank_deposit", "cash_pickup"), ("guatemala", "gt", "guate")),
        Corridor("HN", "Honduras", "HNL", 24.95, 3.99, ("bank_deposit", "cash_pickup"), ("honduras", "hn")),
        Corridor("SV", "El Salvador", "USD", 1.0, 3.49, ("bank_deposit", "cash_pickup"), ("el salvador", "salvador", "sv")),
        Corridor("CO", "Colombia", "COP", 4012.50, 4.49, ("bank_deposit", "mobile_wallet"), ("colombia", "co")),
        Corridor("DO", "Dominican Republic", "DOP", 60.10, 3.99, ("bank_deposit", "cash_pickup"), ("dominican republic", "republica dominicana", "dr", "do", "rd")),
    ]
}


@dataclass(frozen=True)
class Beneficiary:
    id: str
    full_name: str
    country: str
    preferred_method: str


# Saved recipients for the (single, mocked) sender. Deliberately includes two
# "John"s and two "Maria"s so first-name-only requests are ambiguous.
SAVED_BENEFICIARIES: tuple[Beneficiary, ...] = (
    Beneficiary("ben_001", "John Martinez", "MX", "bank_deposit"),
    Beneficiary("ben_002", "John Rivera", "HN", "cash_pickup"),
    Beneficiary("ben_003", "Maria Lopez", "MX", "mobile_wallet"),
    Beneficiary("ben_004", "María Fernanda Ruiz", "CO", "bank_deposit"),
    Beneficiary("ben_005", "Carlos Mendoza", "GT", "cash_pickup"),
)


def normalize(text: str) -> str:
    """Lowercase, strip accents and surrounding punctuation/whitespace."""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return " ".join(text.lower().replace(".", " ").replace(",", " ").split())


def find_corridor(raw: str) -> Corridor | None:
    key = normalize(raw)
    for corridor in CORRIDORS.values():
        if key == normalize(corridor.name) or key in corridor.aliases or key == corridor.code.lower():
            return corridor
    return None


def find_delivery_method(raw: str) -> str | None:
    key = normalize(raw).replace("-", " ").replace("_", " ")
    for code, meta in DELIVERY_METHODS.items():
        if key == code.replace("_", " ") or key == normalize(meta["label"]) or key in meta["aliases"]:
            return code
    return None


def search_beneficiaries(raw: str) -> list[Beneficiary]:
    """Token-prefix match over saved beneficiaries.

    "john" -> both Johns; "john rivera" -> exactly one; "maria" -> both Marias
    (accent-insensitive).
    """
    query = normalize(raw).split()
    if not query:
        return []
    matches = []
    for ben in SAVED_BENEFICIARIES:
        tokens = normalize(ben.full_name).split()
        if all(any(tok.startswith(q) for tok in tokens) for q in query):
            matches.append(ben)
    return matches


def get_beneficiary(ben_id: str) -> Beneficiary | None:
    return next((b for b in SAVED_BENEFICIARIES if b.id == ben_id), None)
