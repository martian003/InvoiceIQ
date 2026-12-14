"""Validation policy and serializable rule results."""

from datetime import date
from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, Field

from invoiceiq.semantic.models import Evidence, InvoiceData, InvoiceField, Value


class Outcome(StrEnum):
    """Execution status of a validation check."""

    PASSED = "passed"
    FAILED = "failed"
    WARNING = "warning"
    NOT_APPLICABLE = "not_applicable"
    UNABLE = "unable_to_evaluate"


class Severity(StrEnum):
    """Operational importance of an active finding."""

    INFORMATION = "information"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"


class Policy(BaseModel, frozen=True):
    """Configurable document requirements and accounting conventions."""

    required: tuple[str, ...] = (
        "invoice_number",
        "invoice_date",
        "vendor_name",
        "currency",
        "grand_total",
    )
    require_customer: bool = False
    require_subtotal: bool = False
    require_tax: bool = False
    require_vendor_tax_id: bool = False
    require_items: bool = False
    pricing: bool | None = None
    line_totals_include_tax: bool | None = None
    absent_zero: frozenset[str] = frozenset()
    taxable_charges: tuple[str, ...] = ()
    discount_before_tax: bool | None = None
    discount_basis: str = Field(default="net", pattern="^(net|gross)$")
    rounding: Decimal = Field(default=Decimal("0.01"), ge=0)
    future_days: int = Field(default=3, ge=0)
    as_of: date = Field(default_factory=date.today)
    accepted_currencies: frozenset[str] = frozenset(
        [
            "INR",
            "USD",
            "EUR",
            "GBP",
            "CAD",
            "AUD",
            "NZD",
            "SGD",
            "HKD",
            "JPY",
            "CNY",
            "CHF",
            "AED",
            "SAR",
            "ZAR",
            "BRL",
            "MXN",
            "NOK",
            "SEK",
            "DKK",
            "PLN",
            "KRW",
            "KWD",
            "BHD",
            "OMR",
            "JOD",
            "TND",
            "CLP",
            "VND",
        ]
    )


class Finding(BaseModel):
    """A rule result with expected and observed values kept separate."""

    rule_id: str
    name: str
    category: str
    severity: Severity
    field: str | None = None
    observed: Value | None = None
    expected: Value | None = None
    difference: Decimal | None = None
    explanation: str
    action: str
    source: Evidence | None = None
    status: Outcome
    cause: str | None = None

    @property
    def unresolved(self) -> bool:
        """Return whether a reviewer should consider this finding."""
        return self.status in {Outcome.FAILED, Outcome.WARNING, Outcome.UNABLE}


class ValidationReport(BaseModel):
    """Complete result for the current invoice version."""

    findings: list[Finding]
    policy: Policy

    @property
    def blocking(self) -> list[Finding]:
        """Return blocking findings that need resolution or explicit override."""
        return [
            row
            for row in self.findings
            if row.unresolved and row.severity in {Severity.ERROR, Severity.CRITICAL}
        ]


class CheckContext(BaseModel):
    """Evidence available to registry rules."""

    invoice: InvoiceData
    policy: Policy
    raw_text: str = ""
    partial: bool = False
    document_failed: bool = False
    absent_confirmed: frozenset[str] = frozenset()
    confirmed_fields: frozenset[str] = frozenset()
    extraction_missing: frozenset[str] = frozenset()

    def field(self, key: str) -> InvoiceField:
        """Resolve a header or indexed item field."""
        parts = key.split(".")
        if parts[0] == "items" and len(parts) == 3:
            return self.invoice.items[int(parts[1])].fields.get(
                parts[2], InvoiceField()
            )
        return self.invoice.fields.get(key, InvoiceField())

    def result(
        self,
        rule_id: str,
        name: str,
        category: str,
        field: str | None,
        status: Outcome,
        severity: Severity,
        explanation: str,
        action: str,
        **details,
    ) -> Finding:
        """Attach available provenance to a rule outcome."""
        if field:
            source = self.field(field).source
            if source is not None:
                details["source"] = source
        return Finding(
            rule_id=rule_id,
            name=name,
            category=category,
            field=field,
            status=status,
            severity=severity,
            explanation=explanation,
            action=action,
            **details,
        )
