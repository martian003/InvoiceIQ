"""Report scope, delivery presets and workbook schema."""

from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum

EXEC = "Executive Summary"
REGISTER = "Invoice Register"
LINES = "Line Items"
DIRECTORY = "Vendor Directory"
VENDORS = "Vendor Analysis"
TAX = "Tax Summary"
MONTH = "Monthly Expenses"
PAYMENTS = "Payment History"
PAYABLE = "Accounts Payable"
AGING = "Aging Analysis"
VALIDATION = "Validation Issues"
DUPLICATES = "Duplicate Report"
HISTORY = "Review History"
METHOD = "Methodology"

COLUMNS = {
    EXEC: ("Measure", "Value"),
    REGISTER: (
        "Invoice ID",
        "Document ID",
        "Invoice number",
        "Invoice date",
        "Due date",
        "Vendor name",
        "Customer name",
        "Purchase order number",
        "Currency",
        "Subtotal",
        "Discount",
        "Shipping charges",
        "Additional charges",
        "Tax amount",
        "Grand total",
        "Amount paid",
        "Outstanding balance",
        "Payment status",
        "Review status",
        "Validation status",
        "Duplicate status",
        "Source filename",
        "Processing method",
    ),
    LINES: (
        "Invoice ID",
        "Invoice number",
        "Vendor",
        "Invoice date",
        "Currency",
        "Line-item identifier",
        "Product or service description",
        "SKU",
        "Quantity",
        "Unit",
        "Unit price",
        "Discount",
        "Tax rate",
        "Tax amount",
        "Line total",
        "Extraction status",
    ),
    DIRECTORY: (
        "Vendor ID",
        "Vendor name",
        "Tax identification number",
        "Address",
        "Email",
        "Phone number",
        "Invoice count",
        "First invoice date",
        "Most recent invoice date",
    ),
    VENDORS: (
        "Vendor name",
        "Currency",
        "Invoice count",
        "Approved invoice count",
        "Total invoiced amount",
        "Average invoice value",
        "Total tax",
        "Total paid amount",
        "Outstanding balance",
        "Overdue balance",
        "Vendor spending concentration",
    ),
    TAX: (
        "Invoice number",
        "Vendor",
        "Invoice date",
        "Currency",
        "Tax type",
        "Taxable amount",
        "Tax rate",
        "Tax amount",
    ),
    MONTH: (
        "Reporting month",
        "Currency",
        "Invoice count",
        "Approved invoice count",
        "Total invoiced amount",
        "Total tax",
        "Total discounts",
        "Average invoice value",
        "Month-over-month change",
        "Cumulative invoiced spending",
    ),
    PAYMENTS: (
        "Payment ID",
        "Invoice ID",
        "Invoice number",
        "Vendor",
        "Payment date",
        "Currency",
        "Payment amount",
        "Payment method",
        "Payment reference",
        "Payment notes",
        "Payment record status",
        "Reverses payment ID",
    ),
    PAYABLE: (
        "Invoice number",
        "Vendor",
        "Invoice date",
        "Due date",
        "Currency",
        "Grand total",
        "Amount paid",
        "Outstanding balance",
        "Days until due",
        "Days overdue",
        "Payment status",
        "Review status",
    ),
    AGING: (
        "Currency",
        "Aging bucket",
        "Invoice count",
        "Outstanding balance",
        "Percentage of outstanding balance",
    ),
    VALIDATION: (
        "Invoice ID",
        "Invoice number",
        "Vendor",
        "Validation rule",
        "Category",
        "Severity",
        "Affected field",
        "Observed value",
        "Expected value",
        "Difference",
        "Validation status",
        "Explanation",
        "Recommended action",
        "Source page",
    ),
    DUPLICATES: (
        "Source invoice ID",
        "Candidate invoice ID",
        "Source invoice number",
        "Candidate invoice number",
        "Vendor",
        "Duplicate classification",
        "Matching evidence",
        "Conflicting evidence",
        "Similarity indicators",
        "Review decision",
    ),
    HISTORY: (
        "Invoice ID",
        "Invoice number",
        "Action type",
        "Affected field",
        "Previous value",
        "Updated value",
        "Reviewer designation",
        "Review notes",
        "Override reason",
        "Timestamp",
    ),
    METHOD: ("Topic", "Details"),
}
SHEETS = tuple(COLUMNS)
CHARTS = (
    "Monthly spending",
    "Monthly invoice volume",
    "Vendor spending",
    "Vendor concentration",
    "Tax breakdown",
    "Payment status",
    "Accounts payable aging",
)
PRESETS = {
    "Basic Invoice Extraction": ((REGISTER, LINES, TAX), ("Tax breakdown",)),
    "Accounts Payable Report": (
        (EXEC, REGISTER, VENDORS, PAYMENTS, PAYABLE, AGING),
        (
            "Vendor spending",
            "Vendor concentration",
            "Payment status",
            "Accounts payable aging",
        ),
    ),
    "Data Quality and Audit Report": (
        (REGISTER, VALIDATION, DUPLICATES, HISTORY, METHOD),
        (),
    ),
    "Complete Business Report": (SHEETS, CHARTS),
}


class Source(StrEnum):
    """Available isolated report scopes."""

    SAVED = "Saved registry"
    SESSION = "Current session"
    BOTH = "Saved registry and current session"


class ReportError(ValueError):
    """A report request cannot be fulfilled within its selected scope or limits."""


@dataclass(frozen=True)
class ReportConfig:
    """User-selected cutoff, scope, disclosure and export limits."""

    title: str = "InvoiceIQ Business Report"
    organization: str = ""
    as_of: date = field(default_factory=date.today)
    start: date | None = None
    end: date | None = None
    source: Source = Source.SAVED
    vendors: tuple[str, ...] = ()
    currencies: tuple[str, ...] = ()
    invoice_types: tuple[str, ...] = ()
    payment_statuses: tuple[str, ...] = ()
    review_statuses: tuple[str, ...] = ()
    validation_statuses: tuple[str, ...] = ()
    sheets: tuple[str, ...] = SHEETS
    charts: tuple[str, ...] = CHARTS
    register_columns: tuple[str, ...] = COLUMNS[REGISTER]
    include_sensitive: bool = False
    include_archived: bool = False
    include_duplicates: bool = False
    include_unreviewed: bool = False
    include_text: bool = False
    include_originals: bool = False
    max_bytes: int = 32 * 1024 * 1024
    max_records: int = 2000

    def __post_init__(self):
        if self.start and self.end and self.start > self.end:
            raise ReportError("The start date must precede or match the end date.")
        if (
            not self.title.strip()
            or len(self.title) > 120
            or len(self.organization) > 120
        ):
            raise ReportError(
                "Use a report title and organization of at most 120 characters."
            )
        for selected, allowed in (
            (self.sheets, SHEETS),
            (self.charts, CHARTS),
            (self.register_columns, COLUMNS[REGISTER]),
        ):
            if len(selected) != len(set(selected)) or set(selected) - set(allowed):
                raise ReportError(
                    "The report contains duplicate or unknown worksheet, column or chart selections."
                )
        if not self.sheets or (REGISTER in self.sheets and not self.register_columns):
            raise ReportError(
                "Select at least one worksheet and a column for the Invoice Register."
            )
        if (self.include_text or self.include_originals) and not self.include_sensitive:
            raise ReportError(
                "Extracted text and original documents require sensitive information inclusion."
            )
        if self.max_bytes < 1 or self.max_records < 1:
            raise ReportError("Export size and record limits must be positive.")
