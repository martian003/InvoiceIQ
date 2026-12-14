"""Relational registry schema with lossless SQLite Decimal storage."""

from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    CheckConstraint,
    ForeignKey,
    Index,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import TypeDecorator


def now() -> datetime:
    """Return the current UTC time with SQLite-compatible naive storage."""
    return datetime.now(UTC).replace(tzinfo=None)


class DecimalText(TypeDecorator[Decimal]):
    """Store Decimal as plain decimal text, recovering its exact value on load."""

    impl = Text
    cache_ok = True

    def process_bind_param(self, value, dialect):
        """Convert finite Decimal values to lossless base-ten strings."""
        if value is None:
            return None
        if not isinstance(value, (Decimal, int, str)):
            raise TypeError(
                "Financial values require Decimal, integer or decimal text."
            )
        number = Decimal(value)
        if not number.is_finite():
            raise ValueError("Financial values must be finite.")
        return format(number, "f")

    def process_result_value(self, value, dialect):
        """Return a Decimal without passing through floating point."""
        return Decimal(value) if value is not None else None


class Base(DeclarativeBase):
    """Root metadata for the relational registry."""


class Document(Base):
    """Stored processing metadata and optional explicitly retained source file."""

    __tablename__ = "documents"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    original_name: Mapped[str | None] = mapped_column(String(255))
    filename: Mapped[str] = mapped_column(String(120))
    sha256: Mapped[str | None] = mapped_column(String(64), unique=True)
    format: Mapped[str] = mapped_column(String(16))
    size_bytes: Mapped[int | None]
    page_count: Mapped[int | None]
    processing_method: Mapped[str | None] = mapped_column(String(24))
    processing_status: Mapped[str] = mapped_column(String(32))
    source: Mapped[str] = mapped_column(String(24), index=True)
    uploaded_at: Mapped[datetime | None]
    processed_at: Mapped[datetime | None]
    duration: Mapped[float | None]
    original_bytes: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)


class Vendor(Base):
    """Vendor profile keyed by normalized tax ID or exact normalized name."""

    __tablename__ = "vendors"

    id: Mapped[int] = mapped_column(primary_key=True)
    identity: Mapped[str] = mapped_column(String(512), unique=True)
    name: Mapped[str] = mapped_column(String(255))
    normalized_name: Mapped[str] = mapped_column(String(255), index=True)
    tax_id: Mapped[str | None] = mapped_column(String(120), index=True)
    address: Mapped[str | None]
    email: Mapped[str | None]
    phone: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(default=now)
    updated_at: Mapped[datetime] = mapped_column(default=now)


class Customer(Base):
    """Customer identity and available contact details."""

    __tablename__ = "customers"

    id: Mapped[int] = mapped_column(primary_key=True)
    identity: Mapped[str] = mapped_column(String(512), unique=True)
    name: Mapped[str] = mapped_column(String(255))
    tax_id: Mapped[str | None]
    billing_address: Mapped[str | None]
    shipping_address: Mapped[str | None]
    email: Mapped[str | None]
    phone: Mapped[str | None]


class Invoice(Base):
    """Current indexed invoice values. Evidence lives in linked snapshots."""

    __tablename__ = "invoices"
    __table_args__ = (
        Index(
            "ix_invoices_reporting",
            "archived_at",
            "review_status",
            "currency",
            "invoice_date",
        ),
    )

    id: Mapped[str] = mapped_column(ForeignKey("documents.id"), primary_key=True)
    vendor_id: Mapped[int | None] = mapped_column(ForeignKey("vendors.id"), index=True)
    customer_id: Mapped[int | None] = mapped_column(ForeignKey("customers.id"))
    number: Mapped[str | None] = mapped_column(String(100), index=True)
    invoice_date: Mapped[date | None] = mapped_column(index=True)
    due_date: Mapped[date | None] = mapped_column(index=True)
    purchase_order: Mapped[str | None]
    invoice_type: Mapped[str | None]
    currency: Mapped[str | None] = mapped_column(String(3))
    subtotal: Mapped[Decimal | None] = mapped_column(DecimalText())
    discount: Mapped[Decimal | None] = mapped_column(DecimalText())
    shipping: Mapped[Decimal | None] = mapped_column(DecimalText())
    additional_charges: Mapped[Decimal | None] = mapped_column(DecimalText())
    total_tax: Mapped[Decimal | None] = mapped_column(DecimalText())
    grand_total: Mapped[Decimal | None] = mapped_column(DecimalText())
    extracted_paid: Mapped[Decimal | None] = mapped_column(DecimalText())
    extracted_due: Mapped[Decimal | None] = mapped_column(DecimalText())
    opening_override: Mapped[Decimal | None] = mapped_column(DecimalText())
    payment_terms: Mapped[str | None]
    review_status: Mapped[str] = mapped_column(String(32))
    validation_status: Mapped[str] = mapped_column(String(32))
    revision: Mapped[int] = mapped_column(default=1)
    created_at: Mapped[datetime] = mapped_column(default=now)
    updated_at: Mapped[datetime] = mapped_column(default=now)
    archived_at: Mapped[datetime | None]


class LineItem(Base):
    """Indexed order of the current invoice's item rows."""

    __tablename__ = "line_items"
    __table_args__ = (UniqueConstraint("invoice_id", "position"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    invoice_id: Mapped[str] = mapped_column(
        ForeignKey("invoices.id", ondelete="CASCADE")
    )
    position: Mapped[int]
    description: Mapped[str | None]
    sku: Mapped[str | None]
    quantity: Mapped[Decimal | None] = mapped_column(DecimalText())
    unit: Mapped[str | None]
    currency: Mapped[str | None] = mapped_column(String(3))
    unit_price: Mapped[Decimal | None] = mapped_column(DecimalText())
    discount: Mapped[Decimal | None] = mapped_column(DecimalText())
    tax_rate: Mapped[Decimal | None] = mapped_column(DecimalText())
    tax_amount: Mapped[Decimal | None] = mapped_column(DecimalText())
    total: Mapped[Decimal | None] = mapped_column(DecimalText())


class Tax(Base):
    """Current stated tax components and available bases and rates."""

    __tablename__ = "tax_breakdown"
    __table_args__ = (UniqueConstraint("invoice_id", "kind"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    invoice_id: Mapped[str] = mapped_column(
        ForeignKey("invoices.id", ondelete="CASCADE")
    )
    kind: Mapped[str] = mapped_column(String(16))
    rate: Mapped[Decimal | None] = mapped_column(DecimalText())
    base: Mapped[Decimal | None] = mapped_column(DecimalText())
    amount: Mapped[Decimal | None] = mapped_column(DecimalText())


class Finding(Base):
    """Current validation rules, observations and optional source evidence."""

    __tablename__ = "validation_results"

    id: Mapped[int] = mapped_column(primary_key=True)
    invoice_id: Mapped[str] = mapped_column(
        ForeignKey("invoices.id", ondelete="CASCADE"), index=True
    )
    rule: Mapped[str]
    category: Mapped[str]
    severity: Mapped[str]
    status: Mapped[str]
    observed: Mapped[str | None]
    expected: Mapped[str | None]
    explanation: Mapped[str]
    details: Mapped[dict] = mapped_column(JSON)


class Duplicate(Base):
    """Directed cross-invoice evidence and disposition."""

    __tablename__ = "duplicate_relationships"
    __table_args__ = (
        UniqueConstraint("invoice_id", "candidate_id"),
        CheckConstraint("invoice_id <> candidate_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    invoice_id: Mapped[str] = mapped_column(
        ForeignKey("invoices.id", ondelete="CASCADE")
    )
    candidate_id: Mapped[str] = mapped_column(
        ForeignKey("invoices.id", ondelete="CASCADE"), index=True
    )
    classification: Mapped[str]
    evidence: Mapped[dict] = mapped_column(JSON)
    decision: Mapped[str | None]


class Version(Base):
    """Immutable original extraction and complete snapshots of saved review versions."""

    __tablename__ = "review_versions"
    __table_args__ = (UniqueConstraint("invoice_id", "revision"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    invoice_id: Mapped[str] = mapped_column(
        ForeignKey("invoices.id", ondelete="CASCADE")
    )
    revision: Mapped[int]
    snapshot: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(default=now)


class Audit(Base):
    """Append-only review, registry and payment history in the application."""

    __tablename__ = "audit_events"
    __table_args__ = (UniqueConstraint("invoice_id", "event_key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    invoice_id: Mapped[str] = mapped_column(
        ForeignKey("invoices.id", ondelete="CASCADE")
    )
    event_key: Mapped[str] = mapped_column(String(80))
    action: Mapped[str] = mapped_column(String(40))
    reviewer: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(default=now)
    details: Mapped[dict] = mapped_column(JSON)


class Payment(Base):
    """Manual payment ledger with append-only targeted reversals."""

    __tablename__ = "payments"
    __table_args__ = (Index("ix_payments_invoice_date", "invoice_id", "paid_on"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    invoice_id: Mapped[str] = mapped_column(
        ForeignKey("invoices.id", ondelete="CASCADE")
    )
    paid_on: Mapped[date]
    amount: Mapped[Decimal] = mapped_column(DecimalText())
    currency: Mapped[str] = mapped_column(String(3))
    method: Mapped[str | None]
    reference: Mapped[str | None]
    notes: Mapped[str | None]
    reverses_id: Mapped[str | None] = mapped_column(
        ForeignKey("payments.id"), unique=True
    )
    created_at: Mapped[datetime] = mapped_column(default=now)
