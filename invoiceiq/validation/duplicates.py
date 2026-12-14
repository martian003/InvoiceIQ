"""Within-workspace duplicate candidate detection with explicit contradictions."""

import re
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, Field
from rapidfuzz.fuzz import ratio, token_sort_ratio

from invoiceiq.semantic.models import InvoiceData
from invoiceiq.validation.finance import decimal_value

MATCH_FIELDS = (
    "invoice_number",
    "invoice_date",
    "vendor_name",
    "vendor_tax_id",
    "currency",
    "grand_total",
)
MATCH_ITEM_FIELDS = ("sku", "description", "quantity", "total")


class DuplicateClass(StrEnum):
    """Strength of detected duplicate evidence."""

    EXACT = "exact_file_duplicate"
    STRONG = "strong_business_candidate"
    POSSIBLE = "possible_duplicate"
    NONE = "no_duplicate_detected"
    INSUFFICIENT = "insufficient_evidence"


class DuplicateCandidate(BaseModel):
    """A potential duplicate pair and its comparison evidence."""

    document_id: str
    classification: DuplicateClass
    criteria: list[str] = Field(default_factory=list)
    indicators: dict[str, float] = Field(default_factory=dict)
    conflicts: list[str] = Field(default_factory=list)
    explanation: str


class DuplicateReport(BaseModel):
    """Candidates retained for human comparison."""

    classification: DuplicateClass
    candidates: list[DuplicateCandidate] = Field(default_factory=list)


@dataclass(frozen=True)
class DuplicateInput:
    """One current invoice and evidence already available locally."""

    id: str
    sha256: str
    invoice: InvoiceData
    raw_text: str = ""


def _normalize(value: object) -> str:
    return re.sub(r"[^\w]", "", str(value or "").casefold())


def _value(document: DuplicateInput, key: str):
    field = document.invoice.fields.get(key)
    return field.value if field else None


def _items(document: DuplicateInput) -> str:
    parts = []
    for item in document.invoice.items:
        for key in MATCH_ITEM_FIELDS:
            field = item.fields.get(key)
            if field and field.value is not None:
                parts.append(str(field.value).casefold())
    return " ".join(parts)[:4000]


def _similarity(a: str, b: str) -> float:
    return round(token_sort_ratio(a, b), 2) if a and b else 0


def compare_pair(
    left: DuplicateInput, right: DuplicateInput
) -> DuplicateCandidate | None:
    """Return a candidate only when independent clues overcome normal template similarity."""
    if left.sha256 and left.sha256 == right.sha256:
        return DuplicateCandidate(
            document_id=right.id,
            classification=DuplicateClass.EXACT,
            criteria=["Identical SHA-256"],
            explanation="File contents match exactly.",
        )
    values = {key: (_value(left, key), _value(right, key)) for key in MATCH_FIELDS}
    invoice_ids = [_normalize(value) for value in values["invoice_number"]]
    tax_ids = [_normalize(value) for value in values["vendor_tax_id"]]
    vendors = [_normalize(value) for value in values["vendor_name"]]
    id_score = ratio(*invoice_ids) if all(invoice_ids) else 0
    vendor_score = ratio(*vendors) if all(vendors) else 0
    tax_equal = all(tax_ids) and tax_ids[0] == tax_ids[1]
    if all(tax_ids) and not tax_equal:
        return None
    if not tax_equal and all(vendors) and vendor_score < 75:
        return None
    left_date, right_date = values["invoice_date"]
    left_currency, right_currency = values["currency"]
    # Document template overlap cannot override known currency conflicts.
    if left_currency and right_currency and left_currency != right_currency:
        return None
    date_equal = bool(left_date and right_date and str(left_date) == str(right_date))
    currency_equal = bool(left_currency and left_currency == right_currency)
    a, b = map(decimal_value, values["grand_total"])
    amount_equal = a is not None and b is not None and abs(a - b) <= Decimal("0.01")
    text = _similarity(
        left.raw_text[:6500].casefold(), right.raw_text[:6500].casefold()
    )
    items = _similarity(_items(left), _items(right))
    exact_id = id_score == 100
    vendor_match = tax_equal or vendor_score >= 88
    strong = (
        vendor_match and exact_id and (date_equal or (currency_equal and amount_equal))
    )
    near = vendor_match and (
        (exact_id and (text >= 87 or items >= 86 or amount_equal))
        or (
            id_score >= 82
            and date_equal
            and amount_equal
            and currency_equal
            and (items >= 80 or text >= 92)
        )
        or (
            not all(invoice_ids)
            and date_equal
            and amount_equal
            and currency_equal
            and items >= 92
            and text >= 92
        )
    )
    if not strong and not near:
        return None
    criteria = [
        label
        for label, passed in (
            ("Vendor tax identifier", tax_equal),
            ("Vendor name", vendor_score >= 88),
            ("Invoice identifier", exact_id),
            ("Invoice date", date_equal),
            ("Currency", currency_equal),
            ("Grand total", amount_equal),
            ("Item text similarity", items >= 86),
            ("Document text similarity", text >= 87),
        )
        if passed
    ]
    conflicts = [
        label
        for label, disagrees in (
            ("Invoice identifiers differ", all(invoice_ids) and not exact_id),
            ("Invoice dates differ", left_date and right_date and not date_equal),
            (
                "Grand totals differ",
                a is not None and b is not None and not amount_equal,
            ),
            ("Vendor names differ", all(vendors) and vendor_score < 88),
        )
        if disagrees
    ]
    if conflicts:
        strong = False
    classification = DuplicateClass.STRONG if strong else DuplicateClass.POSSIBLE
    return DuplicateCandidate(
        document_id=right.id,
        classification=classification,
        criteria=criteria,
        indicators={
            "identifier": id_score,
            "vendor": vendor_score,
            "text": text,
            "items": items,
        },
        conflicts=conflicts,
        explanation="Compare the shared business evidence and any conflicting values before a decision.",
    )


def detect_duplicates(
    document: DuplicateInput, peers: list[DuplicateInput]
) -> DuplicateReport:
    """Check all peers in the active session and return the strongest classification."""
    candidates = [
        candidate
        for peer in peers
        if peer.id != document.id and (candidate := compare_pair(document, peer))
    ]
    ranking = {
        DuplicateClass.EXACT: 0,
        DuplicateClass.STRONG: 1,
        DuplicateClass.POSSIBLE: 2,
    }
    candidates.sort(key=lambda item: (ranking[item.classification], item.document_id))
    comparable = bool(
        _value(document, "invoice_number")
        and (_value(document, "vendor_name") or _value(document, "vendor_tax_id"))
    )
    classification = (
        candidates[0].classification
        if candidates
        else DuplicateClass.NONE
        if comparable
        else DuplicateClass.INSUFFICIENT
    )
    return DuplicateReport(classification=classification, candidates=candidates)
