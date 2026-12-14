"""Collect saved and session records and apply a consistent reporting scope."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from hashlib import sha256

from invoiceiq.registry import models as m
from invoiceiq.registry.analytics import ReportingEntry
from invoiceiq.registry.payments import balance
from invoiceiq.registry.repository import Entry, Registry, normalized_name
from invoiceiq.validation.finance import decimal_value
from invoiceiq.validation.review import ReviewRecord, ReviewState

from .config import ReportConfig, ReportError, Source


def value(fields, key):
    """Read an observed structured value without substituting zero."""
    field = fields.get(key)
    return field.value if field else None


def as_date(value) -> date | None:
    """Read a normalized date and leave ambiguous strings unobserved."""
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError:
            return None
    return None


@dataclass(frozen=True)
class InvoiceSource:
    """An existing review and the registry or session context for the report."""

    entry: Entry
    review: ReviewRecord
    method: str | None
    fingerprint: str | None
    profile: m.Vendor | None = None
    stored_duplicates: tuple[m.Duplicate, ...] = ()
    events: tuple[m.Audit, ...] = ()

    @property
    def duplicate_status(self):
        if self.review.state == ReviewState.DUPLICATE:
            return str(ReviewState.DUPLICATE)
        if any(row.decision == "confirmed" for row in self.stored_duplicates):
            return str(ReviewState.DUPLICATE)
        active = [str(row.classification) for row in self.review.open_candidates]
        active.extend(
            row.classification for row in self.stored_duplicates if not row.decision
        )
        return next(
            (
                status
                for status in (
                    "exact_file_duplicate",
                    "strong_business_candidate",
                    "possible_duplicate",
                )
                if status in active
            ),
            None,
        )


def _session(record: ReviewRecord) -> InvoiceSource:
    fields = record.current.fields
    invoice = m.Invoice(
        id=record.id,
        number=value(fields, "invoice_number"),
        invoice_date=as_date(value(fields, "invoice_date")),
        due_date=as_date(value(fields, "due_date")),
        currency=value(fields, "currency"),
        invoice_type=value(fields, "invoice_type"),
        purchase_order=value(fields, "purchase_order"),
        review_status=record.state.value,
        validation_status=(
            "pending"
            if not record.report
            else "blocked"
            if record.report.blocking
            else "attention"
            if record.pending_count
            else "passed"
        ),
        extracted_paid=decimal_value(value(fields, "amount_paid")),
        extracted_due=decimal_value(value(fields, "amount_due")),
        **{
            key: decimal_value(value(fields, key))
            for key in (
                "subtotal",
                "discount",
                "shipping",
                "additional_charges",
                "total_tax",
                "grand_total",
            )
        },
    )
    vendor = value(fields, "vendor_name")
    return InvoiceSource(
        Entry(
            invoice,
            str(vendor) if vendor is not None else None,
            record.filename,
            "session_extraction",
        ),
        record,
        record.document_type,
        record.sha256 or None,
    )


def _vendor_key(row: InvoiceSource) -> str | None:
    invoice = row.entry.invoice
    if invoice.vendor_id is not None:
        return f"registry-{invoice.vendor_id}"
    if not row.entry.vendor:
        return None
    tax_id = value(row.review.current.fields, "vendor_tax_id")
    identity = str(tax_id).casefold() if tax_id else normalized_name(row.entry.vendor)
    return "session-" + sha256(identity.encode()).hexdigest()[:16]


@dataclass(frozen=True)
class Scope:
    """Filtered invoices with dated balances and intake counts."""

    config: ReportConfig
    rows: tuple[tuple[InvoiceSource, ReportingEntry], ...]
    candidates: int
    overlaps: int
    generated_at: datetime
    invoice_numbers: dict[str, str | None]


def collect(
    config: ReportConfig,
    registry: Registry | None = None,
    reviews: Mapping[str, ReviewRecord] | None = None,
) -> Scope:
    """Select invoices, preferring the saved record for matching IDs or file hashes."""
    saved = []
    if config.source in (Source.SAVED, Source.BOTH):
        if registry is None:
            raise ReportError("The saved registry is unavailable.")
        count, saved = registry.reporting_inputs(limit=config.max_records)
        if count > config.max_records:
            raise ReportError(
                "The saved workspace exceeds the configured report record limit."
            )
    session = (
        list((reviews or {}).values())
        if config.source in (Source.SESSION, Source.BOTH)
        else []
    )
    count = len(saved) + len(session)
    if count > config.max_records:
        raise ReportError(
            "The selected workspaces exceed the configured report record limit."
        )
    sources = []
    for view in saved:
        sources.append(
            InvoiceSource(
                view.entry,
                view.review,
                view.document.processing_method,
                view.document.sha256,
                view.vendor,
                tuple(view.duplicates),
                tuple(view.events),
            )
        )
    saved_ids = {row.entry.invoice.id for row in sources}
    hashes = {row.fingerprint for row in sources if row.fingerprint}
    sources.extend(
        _session(record)
        for record in session
        if record.id not in saved_ids
        and (not record.sha256 or record.sha256 not in hashes)
    )
    rows = []
    for row in sources:
        invoice = row.entry.invoice
        day = invoice.invoice_date
        state = invoice.review_status
        # Pending and rejected data require a deliberate opt-in. Confirmed
        # duplicates use their own separate opt-in.
        nonapproved = state not in (ReviewState.APPROVED, ReviewState.DUPLICATE)
        if (
            (invoice.archived_at and not config.include_archived)
            or (
                row.duplicate_status == ReviewState.DUPLICATE
                and not config.include_duplicates
            )
            or (nonapproved and not config.include_unreviewed)
            or (day and day > config.as_of)
            or (config.start and (not day or day < config.start))
            or (config.end and (not day or day > config.end))
            or (config.vendors and row.entry.vendor not in config.vendors)
            or (config.currencies and invoice.currency not in config.currencies)
            or (
                config.invoice_types
                and invoice.invoice_type not in config.invoice_types
            )
            or (config.review_statuses and state not in config.review_statuses)
            or (
                config.validation_statuses
                and invoice.validation_status not in config.validation_statuses
            )
        ):
            continue
        statement = balance(invoice, row.entry.payments, config.as_of)
        if not config.payment_statuses or statement.status in config.payment_statuses:
            rows.append((row, ReportingEntry(row.entry, statement)))
    return Scope(
        config,
        tuple(rows),
        count,
        count - len(sources),
        datetime.now(UTC),
        {row.entry.invoice.id: row.entry.invoice.number for row in sources},
    )
