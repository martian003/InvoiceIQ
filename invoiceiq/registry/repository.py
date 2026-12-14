"""Parameterized registry queries and transactional persistence of reviewed invoices."""

import json
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from hashlib import sha256
from pathlib import PurePosixPath
from uuid import uuid4

from sqlalchemy import String, cast, delete, func, or_, select
from sqlalchemy.orm import Session

from invoiceiq.core.models import DocumentMetadata
from invoiceiq.semantic.models import InvoiceData
from invoiceiq.validation.duplicates import (
    MATCH_FIELDS,
    MATCH_ITEM_FIELDS,
    DuplicateInput,
    compare_pair,
)
from invoiceiq.validation.finance import decimal_value
from invoiceiq.validation.models import CheckContext
from invoiceiq.validation.review import AuditEvent, ReviewRecord, ReviewState
from invoiceiq.validation.service import validate

from . import models as m
from .db import Database, RegistryError

_MONEY = (
    "subtotal",
    "discount",
    "shipping",
    "additional_charges",
    "total_tax",
    "grand_total",
)
_TAXES = ("gst", "cgst", "sgst", "igst", "vat")


@dataclass(frozen=True)
class Intake:
    """Trusted metadata and optional user-authorized source bytes."""

    metadata: DocumentMetadata | None = None
    original_name: str | None = None
    uploaded_at: datetime | None = None
    method: str | None = None
    duration: float | None = None
    content: bytes | None = None
    source: str = "extracted"


@dataclass(frozen=True)
class Filters:
    """Bounded registry query inputs."""

    query: str = ""
    vendor_id: int | None = None
    start: date | None = None
    end: date | None = None
    currency: str | None = None
    review: str | None = None
    validation: str | None = None
    invoice_type: str | None = None
    minimum: Decimal | None = None
    maximum: Decimal | None = None
    archived: str = "active"
    sort: str = "recent"
    approved_only: bool = False


@dataclass(frozen=True)
class Entry:
    """List-row projection and associated payment ledger."""

    invoice: m.Invoice
    vendor: str | None
    filename: str
    source: str
    payments: tuple[m.Payment, ...] = ()


@dataclass(frozen=True)
class Details:
    """Selected invoice, related data and immutable review history."""

    entry: Entry
    document: m.Document
    vendor: m.Vendor | None
    customer: m.Customer | None
    review: ReviewRecord
    lines: list[m.LineItem]
    taxes: list[m.Tax]
    duplicates: list[m.Duplicate]
    events: list[m.Audit]
    versions: list[m.Version]


@dataclass(frozen=True)
class ReportInput:
    """Registry evidence required by a report, without retained original bytes."""

    entry: Entry
    document: m.Document
    vendor: m.Vendor | None
    review: ReviewRecord
    duplicates: tuple[m.Duplicate, ...]
    events: tuple[m.Audit, ...]


def normalized_name(value: str) -> str:
    """Normalize compatibility characters, punctuation, case and spacing."""
    return " ".join(
        re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", value).casefold())
    )


def _value(record: ReviewRecord, key: str):
    field = record.current.fields.get(key)
    return field.value if field else None


def _text(record: ReviewRecord, key: str) -> str | None:
    value = _value(record, key)
    return str(value) if value is not None else None


def _date(record: ReviewRecord, key: str) -> date | None:
    value = _value(record, key)
    if value is None or isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        return None


def _identity(name: str, tax_id: str | None, currency: str | None) -> str:
    tax = "".join(char for char in (tax_id or "").casefold() if char.isalnum())
    return f"tax:{tax}" if tax else f"name:{normalized_name(name)}:{currency or ''}"


def _party(
    session: Session, record: ReviewRecord, model: type[m.Vendor] | type[m.Customer]
):
    prefix = "vendor" if model is m.Vendor else "customer"
    name = _text(record, f"{prefix}_name")
    if not name:
        return None
    tax = _text(record, f"{prefix}_tax_id")
    identity = _identity(name, tax, _text(record, "currency"))
    party = session.scalar(select(model).where(model.identity == identity))
    if party is None:
        party = model(name=name, identity=identity)
        session.add(party)
    party.name = name
    if model is m.Vendor:
        party.normalized_name = normalized_name(name)
        party.updated_at = m.now()
        fields = {
            "address": "vendor_address",
            "email": "vendor_email",
            "phone": "vendor_phone",
        }
    else:
        fields = {
            "billing_address": "billing_address",
            "shipping_address": "shipping_address",
            "email": "customer_email",
            "phone": "customer_phone",
        }
    for dest, source in {"tax_id": f"{prefix}_tax_id", **fields}.items():
        if value := _text(record, source):
            setattr(party, dest, value)
    session.flush()
    return party.id


def _snapshot(record: ReviewRecord) -> dict:
    return record.model_dump(
        mode="json", exclude={"raw_text", "history", "original_json"}
    )


def add_event(
    session: Session,
    invoice_id: str,
    action: str,
    details: dict,
    *,
    reviewer: str = "Local session reviewer",
) -> None:
    """Append a registry or payment audit event within the caller's transaction."""
    session.add(
        m.Audit(
            invoice_id=invoice_id,
            event_key=uuid4().hex,
            action=action,
            reviewer=reviewer,
            details=details,
        )
    )


def _save_review_events(session: Session, record: ReviewRecord) -> None:
    keys = set(
        session.scalars(
            select(m.Audit.event_key).where(m.Audit.invoice_id == record.id)
        )
    )
    for order, item in enumerate(record.history):
        payload = item.model_dump(mode="json")
        key = sha256(f"{order}:{item.model_dump_json()}".encode()).hexdigest()
        if key not in keys:
            session.add(
                m.Audit(
                    invoice_id=record.id,
                    event_key=key,
                    action=item.action,
                    reviewer=item.reviewer,
                    details=payload,
                    created_at=item.timestamp.replace(tzinfo=None),
                )
            )


def _review(
    session: Session,
    key: str,
    versions: list[m.Version] | None = None,
    events: list[m.Audit] | None = None,
) -> ReviewRecord:
    versions = (
        versions
        if versions is not None
        else list(
            session.scalars(
                select(m.Version)
                .where(m.Version.invoice_id == key)
                .order_by(m.Version.revision)
            )
        )
    )
    events = (
        events
        if events is not None
        else list(
            session.scalars(
                select(m.Audit).where(m.Audit.invoice_id == key).order_by(m.Audit.id)
            )
        )
    )
    if len(versions) < 2:
        raise RegistryError("This invoice has an incomplete version history.")
    history = [
        AuditEvent.model_validate(item.details)
        for item in events
        if "previous_state" in item.details
    ]
    return ReviewRecord.model_validate(
        {
            **versions[-1].snapshot,
            "original_json": json.dumps(versions[0].snapshot),
            "history": history,
        }
    )


def _check_approval(record: ReviewRecord) -> None:
    if record.state != ReviewState.APPROVED:
        return
    approval = next(
        (event for event in reversed(record.history) if event.action == "approved"),
        None,
    )
    if (
        not approval
        or approval.version != record.version
        or not approval.approved_invoice_json
        or json.loads(approval.approved_invoice_json)
        != record.current.model_dump(mode="json")
    ):
        raise RegistryError(
            "Reopen and reapprove the changed invoice before saving it as approved."
        )
    if record.report is None:
        raise RegistryError("Validate the current review before saving an approval.")
    checked = validate(
        CheckContext(
            invoice=record.current,
            policy=record.report.policy,
            partial=record.processing_status.value == "partial",
            document_failed=record.processing_status.value == "failed",
            absent_confirmed=record.absent_confirmed,
            confirmed_fields=record.confirmed_fields,
        )
    )
    if checked.blocking and not approval.reason:
        raise RegistryError(
            "Revalidation found blocking issues. Reopen the invoice before saving an approval."
        )


def _replace_relations(session: Session, record: ReviewRecord) -> None:
    for model in (m.LineItem, m.Tax, m.Finding):
        session.execute(delete(model).where(model.invoice_id == record.id))
    for position, item in enumerate(record.current.items):

        def field(key, item=item):
            return item.fields[key].value if key in item.fields else None

        session.add(
            m.LineItem(
                invoice_id=record.id,
                position=position,
                **{
                    key: str(value) if (value := field(key)) is not None else None
                    for key in ("description", "sku", "unit", "currency")
                },
                **{
                    key: decimal_value(field(key))
                    for key in (
                        "quantity",
                        "unit_price",
                        "discount",
                        "tax_rate",
                        "tax_amount",
                        "total",
                    )
                },
            )
        )
    for kind in _TAXES:
        values = [
            decimal_value(_value(record, key))
            for key in (kind, f"{kind}_rate", f"{kind}_base")
        ]
        if any(value is not None for value in values):
            session.add(
                m.Tax(
                    invoice_id=record.id,
                    kind=kind,
                    amount=values[0],
                    rate=values[1],
                    base=values[2],
                )
            )
    for issue in record.report.findings if record.report else []:
        session.add(
            m.Finding(
                invoice_id=record.id,
                rule=issue.rule_id,
                category=issue.category,
                severity=issue.severity,
                status=issue.status,
                observed=str(issue.observed) if issue.observed is not None else None,
                expected=str(issue.expected) if issue.expected is not None else None,
                explanation=issue.explanation,
                details=issue.model_dump(mode="json"),
            )
        )


def _write_document(
    session: Session, record: ReviewRecord, intake: Intake
) -> m.Document:
    metadata = intake.metadata
    clean_name = record.filename
    if intake.content is not None and (
        metadata is None or sha256(intake.content).hexdigest() != metadata.sha256
    ):
        raise RegistryError(
            "The retained file does not match its accepted document metadata."
        )
    existing = session.get(m.Document, record.id)
    if existing is not None:
        if intake.content is not None:
            if existing.sha256 != metadata.sha256:
                raise RegistryError(
                    "The retained file does not match the saved document."
                )
            if existing.original_bytes is None:
                existing.original_bytes = intake.content
                add_event(
                    session, record.id, "original_retained", {"sha256": metadata.sha256}
                )
        return existing
    digest = record.sha256 if intake.source == "extracted" and record.sha256 else None
    if metadata and metadata.sha256 != record.sha256:
        raise RegistryError("The accepted document metadata does not match the review.")
    if digest and session.scalar(
        select(m.Document.id).where(m.Document.sha256 == digest)
    ):
        raise RegistryError(
            "An invoice from this exact file is already saved. Open it from the registry."
        )
    original_name = (
        PurePosixPath(intake.original_name.replace(chr(92), "/")).name[:255]
        if intake.original_name
        else None
    )
    document = m.Document(
        id=record.id,
        original_name=original_name,
        filename=clean_name,
        sha256=digest,
        format=metadata.format if metadata else clean_name.rsplit(".", 1)[-1].lower(),
        size_bytes=metadata.size_bytes if metadata else None,
        page_count=(metadata.page_count or 1) if metadata else None,
        processing_method=intake.method,
        processing_status=record.processing_status.value,
        source=intake.source,
        uploaded_at=intake.uploaded_at,
        processed_at=record.processed_at.replace(tzinfo=None)
        if intake.source == "extracted"
        else None,
        duration=intake.duration,
        original_bytes=intake.content,
    )
    session.add(document)
    session.flush()
    return document


def _stored_candidates(session: Session) -> list[DuplicateInput]:
    latest = (
        select(m.Version.invoice_id, func.max(m.Version.revision).label("revision"))
        .group_by(m.Version.invoice_id)
        .subquery()
    )
    rows = session.execute(
        select(m.Document.id, m.Document.sha256, m.Version.snapshot)
        .join(m.Invoice, m.Invoice.id == m.Document.id)
        .join(latest, latest.c.invoice_id == m.Invoice.id)
        .join(
            m.Version,
            (m.Version.invoice_id == latest.c.invoice_id)
            & (m.Version.revision == latest.c.revision),
        )
        .where(m.Invoice.archived_at.is_(None))
    )

    def observed(fields, keys):
        return {
            key: {"value": fields[key]["value"]}
            for key in keys
            if key in fields and "value" in fields[key]
        }

    return [
        DuplicateInput(
            key,
            digest or "",
            InvoiceData.model_validate(
                {
                    "fields": observed(snapshot["current"]["fields"], MATCH_FIELDS),
                    "items": [
                        {
                            "page": None,
                            "fields": observed(item["fields"], MATCH_ITEM_FIELDS),
                        }
                        for item in snapshot["current"].get("items", ())
                    ],
                }
            ),
        )
        for key, digest, snapshot in rows
    ]


def _save_duplicates(session: Session, record: ReviewRecord) -> None:
    existing = {
        (row.invoice_id, row.candidate_id): row
        for row in session.scalars(
            select(m.Duplicate).where(
                or_(
                    m.Duplicate.invoice_id == record.id,
                    m.Duplicate.candidate_id == record.id,
                )
            )
        )
    }
    previous = (
        {row.document_id: row for row in record.duplicates.candidates}
        if record.duplicates
        else {}
    )
    document = session.get(m.Document, record.id)
    main = DuplicateInput(
        record.id, document.sha256 or "", record.current, record.raw_text
    )
    wanted = set()
    for peer in _stored_candidates(session):
        if peer.id == record.id:
            continue
        candidate = compare_pair(main, peer) or previous.get(peer.id)
        for first, second in ((record.id, peer.id), (peer.id, record.id)):
            pair = (first, second)
            row = existing.get(pair)
            decision = (
                record.decisions.get(peer.id)
                if first == record.id
                else row.decision
                if row
                else None
            )
            if not candidate and not decision and not (row and row.decision):
                continue
            wanted.add(pair)
            if row is None:
                row = m.Duplicate(
                    invoice_id=first,
                    candidate_id=second,
                    classification="historical",
                    evidence={},
                )
                session.add(row)
            if candidate:
                row.classification = candidate.classification.value
                row.evidence = candidate.model_dump(mode="json") | {
                    "document_id": second
                }
            row.decision = decision
    for pair, row in existing.items():
        if pair not in wanted and not row.decision:
            session.delete(row)


def _save(
    session: Session,
    record: ReviewRecord,
    intake: Intake,
    expected_revision: int | None,
) -> int:
    _check_approval(record)
    _write_document(session, record, intake)
    invoice = session.get(m.Invoice, record.id)
    snapshot = _snapshot(record)
    if invoice is None:
        if expected_revision is not None:
            raise RegistryError(
                "The invoice version no longer matches the saved record."
            )
        invoice = m.Invoice(id=record.id, revision=1)
    else:
        if invoice.archived_at is not None:
            raise RegistryError("Restore this archived invoice before saving changes.")
        versions = list(
            session.scalars(
                select(m.Version)
                .where(m.Version.invoice_id == record.id)
                .order_by(m.Version.revision)
            )
        )
        if versions[0].snapshot != json.loads(record.original_json):
            raise RegistryError("The original extraction cannot be replaced.")
        if versions[-1].snapshot == snapshot:
            _save_review_events(session, record)
            return invoice.revision
        if expected_revision != invoice.revision:
            raise RegistryError(
                "This review is stale. Open the latest version before saving changes."
            )
        if invoice.currency != _text(record, "currency") and session.scalar(
            select(m.Payment.id).where(m.Payment.invoice_id == record.id).limit(1)
        ):
            raise RegistryError(
                "Currency cannot change after manual payment entries exist."
            )
        invoice.revision += 1
    invoice.vendor_id = _party(session, record, m.Vendor)
    invoice.customer_id = _party(session, record, m.Customer)
    invoice.number = _text(record, "invoice_number")
    invoice.invoice_date, invoice.due_date = (
        _date(record, "invoice_date"),
        _date(record, "due_date"),
    )
    for key in ("purchase_order", "invoice_type", "currency", "payment_terms"):
        setattr(invoice, key, _text(record, key))
    for key in _MONEY:
        setattr(invoice, key, decimal_value(_value(record, key)))
    invoice.extracted_paid = decimal_value(_value(record, "amount_paid"))
    invoice.extracted_due = decimal_value(_value(record, "amount_due"))
    invoice.review_status = record.state.value
    invoice.validation_status = (
        "pending"
        if record.report is None
        else "blocked"
        if record.report.blocking
        else "attention"
        if record.pending_count
        else "passed"
    )
    invoice.updated_at = m.now()
    session.add(invoice)
    session.flush()
    if invoice.revision == 1:
        session.add(
            m.Version(
                invoice_id=record.id,
                revision=0,
                snapshot=json.loads(record.original_json),
            )
        )
    session.add(
        m.Version(invoice_id=record.id, revision=invoice.revision, snapshot=snapshot)
    )
    _replace_relations(session, record)
    _save_review_events(session, record)
    add_event(
        session,
        record.id,
        "registry_saved",
        {"revision": invoice.revision, "review_status": invoice.review_status},
        reviewer="Synthetic demo"
        if intake.source == "synthetic"
        else "Local session reviewer",
    )
    session.flush()
    _save_duplicates(session, record)
    return invoice.revision


class Registry:
    """Present transactional writes, precise queries and saved review reconstruction."""

    def __init__(self, database: Database):
        self.database = database

    def save(
        self,
        record: ReviewRecord,
        intake: Intake = Intake(),
        *,
        expected_revision: int | None = None,
    ) -> int:
        """Persist one complete review dossier atomically."""
        if intake.content is not None and self.database.path is None:
            raise RegistryError(
                "Original files can only be retained in local persistent mode."
            )
        with self.database.session(write=True) as session:
            return _save(session, record, intake, expected_revision)

    def save_batch(self, rows: list[tuple[ReviewRecord, Intake]]) -> list[int]:
        """Persist all supplied new dossiers or roll back the complete batch."""
        if self.database.path is None and any(
            intake.content is not None for _, intake in rows
        ):
            raise RegistryError(
                "Original files can only be retained in local persistent mode."
            )
        with self.database.session(write=True) as session:
            return [_save(session, row, intake, None) for row, intake in rows]

    def duplicate_inputs(self) -> list[DuplicateInput]:
        """Read normalized evidence from the current authorized registry."""
        with self.database.session() as session:
            return _stored_candidates(session)

    def exists(self, key: str) -> bool:
        """Check a stable invoice identifier."""
        with self.database.session() as session:
            return session.get(m.Invoice, key) is not None

    def original_file(self, key: str) -> tuple[str, bytes] | None:
        """Retrieve an explicitly retained original within the active registry."""
        with self.database.session() as session:
            row = session.execute(
                select(m.Document.filename, m.Document.original_bytes).where(
                    m.Document.id == key
                )
            ).one_or_none()
            return (
                (row.filename, row.original_bytes)
                if row and row.original_bytes is not None
                else None
            )

    def recent_activity(self) -> list[dict]:
        """Return a compact view of saved review and registry activity."""
        with self.database.session() as session:
            rows = session.execute(
                select(
                    m.Invoice.number,
                    m.Document.filename,
                    m.Audit.action,
                    m.Audit.created_at,
                )
                .join(m.Document, m.Document.id == m.Invoice.id)
                .join(m.Audit, m.Audit.invoice_id == m.Invoice.id)
                .order_by(m.Audit.created_at.desc(), m.Audit.id.desc())
                .limit(5)
            )
            return [
                {
                    "Invoice": number or filename,
                    "Saved action": action.replace("_", " ").title(),
                    "UTC": stamp.strftime("%Y-%m-%d %H:%M"),
                }
                for number, filename, action, stamp in rows
            ]

    def archive(self, key: str, *, archived: bool) -> None:
        """Archive or restore without deleting document or ledger history."""
        with self.database.session(write=True) as session:
            invoice = get_invoice(session, key)
            if bool(invoice.archived_at) != archived:
                invoice.archived_at = m.now() if archived else None
                invoice.updated_at = m.now()
                add_event(session, key, "archived" if archived else "restored", {})

    def details(self, key: str, *, include_original: bool = True) -> Details:
        """Return a complete, detached view for one invoice."""
        with self.database.session() as session:
            invoice = get_invoice(session, key)
            document = session.get(m.Document, key)
            # Load a retained original only for this selected document.
            if include_original:
                _ = document.original_bytes
            vendor = (
                session.get(m.Vendor, invoice.vendor_id) if invoice.vendor_id else None
            )
            customer = (
                session.get(m.Customer, invoice.customer_id)
                if invoice.customer_id
                else None
            )
            versions = list(
                session.scalars(
                    select(m.Version)
                    .where(m.Version.invoice_id == key)
                    .order_by(m.Version.revision)
                )
            )
            events = list(
                session.scalars(
                    select(m.Audit)
                    .where(m.Audit.invoice_id == key)
                    .order_by(m.Audit.id)
                )
            )
            payments = tuple(
                session.scalars(
                    select(m.Payment)
                    .where(m.Payment.invoice_id == key)
                    .order_by(m.Payment.paid_on, m.Payment.created_at)
                )
            )
            lines = list(
                session.scalars(
                    select(m.LineItem)
                    .where(m.LineItem.invoice_id == key)
                    .order_by(m.LineItem.position)
                )
            )
            taxes = list(
                session.scalars(
                    select(m.Tax).where(m.Tax.invoice_id == key).order_by(m.Tax.kind)
                )
            )
            duplicates = list(
                session.scalars(
                    select(m.Duplicate).where(m.Duplicate.invoice_id == key)
                )
            )
            return Details(
                Entry(
                    invoice,
                    vendor.name if vendor else None,
                    document.filename,
                    document.source,
                    payments,
                ),
                document,
                vendor,
                customer,
                _review(session, key, versions, events),
                lines,
                taxes,
                duplicates,
                events,
                versions,
            )

    def reporting_inputs(self, *, limit: int) -> tuple[int, list[ReportInput]]:
        """Read a consistent bounded report snapshot using batched evidence queries."""
        query = matching(Filters(archived="all"))
        with self.database.session() as session:
            session.connection().exec_driver_sql("BEGIN")
            count = (
                session.scalar(
                    select(func.count()).select_from(query.order_by(None).subquery())
                )
                or 0
            )
            if count > limit:
                return count, []
            rows = []
            for offset in range(0, count, 200):
                entries = load_entries(session, query.offset(offset).limit(200))
                ids = [entry.invoice.id for entry in entries]
                documents = {
                    row.id: row
                    for row in session.scalars(
                        select(m.Document).where(m.Document.id.in_(ids))
                    )
                }
                vendors = {
                    row.id: row
                    for row in session.scalars(
                        select(m.Vendor).where(
                            m.Vendor.id.in_(
                                {
                                    entry.invoice.vendor_id
                                    for entry in entries
                                    if entry.invoice.vendor_id is not None
                                }
                            )
                        )
                    )
                }
                versions = _group_report_rows(
                    session, m.Version, ids, m.Version.revision
                )
                events = _group_report_rows(session, m.Audit, ids, m.Audit.id)
                duplicates = _group_report_rows(
                    session, m.Duplicate, ids, m.Duplicate.id
                )
                for entry in entries:
                    key = entry.invoice.id
                    rows.append(
                        ReportInput(
                            entry,
                            documents[key],
                            vendors.get(entry.invoice.vendor_id),
                            _review(session, key, versions[key], events[key]),
                            tuple(duplicates[key]),
                            tuple(events[key]),
                        )
                    )
            return count, rows

    def vendors(self, query: str = "") -> list[m.Vendor]:
        """Find vendor profiles using parameterized exact-scope search."""
        statement = select(m.Vendor).order_by(m.Vendor.normalized_name)
        if query.strip():
            statement = statement.where(
                or_(
                    m.Vendor.name.icontains(query.strip(), autoescape=True),
                    m.Vendor.tax_id.icontains(query.strip(), autoescape=True),
                )
            )
        with self.database.session() as session:
            return list(session.scalars(statement))

    def options(self) -> tuple[list[str], list[str]]:
        """Return filter options without materializing invoice snapshots."""
        with self.database.session() as session:
            currencies = list(
                session.scalars(
                    select(m.Invoice.currency)
                    .distinct()
                    .where(m.Invoice.currency.is_not(None))
                    .order_by(m.Invoice.currency)
                )
            )
            types = list(
                session.scalars(
                    select(m.Invoice.invoice_type)
                    .distinct()
                    .where(m.Invoice.invoice_type.is_not(None))
                    .order_by(m.Invoice.invoice_type)
                )
            )
            return currencies, types

    def page(
        self, filters: Filters = Filters(), *, offset: int = 0, limit: int = 25
    ) -> tuple[list[Entry], int]:
        """Return a bounded SQL-filtered page and its total row count."""
        if offset < 0 or not 1 <= limit <= 200:
            raise RegistryError("Registry pages contain between 1 and 200 invoices.")
        query = matching(filters)
        with self.database.session() as session:
            count = session.scalar(
                select(func.count()).select_from(query.order_by(None).subquery())
            )
            return load_entries(session, query.offset(offset).limit(limit)), count or 0

    def entries(self, filters: Filters = Filters()) -> list[Entry]:
        """Read current reporting columns and ledgers in bounded SQL batches."""
        query = matching(filters)
        results = []
        with self.database.session() as session:
            # Keep paging against one read snapshot while writes continue separately.
            session.connection().exec_driver_sql("BEGIN")
            for offset in range(0, 2**31, 200):
                rows = load_entries(session, query.offset(offset).limit(200))
                results.extend(rows)
                if len(rows) < 200:
                    break
        return results


def get_invoice(session: Session, key: str) -> m.Invoice:
    """Read an invoice or raise the domain error used by registry UI actions."""
    invoice = session.get(m.Invoice, key)
    if invoice is None:
        raise RegistryError("The saved invoice is unavailable.")
    return invoice


def matching(filters: Filters):
    """Apply relational filters and exact Decimal collation for amount filters."""
    inv = m.Invoice
    query = (
        select(inv, m.Vendor.name, m.Document.filename, m.Document.source)
        .join(m.Document, m.Document.id == inv.id)
        .outerjoin(m.Vendor, m.Vendor.id == inv.vendor_id)
    )
    if filters.archived == "active":
        query = query.where(inv.archived_at.is_(None))
    elif filters.archived == "archived":
        query = query.where(inv.archived_at.is_not(None))
    if filters.approved_only:
        query = query.where(inv.review_status == ReviewState.APPROVED)
    if filters.query.strip():
        needle = filters.query.strip()
        query = query.where(
            or_(
                *(
                    column.icontains(needle, autoescape=True)
                    for column in (inv.number, m.Vendor.name, m.Document.filename)
                )
            )
        )
    for column, value in (
        (inv.vendor_id, filters.vendor_id),
        (inv.currency, filters.currency),
        (inv.review_status, filters.review),
        (inv.validation_status, filters.validation),
        (inv.invoice_type, filters.invoice_type),
    ):
        if value is not None:
            query = query.where(column == value)
    amount = cast(inv.grand_total, String).collate("decimal_value")
    if filters.minimum is not None:
        query = query.where(amount >= format(filters.minimum, "f"))
    if filters.maximum is not None:
        query = query.where(amount <= format(filters.maximum, "f"))
    if filters.start:
        query = query.where(inv.invoice_date >= filters.start)
    if filters.end:
        query = query.where(inv.invoice_date <= filters.end)
    order = {
        "recent": inv.updated_at.desc(),
        "invoice_date": inv.invoice_date.desc(),
        "due_date": inv.due_date.asc().nulls_last(),
        "amount": amount.desc().nulls_last(),
        "vendor": m.Vendor.name.asc(),
    }
    return query.order_by(order.get(filters.sort, order["recent"]), inv.id)


def _group_report_rows(session, model, ids, order):
    groups = defaultdict(list)
    for row in session.scalars(
        select(model).where(model.invoice_id.in_(ids)).order_by(order)
    ):
        groups[row.invoice_id].append(row)
    return groups


def load_entries(session: Session, query) -> list[Entry]:
    """Load one page and its ledger in two SQL queries."""
    records = session.execute(query).all()
    if not records:
        return []
    groups = {}
    for event in session.scalars(
        select(m.Payment)
        .where(m.Payment.invoice_id.in_([row[0].id for row in records]))
        .order_by(m.Payment.paid_on, m.Payment.created_at, m.Payment.id)
    ):
        groups.setdefault(event.invoice_id, []).append(event)
    return [
        Entry(inv, vendor, filename, source, tuple(groups.get(inv.id, ())))
        for inv, vendor, filename, source in records
    ]
