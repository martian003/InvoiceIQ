"""Explicit review transitions, immutable extraction snapshots and session audit events."""

import re
from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, Field

from invoiceiq.extraction.models import Status
from invoiceiq.semantic.models import (
    FieldStatus,
    InvoiceData,
    InvoiceField,
    InvoiceItem,
    InvoiceResult,
    Value,
)
from invoiceiq.semantic.normalize import clean, invoice_date, money
from invoiceiq.validation.duplicates import (
    DuplicateCandidate,
    DuplicateInput,
    DuplicateReport,
    detect_duplicates,
)
from invoiceiq.validation.models import CheckContext, Policy, Severity, ValidationReport
from invoiceiq.validation.service import validate


class ReviewState(StrEnum):
    """Review lifecycle distinct from PDF/OCR processing status."""

    AWAITING = "awaiting_validation"
    VALIDATED = "validation_completed"
    NEEDS = "needs_review"
    UNDER = "under_review"
    READY = "ready_for_approval"
    APPROVED = "approved"
    REJECTED = "rejected"
    DUPLICATE = "duplicate_confirmed"
    FAILED = "processing_failed"


_TERMINAL = {ReviewState.APPROVED, ReviewState.REJECTED, ReviewState.DUPLICATE}
_MONEY = {
    "subtotal",
    "discount",
    "discount_rate",
    "shipping",
    "additional_charges",
    "taxable_amount",
    "total_tax",
    "grand_total",
    "amount_paid",
    "amount_due",
    "quantity",
    "unit_price",
    "tax_rate",
    "tax_amount",
    "total",
    "cgst",
    "sgst",
    "igst",
    "gst",
    "vat",
    "extended_price",
    "sum_line_amounts",
}
_MONEY.update(
    f"{key}_{suffix}"
    for key in ("cgst", "sgst", "igst", "gst", "vat", "total_tax")
    for suffix in ("rate", "base")
)


class ReviewError(ValueError):
    """A review operation was rejected without changing the invoice."""


class AuditEvent(BaseModel):
    """One recorded action by the local session reviewer."""

    action: str
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
    reviewer: str = "Local session reviewer"
    version: int
    previous_state: ReviewState
    current_state: ReviewState
    note: str | None = None
    reason: str | None = None
    changes: dict[str, dict[str, Value | str | None]] = Field(default_factory=dict)
    validation_before: ValidationReport | None = None
    validation_after: ValidationReport | None = None
    approved_invoice_json: str | None = None


class ReviewRecord(BaseModel):
    """Review data and decisions maintained for one accepted session document."""

    id: str
    filename: str
    sha256: str
    document_type: str
    processing_status: Status
    processed_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    original_json: str = Field(frozen=True, repr=False)
    current: InvoiceData
    raw_text: str = Field(default="", repr=False)
    explicit_policy: Policy
    absent_confirmed: frozenset[str] = frozenset()
    confirmed_fields: frozenset[str] = frozenset()
    state: ReviewState = ReviewState.AWAITING
    report: ValidationReport | None = None
    duplicates: DuplicateReport | None = None
    decisions: dict[str, str] = Field(default_factory=dict)
    history: list[AuditEvent] = Field(default_factory=list)
    version: int = 0

    @property
    def original(self) -> InvoiceData:
        """Return a fresh copy of the immutable extraction snapshot."""
        return InvoiceData.model_validate_json(self.original_json)

    @property
    def open_candidates(self) -> list[DuplicateCandidate]:
        """Return candidates requiring an individual decision."""
        return (
            [
                candidate
                for candidate in self.duplicates.candidates
                if candidate.document_id not in self.decisions
            ]
            if self.duplicates
            else []
        )

    @property
    def pending_count(self) -> int:
        """Count actionable review issues and unresolved duplicate pairs."""
        return (
            sum(
                finding.unresolved and finding.severity != Severity.INFORMATION
                for finding in self.report.findings
            )
            + len(self.open_candidates)
            if self.report
            else len(self.open_candidates)
        )


def _policy_with_evidence(policy: Policy, text: str) -> Policy:
    matches = {
        word.lower()
        for word in re.findall(
            r"(?i)\btax[- ](inclusive|exclusive)\s+(?:unit )?prices\b", text
        )
    }
    if policy.pricing is None and len(matches) == 1:
        return policy.model_copy(update={"pricing": next(iter(matches)) == "inclusive"})
    return policy


def _context(record: ReviewRecord, invoice: InvoiceData | None = None) -> CheckContext:
    return CheckContext(
        invoice=invoice if invoice is not None else record.current,
        policy=_policy_with_evidence(record.explicit_policy, record.raw_text),
        raw_text=record.raw_text,
        partial=record.processing_status == Status.PARTIAL,
        document_failed=record.processing_status == Status.FAILED,
        absent_confirmed=record.absent_confirmed,
        confirmed_fields=record.confirmed_fields,
    )


def _audit(record: ReviewRecord, action: str, previous: ReviewState, **kwargs) -> None:
    record.history.append(
        AuditEvent(
            action=action,
            version=record.version,
            previous_state=previous,
            current_state=record.state,
            **kwargs,
        )
    )


def _route(record: ReviewRecord) -> ReviewState:
    if record.processing_status == Status.FAILED:
        return ReviewState.FAILED
    return ReviewState.NEEDS if record.pending_count else ReviewState.VALIDATED


def create_record(
    key: str, result: InvoiceResult, policy: Policy | None = None
) -> ReviewRecord:
    """Create the original snapshot and immediately run financial and evidence rules."""
    metadata = result.document.metadata
    if metadata is None:
        raise ReviewError("Validated document metadata is required.")
    record = ReviewRecord(
        id=key,
        filename=metadata.filename,
        sha256=metadata.sha256,
        document_type=result.document.classification.type.value,
        processing_status=result.document.status,
        original_json=result.invoice.model_dump_json(),
        current=result.invoice.model_copy(deep=True),
        raw_text=result.document.raw_text,
        explicit_policy=policy or Policy(),
    )
    revalidate(record)
    return record


def refresh_duplicates(
    records: dict[str, ReviewRecord], saved: tuple[DuplicateInput, ...] = ()
) -> None:
    """Re-evaluate candidate pairs against current versions and retain prior decisions."""
    inputs = [
        DuplicateInput(record.id, record.sha256, record.current, record.raw_text)
        for record in records.values()
    ]
    peers = [*inputs, *(entry for entry in saved if entry.id not in records)]
    for prepared in inputs:
        record = records[prepared.id]
        record.duplicates = detect_duplicates(prepared, peers)
        if record.state == ReviewState.VALIDATED and record.open_candidates:
            record.state = ReviewState.NEEDS
            _audit(record, "duplicate_routing", ReviewState.VALIDATED)
        elif record.state == ReviewState.READY and record.open_candidates:
            record.state = ReviewState.UNDER
            _audit(record, "duplicate_routing", ReviewState.READY)
        elif record.state == ReviewState.NEEDS and not record.pending_count:
            record.state = ReviewState.VALIDATED
            _audit(record, "duplicate_routing", ReviewState.NEEDS)


def _require(record: ReviewRecord, permitted: set[ReviewState]) -> None:
    if record.state not in permitted:
        raise ReviewError(
            f"This action is unavailable while the invoice is {record.state.value.replace('_', ' ')}."
        )


def _text(note: str) -> str | None:
    value = note.strip()
    if len(value) > 1500:
        raise ReviewError("Limit review notes and reasons to 1,500 characters.")
    return value or None


def revalidate(record: ReviewRecord) -> None:
    """Rerun the current structured data through validation without OCR."""
    _require(record, set(ReviewState) - _TERMINAL)
    previous, before = record.state, record.report
    record.report = validate(_context(record))
    if previous not in {ReviewState.UNDER, ReviewState.READY}:
        record.state = _route(record)
    elif previous == ReviewState.READY and record.report.blocking:
        record.state = ReviewState.UNDER
    _audit(
        record,
        "validated",
        previous,
        validation_before=before,
        validation_after=record.report,
    )


def begin(record: ReviewRecord) -> None:
    """Open an invoice for deliberate review."""
    _require(record, {ReviewState.VALIDATED, ReviewState.NEEDS, ReviewState.FAILED})
    previous = record.state
    record.state = ReviewState.UNDER
    _audit(record, "review_started", previous)


def ready(record: ReviewRecord) -> None:
    """Mark review complete and require a separate approval action."""
    _require(record, {ReviewState.UNDER})
    if record.open_candidates:
        raise ReviewError(
            "Decide each duplicate candidate before marking the invoice ready."
        )
    record.state = ReviewState.READY
    _audit(record, "marked_ready", ReviewState.UNDER)


def approve(record: ReviewRecord, *, confirmed: bool, reason: str = "") -> None:
    """Approve reviewed data after confirmation and a recorded override if blocked."""
    _require(record, {ReviewState.READY})
    why = _text(reason)
    if not confirmed:
        raise ReviewError("Confirm the approval action.")
    if record.open_candidates:
        raise ReviewError("Decide each duplicate candidate before approval.")
    if record.report is None or (record.report.blocking and not why):
        raise ReviewError(
            "Resolve blocking findings or supply an explicit override reason."
        )
    record.state = ReviewState.APPROVED
    _audit(
        record,
        "approved",
        ReviewState.READY,
        reason=why,
        validation_after=record.report,
        approved_invoice_json=record.current.model_dump_json(),
    )


def reject(record: ReviewRecord, *, confirmed: bool, reason: str) -> None:
    """Reject with reviewer confirmation and a reason."""
    _require(record, {ReviewState.UNDER, ReviewState.READY})
    why = _text(reason)
    if not confirmed or not why:
        raise ReviewError("Confirm rejection and provide a reason.")
    previous = record.state
    record.state = ReviewState.REJECTED
    _audit(record, "rejected", previous, reason=why)


def reopen(record: ReviewRecord, note: str = "") -> None:
    """Reopen a decision without replacing the extraction or audit history."""
    _require(record, _TERMINAL | {ReviewState.READY})
    why = _text(note)
    previous = record.state
    if previous == ReviewState.DUPLICATE:
        record.decisions = {
            key: value
            for key, value in record.decisions.items()
            if value != "confirmed"
        }
    record.state = ReviewState.UNDER
    _audit(record, "reopened", previous, note=why)


def note_review(record: ReviewRecord, note: str) -> None:
    """Record a non-empty local reviewer note."""
    value = _text(note)
    if not value:
        raise ReviewError("Enter a review note.")
    _audit(record, "note", record.state, note=value)


def decide_duplicate(
    record: ReviewRecord, peer: str, *, confirm: bool, reason: str
) -> None:
    """Record a reviewer decision for one open candidate."""
    _require(record, {ReviewState.UNDER})
    why = _text(reason)
    if not why or peer not in {
        candidate.document_id for candidate in record.open_candidates
    }:
        raise ReviewError("Select an open duplicate candidate and give a reason.")
    record.decisions[peer] = "confirmed" if confirm else "dismissed"
    if confirm:
        record.state = ReviewState.DUPLICATE
    _audit(
        record,
        "duplicate_confirmed" if confirm else "duplicate_dismissed",
        ReviewState.UNDER,
        reason=why,
        changes={"duplicate_document": {"before": None, "after": peer}},
    )


def _corrected(
    key: str, raw: str, original: InvoiceField, code: str | None
) -> InvoiceField:
    value = clean(raw)
    if not value:
        return InvoiceField(source=original.source, alternatives=original.alternatives)
    if len(value) > 600:
        raise ReviewError(f"{key.replace('_', ' ').title()} exceeds 600 characters.")
    if key in _MONEY:
        parsed, warnings = money(value, code, percentage=key.endswith("rate"))
        if parsed is None or warnings or abs(parsed).adjusted() >= 18:
            raise ReviewError(
                f"Enter an unambiguous numeric value for {key.replace('_', ' ')}."
            )
        value = parsed
    elif key in {"invoice_date", "due_date"}:
        parsed, _ = invoice_date(value)
        if parsed is None:
            raise ReviewError("Enter invoice and due dates as YYYY-MM-DD.")
        value = parsed
    elif key == "currency":
        value = value.upper()
        if not re.fullmatch(r"[A-Z]{3}", value):
            raise ReviewError("Enter a three-letter currency code.")
    elif key.endswith("address"):
        value = "\n".join(clean(line) for line in raw.splitlines() if line.strip())
    # Source and alternatives remain tied to the extracted text, even for manual corrections.
    selected = next(
        (
            candidate
            for candidate in original.alternatives
            if candidate.value is not None and str(candidate.value) == str(value)
        ),
        None,
    )
    alternates = [
        candidate for candidate in original.alternatives if candidate != selected
    ]
    if selected and original.source:
        alternates.insert(0, original.source)
    return InvoiceField(
        value=value,
        status=FieldStatus.EXTRACTED,
        source=selected or original.source,
        alternatives=alternates,
    )


def save(
    record: ReviewRecord,
    fields: dict[str, str],
    item_rows: list[tuple[int | None, dict[str, str]]] | None = None,
    *,
    resets: tuple[str, ...] = (),
    policy: Policy | None = None,
    absent: frozenset[str] | None = None,
    note: str = "",
) -> None:
    """Apply a validated correction atomically, record deltas, and rerun validation."""
    _require(record, {ReviewState.UNDER})
    info = _text(note)
    current = record.current.model_copy(deep=True)
    changes = {}
    code = fields.get(
        "currency", str(current.fields.get("currency", InvoiceField()).value or "")
    ).upper()
    original = record.original
    for key in dict.fromkeys((*fields, *resets)):
        old = current.fields.get(key, InvoiceField())
        new = (
            original.fields.get(key, InvoiceField())
            if key in resets
            else _corrected(key, fields[key], old, code)
        )
        if old.status != new.status or str(old.value) != str(new.value):
            current.fields[key] = new
            changes[key] = {"before": old.value, "after": new.value}
    if item_rows is not None:
        if len(item_rows) > 500:
            raise ReviewError("Review supports at most 500 line items per invoice.")
        new_items = []
        used = set()
        for position, (index, values) in enumerate(item_rows):
            if index is not None and (
                index in used or not 0 <= index < len(current.items)
            ):
                raise ReviewError("The line-item draft is stale. Reload the draft.")
            used.add(index)
            item = (
                current.items[index].model_copy(deep=True)
                if index is not None
                else InvoiceItem(page=None, fields={})
            )
            for key, raw in values.items():
                old = item.fields.get(key, InvoiceField())
                if str(old.value if old.value is not None else "") == raw:
                    continue
                new = _corrected(key, raw, old, code)
                item.fields[key] = new
                changes[f"items.{position}.{key}"] = {
                    "before": old.value,
                    "after": new.value,
                }
            new_items.append(item)
            if index is None:
                changes[f"items.{position} (added)"] = {
                    "before": None,
                    "after": item.model_dump_json(),
                }
        for index, item in enumerate(current.items):
            if index not in used:
                changes[f"items.{index} (removed)"] = {
                    "before": item.model_dump_json(),
                    "after": None,
                }
        current.items = new_items
    before = record.report
    explicit = policy or record.explicit_policy
    omissions = absent if absent is not None else record.absent_confirmed
    confirmed = (
        record.confirmed_fields
        | {key for key, value in fields.items() if value.strip()}
    ) - (set(resets) | {key for key, value in fields.items() if not value.strip()})
    if explicit != record.explicit_policy:
        changes["validation_policy"] = {
            "before": record.explicit_policy.model_dump_json(),
            "after": explicit.model_dump_json(),
        }
    if omissions != record.absent_confirmed:
        changes["confirmed_absent"] = {
            "before": ", ".join(sorted(record.absent_confirmed)),
            "after": ", ".join(sorted(omissions)),
        }
    if confirmed != record.confirmed_fields:
        changes["reviewer_confirmed_fields"] = {
            "before": ", ".join(sorted(record.confirmed_fields)),
            "after": ", ".join(sorted(confirmed)),
        }
    draft = record.model_copy(
        update={
            "explicit_policy": explicit,
            "absent_confirmed": omissions,
            "confirmed_fields": confirmed,
        }
    )
    report = validate(_context(draft, current))
    record.current, record.explicit_policy, record.absent_confirmed, record.report = (
        current,
        explicit,
        omissions,
        report,
    )
    record.version += 1
    record.confirmed_fields = confirmed
    _audit(
        record,
        "corrections_saved",
        ReviewState.UNDER,
        note=info,
        changes=changes,
        validation_before=before,
        validation_after=report,
    )
