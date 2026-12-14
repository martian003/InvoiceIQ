"""Currency-separated expense metrics, vendor intelligence and accounts payable aging."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from statistics import mean

from rapidfuzz.fuzz import ratio
from sqlalchemy import select

from invoiceiq.validation.review import ReviewState

from . import models as m
from .payments import Balance, balance
from .repository import Entry, Registry, normalized_name

ZERO = Decimal(0)
AGING = (
    "Not yet due",
    "1–30 days overdue",
    "31–60 days overdue",
    "61–90 days overdue",
    "More than 90 days overdue",
    "Unknown due date",
)


@dataclass(frozen=True)
class ReportingEntry:
    """An invoice with balances calculated for a single selected date."""

    entry: Entry
    balance: Balance

    @property
    def invoice(self) -> m.Invoice:
        """Expose source amounts for report grouping."""
        return self.entry.invoice


def as_of_entries(
    entries: list[Entry], as_of: date, *, approved_only: bool = False
) -> list[ReportingEntry]:
    """Exclude future invoices and apply default approval and archive boundaries."""
    return [
        ReportingEntry(entry, balance(entry.invoice, entry.payments, as_of))
        for entry in entries
        if not entry.invoice.archived_at
        and entry.invoice.review_status != ReviewState.DUPLICATE
        and (not approved_only or entry.invoice.review_status == ReviewState.APPROVED)
        and (entry.invoice.invoice_date is None or entry.invoice.invoice_date <= as_of)
    ]


def by_currency(
    entries: list[ReportingEntry],
) -> dict[str | None, list[ReportingEntry]]:
    """Partition reports by declared invoice currency."""
    grouped = defaultdict(list)
    for row in entries:
        grouped[row.invoice.currency].append(row)
    return dict(grouped)


def _sum(values) -> Decimal | None:
    observed = [value for value in values if value is not None]
    return sum(observed, ZERO) if observed else None


def _average(values) -> Decimal | None:
    observed = [value for value in values if value is not None]
    return mean(observed) if observed else None


def totals(entries: list[ReportingEntry]) -> dict:
    """Compute known totals for a single currency. Count unobservable balances."""
    currencies = {row.invoice.currency for row in entries}
    if len(currencies) > 1:
        raise ValueError(
            "Partition invoices by currency before calculating monetary totals."
        )
    monetary = bool(currencies - {None})
    return {
        "invoices": len(entries),
        "approved_invoices": sum(
            row.invoice.review_status == ReviewState.APPROVED for row in entries
        ),
        "invoiced": _sum(row.invoice.grand_total for row in entries)
        if monetary
        else None,
        "approved_value": _sum(
            row.invoice.grand_total
            for row in entries
            if row.invoice.review_status == ReviewState.APPROVED
        )
        if monetary
        else None,
        "average": _average(row.invoice.grand_total for row in entries)
        if monetary
        else None,
        "tax": _sum(row.invoice.total_tax for row in entries) if monetary else None,
        "discount": _sum(row.invoice.discount for row in entries) if monetary else None,
        "shipping": _sum(row.invoice.shipping for row in entries) if monetary else None,
        "paid": _sum(row.balance.paid for row in entries) if monetary else None,
        "recorded_cash": _sum(row.balance.manual_paid for row in entries)
        if monetary
        else None,
        "outstanding": _sum(
            row.balance.outstanding
            for row in entries
            if row.balance.outstanding is not None and row.balance.outstanding > ZERO
        )
        if monetary
        else None,
        "credits": _sum(
            -row.balance.outstanding
            for row in entries
            if row.balance.outstanding is not None and row.balance.outstanding < ZERO
        )
        if monetary
        else None,
        "unknown_balances": sum(row.balance.outstanding is None for row in entries),
        "unknown_invoice_totals": sum(
            row.invoice.grand_total is None for row in entries
        ),
        "overdue": sum(row.balance.overdue for row in entries),
    }


def time_series(entries: list[ReportingEntry], period: str = "month") -> list[dict]:
    """Summarize posted invoice dates and cumulative invoiced spending."""
    if period not in {"month", "quarter", "year"}:
        raise ValueError("Unsupported reporting period.")
    groups = defaultdict(list)
    for row in entries:
        day = row.invoice.invoice_date
        if day:
            label = (
                day.strftime("%Y-%m")
                if period == "month"
                else f"{day.year}-Q{(day.month - 1) // 3 + 1}"
                if period == "quarter"
                else str(day.year)
            )
            groups[label].append(row)
    previous = None
    previous_index = None
    cumulative = ZERO
    output = []
    for label, rows in sorted(groups.items()):
        anchor = rows[0].invoice.invoice_date
        quarter = (anchor.month - 1) // 3
        index = (
            anchor.year * 12 + anchor.month
            if period == "month"
            else anchor.year * 4 + quarter
            if period == "quarter"
            else anchor.year
        )
        summary = totals(rows)
        billed = summary["invoiced"]
        if billed is not None:
            cumulative += billed
        if previous_index != index - 1 or billed is None or not previous:
            change = None
        else:
            change = (billed - previous) / abs(previous) * 100
        output.append(
            {
                "period": label,
                "invoiced": billed,
                "invoices": len(rows),
                "change_percent": change,
                "cumulative": cumulative if billed is not None else None,
            }
        )
        previous = billed
        previous_index = index
    return output


def vendor_totals(entries: list[ReportingEntry]) -> list[dict]:
    """Calculate one vendor row per currency with value and concentration."""
    groups = defaultdict(list)
    for row in entries:
        groups[
            row.invoice.vendor_id,
            row.entry.vendor or "Unknown vendor",
            row.invoice.currency,
        ].append(row)
    currency_totals = {
        code: totals(rows)["invoiced"] for code, rows in by_currency(entries).items()
    }
    output = []
    for (key, name, code), rows in groups.items():
        summary = totals(rows)
        dates = [row.invoice.invoice_date for row in rows if row.invoice.invoice_date]
        total = currency_totals[code]
        share = (
            summary["invoiced"] / total * 100
            if total and total > ZERO and summary["invoiced"] is not None
            else None
        )
        output.append(
            {
                "vendor_id": key,
                "vendor": name,
                "currency": code,
                **summary,
                "first_invoice": min(dates, default=None),
                "latest_invoice": max(dates, default=None),
                "concentration_percent": share,
            }
        )
    return sorted(
        output,
        key=lambda row: (
            row["currency"] or "",
            -(row["invoiced"] or ZERO),
            row["vendor"],
        ),
    )


def vendor_candidates(vendor: m.Vendor, others: list[m.Vendor]) -> list[dict]:
    """Offer vendor-match candidates without automatically merging profiles."""
    candidates = []
    for other in others:
        if vendor.id == other.id:
            continue
        if (
            vendor.tax_id
            and other.tax_id
            and normalized_name(vendor.tax_id) != normalized_name(other.tax_id)
        ):
            continue
        score = ratio(vendor.normalized_name, other.normalized_name)
        tax = bool(
            vendor.tax_id
            and other.tax_id
            and normalized_name(vendor.tax_id) == normalized_name(other.tax_id)
        )
        if tax or score >= 85:
            candidates.append(
                {
                    "vendor": other.name,
                    "tax_match": tax,
                    "name_similarity": round(score, 1),
                }
            )
    return sorted(
        candidates, key=lambda row: (not row["tax_match"], -row["name_similarity"])
    )


def aging(entries: list[ReportingEntry], as_of: date) -> list[dict]:
    """Group strictly positive known balances by due date and currency."""
    groups = defaultdict(list)
    for row in entries:
        code, due = row.invoice.currency, row.invoice.due_date
        amount = row.balance.outstanding
        if not code or amount is None or amount <= ZERO:
            continue
        days = (as_of - due).days if due else None
        index = (
            5
            if days is None
            else 0
            if days <= 0
            else 1
            if days <= 30
            else 2
            if days <= 60
            else 3
            if days <= 90
            else 4
        )
        groups[code, index].append(amount)
    return [
        {
            "currency": code,
            "bucket": AGING[index],
            "invoices": len(amounts),
            "balance": sum(amounts, ZERO),
        }
        for (code, index), amounts in sorted(groups.items())
    ]


def obligations(
    entries: list[ReportingEntry], as_of: date, *, horizon: int = 30
) -> list[dict]:
    """Return upcoming positive obligations with known due dates and balances."""
    return sorted(
        [
            {
                "invoice": row.invoice.number,
                "vendor": row.entry.vendor,
                "due_date": row.invoice.due_date,
                "currency": row.invoice.currency,
                "outstanding": row.balance.outstanding,
            }
            for row in entries
            if row.invoice.due_date
            and 0 <= (row.invoice.due_date - as_of).days <= horizon
            and row.invoice.currency
            and row.balance.outstanding is not None
            and row.balance.outstanding > ZERO
        ],
        key=lambda row: row["due_date"],
    )


def product_totals(registry: Registry, entries: list[ReportingEntry]) -> list[dict]:
    """Aggregate descriptions and comparable quantities without inferring product categories."""
    lookup = {
        entry.invoice.id: entry.invoice for entry in entries if entry.invoice.currency
    }
    groups = defaultdict(list)
    keys = list(lookup)
    with registry.database.session() as session:
        for offset in range(0, len(keys), 200):
            for line in session.scalars(
                select(m.LineItem).where(
                    m.LineItem.invoice_id.in_(keys[offset : offset + 200])
                )
            ):
                invoice = lookup[line.invoice_id]
                if line.description and (
                    not line.currency or line.currency == invoice.currency
                ):
                    period = (
                        invoice.invoice_date.strftime("%Y-%m")
                        if invoice.invoice_date
                        else "Undated"
                    )
                    groups[
                        invoice.currency,
                        normalized_name(line.description),
                        line.unit or "",
                        period,
                    ].append(line)
    return [
        {
            "currency": code,
            "description": rows[0].description,
            "unit": unit or None,
            "period": period,
            "line_count": len(rows),
            "quantity": _sum(row.quantity for row in rows) if unit else None,
            "spend": _sum(row.total for row in rows),
            "average_unit_price": _average(row.unit_price for row in rows)
            if unit
            else None,
        }
        for (code, _, unit, period), rows in groups.items()
    ]


def tax_totals(registry: Registry, entries: list[ReportingEntry]) -> list[dict]:
    """Group stated components without double-counting the total-tax column."""
    invoices = {
        entry.invoice.id: entry.invoice for entry in entries if entry.invoice.currency
    }
    groups = defaultdict(list)
    keys = list(invoices)
    with registry.database.session() as session:
        for offset in range(0, len(keys), 200):
            for tax in session.scalars(
                select(m.Tax).where(m.Tax.invoice_id.in_(keys[offset : offset + 200]))
            ):
                invoice = invoices[tax.invoice_id]
                month = (
                    invoice.invoice_date.strftime("%Y-%m")
                    if invoice.invoice_date
                    else "Undated"
                )
                groups[invoice.currency, month, tax.kind].append(tax.amount)
    return [
        {"currency": code, "period": period, "tax": kind, "amount": _sum(values)}
        for (code, period, kind), values in sorted(groups.items())
    ]


def status_counts(entries: list[ReportingEntry]) -> dict:
    """Count observed payment statuses without converting currency."""
    return dict(Counter(row.balance.status.value for row in entries))
