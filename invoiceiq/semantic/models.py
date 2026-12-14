"""Invoice values and evidence produced by the semantic extractor."""

from datetime import date
from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, Field

from invoiceiq.extraction.models import Box, DocumentResult, Method

Value = Decimal | date | str


class FieldStatus(StrEnum):
    """Extraction outcomes interpreted by the inspection workspace."""

    EXTRACTED = "extracted"
    MISSING = "missing"
    AMBIGUOUS = "ambiguous"
    LOW_CONFIDENCE = "low_confidence"
    DERIVED = "derived"
    REQUIRES_REVIEW = "requires_review"


class Evidence(BaseModel):
    """Available source evidence and an uncalibrated ranking score."""

    raw: str
    source_text: str | None = None
    value: Value | None = None
    page: int
    box: Box | None = None
    method: Method
    label: str | None = None
    ocr_confidence: float | None = None
    score: float
    warnings: list[str] = Field(default_factory=list)


class InvoiceField(BaseModel):
    """A selected value, its source, and useful competing interpretations."""

    value: Value | None = None
    status: FieldStatus = FieldStatus.MISSING
    source: Evidence | None = None
    alternatives: list[Evidence] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class InvoiceItem(BaseModel):
    """A detected line item with evidence for each available column."""

    page: int | None
    fields: dict[str, InvoiceField]


class InvoiceData(BaseModel):
    """Structured invoice information and semantic extraction time."""

    fields: dict[str, InvoiceField]
    items: list[InvoiceItem] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    seconds: float = 0


class InvoiceResult(BaseModel):
    """Combined structured invoice and Phase 2 document result."""

    document: DocumentResult
    invoice: InvoiceData
