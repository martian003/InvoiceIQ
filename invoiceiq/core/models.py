"""JSON-serializable invoice and document records."""

from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field


class ProcessingStatus(StrEnum):
    """Document lifecycle states."""

    UPLOADED = "uploaded"
    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    NEEDS_REVIEW = "needs_review"
    FAILED = "failed"


class Address(BaseModel):
    """Postal address with independently optional components."""

    street: str | None = None
    city: str | None = None
    region: str | None = None
    postal_code: str | None = None
    country: str | None = None


class Party(BaseModel):
    """Vendor or customer identity."""

    name: str | None = None
    address: Address | None = None
    tax_id: str | None = None


class Currency(BaseModel):
    """Three-letter currency code and display precision."""

    code: str = Field(pattern=r"^[A-Z]{3}$")
    minor_units: int = Field(default=2, ge=0, le=4)


class Discount(BaseModel):
    """Documented reduction in price."""

    amount: Decimal | None = None
    rate: Decimal | None = None


class Tax(BaseModel):
    """Tax component with an optional base, rate and amount."""

    name: str | None = None
    rate: Decimal | None = None
    taxable_base: Decimal | None = None
    amount: Decimal | None = None


class LineItem(BaseModel):
    """A displayed product or service line."""

    description: str | None = None
    sku: str | None = None
    quantity: Decimal | None = None
    unit_price: Decimal | None = None
    discount: Discount | None = None
    tax_rate: Decimal | None = None
    tax_amount: Decimal | None = None
    total: Decimal | None = None


class Payment(BaseModel):
    """Settlement instructions."""

    terms: str | None = None
    method: str | None = None


class InvoiceMetadata(BaseModel):
    """Invoice identifiers and dates."""

    number: str | None = None
    invoice_date: date | None = None
    due_date: date | None = None
    purchase_order: str | None = None


class ExtractionConfidence(BaseModel):
    """Optional evidence for a field confidence score."""

    score: float | None = Field(default=None, ge=0, le=1)
    source: str | None = None


class ExtractedField(BaseModel):
    """Original extraction and its separately normalized value."""

    raw: str | None = None
    normalized: Any = None
    confidence: ExtractionConfidence | None = None
    page: int | None = Field(default=None, ge=1)


class DocumentMetadata(BaseModel):
    """Metadata measured directly from an accepted file."""

    id: UUID
    filename: str
    format: Literal["pdf", "png", "jpeg"]
    size_bytes: int
    sha256: str
    page_count: int | None = None
    width: int | None = None
    height: int | None = None
    status: ProcessingStatus = ProcessingStatus.UPLOADED


class ValidationResult(BaseModel):
    """Result of a single validation rule."""

    code: str
    outcome: Literal["pass", "warning", "error"]
    field: str | None = None
    message: str | None = None


class Invoice(BaseModel):
    """Partial or complete normalized invoice data."""

    metadata: InvoiceMetadata = Field(default_factory=InvoiceMetadata)
    vendor: Party | None = None
    customer: Party | None = None
    billing_address: Address | None = None
    shipping_address: Address | None = None
    line_items: list[LineItem] = Field(default_factory=list)
    taxes: list[Tax] | None = None
    subtotal: Decimal | None = None
    discount: Discount | None = None
    shipping: Decimal | None = None
    total_tax: Decimal | None = None
    grand_total: Decimal | None = None
    currency: Currency | None = None
    tax_inclusive: bool | None = None
    payment: Payment | None = None
    extracted_fields: dict[str, ExtractedField] = Field(default_factory=dict)
    validation: list[ValidationResult] = Field(default_factory=list)
