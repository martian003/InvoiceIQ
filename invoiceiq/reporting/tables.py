"""Prepare shared workbook, CSV and JSON report data."""

from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from decimal import Decimal

from invoiceiq.registry.analytics import (
    aging,
    by_currency,
    status_counts,
    time_series,
    totals,
    vendor_totals,
)
from invoiceiq.validation.finance import decimal_value
from invoiceiq.validation.review import ReviewState

from . import config as c
from .collect import Scope, _vendor_key, value
from .security import private_field, snapshot

ZERO = Decimal(0)
TAX_KEYS = ("gst", "cgst", "sgst", "igst", "vat")
REVIEW_NEEDED = {
    ReviewState.AWAITING,
    ReviewState.VALIDATED,
    ReviewState.NEEDS,
    ReviewState.UNDER,
    ReviewState.READY,
    ReviewState.FAILED,
}


def observed_sum(values):
    """Add measured values while preserving a wholly missing group."""
    observed = [value for value in values if value is not None]
    return sum(observed, ZERO) if observed else None


def percent(numerator, denominator):
    """Compute a share only when the denominator is available and positive."""
    return (
        numerator / denominator
        if numerator is not None and denominator is not None and denominator > ZERO
        else None
    )


@dataclass(frozen=True)
class Table:
    """A named projection with stable columns even when empty."""

    heading: str
    columns: tuple[str, ...]
    rows: tuple[tuple, ...]


@dataclass(frozen=True)
class Report:
    """Shared selected rows, reporting metadata, and chart data for every format."""

    scope: Scope
    sheets: dict[str, tuple[Table, ...]]
    metadata: dict
    records: tuple[dict, ...] | None
    charts: dict


def _overdue(entries):
    return observed_sum(
        row.balance.outstanding for row in entries if row.balance.overdue
    )


def _taxes(fields):
    amounts = {kind: decimal_value(value(fields, kind)) for kind in TAX_KEYS}
    split = any(amounts[kind] is not None for kind in ("cgst", "sgst", "igst"))
    chosen = [
        kind
        for kind, amount in amounts.items()
        if amount is not None and not (kind == "gst" and split)
    ]
    if not chosen:
        chosen = ["total_tax"] if value(fields, "total_tax") is not None else []
    for kind in chosen:
        yield (
            "Total tax (unsplit)" if kind == "total_tax" else kind.upper(),
            decimal_value(value(fields, f"{kind}_base")),
            percent(decimal_value(value(fields, f"{kind}_rate")), Decimal(100)),
            decimal_value(value(fields, kind)),
        )


def _validation(review, identity, sensitive):
    for finding in review.report.findings if review.report else ():
        disclose = sensitive or not private_field(finding.field or "")
        observed = (
            finding.observed
            if sensitive or not isinstance(finding.observed, str)
            else None
        )
        expected = (
            finding.expected
            if sensitive or not isinstance(finding.expected, str)
            else None
        )
        yield (
            *identity,
            finding.name,
            finding.category,
            str(finding.severity),
            finding.field,
            observed if disclose else None,
            expected if disclose else None,
            finding.difference if disclose else None,
            str(finding.status),
            finding.explanation if disclose else "Sensitive field finding",
            finding.action if disclose else None,
            finding.source.page if finding.source else None,
        )


def _history(source, number, sensitive):
    review = source.review
    for event in review.history:
        for field, change in (event.changes or {None: {}}).items():
            disclose = sensitive or (field is not None and not private_field(field))
            old, new = change.get("before"), change.get("after")
            yield (
                review.id,
                number,
                event.action,
                field,
                old if disclose and (sensitive or not isinstance(old, str)) else None,
                new if disclose and (sensitive or not isinstance(new, str)) else None,
                event.reviewer if sensitive else "Reviewer",
                event.note if sensitive else None,
                event.reason if sensitive else None,
                event.timestamp,
            )
    for event in source.events:
        if "previous_state" not in event.details:
            yield (
                review.id,
                number,
                event.action,
                None,
                None,
                None,
                event.reviewer if sensitive else "Reviewer",
                None,
                event.details.get("reason") if sensitive else None,
                event.created_at,
            )


def _duplicates(source, scope, number):
    record = source.review
    pairs = {}
    for rule in record.duplicates.candidates if record.duplicates else ():
        pairs[rule.document_id] = (
            str(rule.classification),
            rule.criteria,
            rule.conflicts,
            rule.indicators,
            record.decisions.get(rule.document_id),
        )
    for candidate in source.stored_duplicates:
        evidence = candidate.evidence
        pairs[candidate.candidate_id] = (
            candidate.classification,
            evidence.get("criteria", []),
            evidence.get("conflicts", []),
            evidence.get("indicators", {}),
            candidate.decision or record.decisions.get(candidate.candidate_id),
        )
    for target, (
        classification,
        matches,
        conflicts,
        indicators,
        decision,
    ) in pairs.items():
        yield (
            record.id,
            target,
            number,
            scope.invoice_numbers.get(target),
            source.entry.vendor,
            classification,
            "; ".join(matches),
            "; ".join(conflicts),
            "; ".join(f"{key}={score:g}" for key, score in indicators.items()),
            decision or "Unresolved candidate",
        )


def _money(groups):
    return (
        (
            code,
            summary["invoices"],
            summary["approved_invoices"],
            summary["invoiced"],
            summary["tax"],
            summary["paid"],
            summary["outstanding"],
            _overdue(rows),
            summary["unknown_balances"],
        )
        for code, rows in groups.items()
        if (summary := totals(rows))
    )


def build_report(scope: Scope, *, include_records: bool = True) -> Report:
    """Build report tables using current normalized fields and existing finance services."""
    cfg = scope.config
    private = cfg.include_sensitive
    datasets = {sheet: [] for sheet in c.SHEETS}
    entries = [entry for _, entry in scope.rows]
    groups = dict(
        sorted(by_currency(entries).items(), key=lambda group: group[0] or "")
    )
    directory = defaultdict(list)
    tax_summary = defaultdict(list)
    months = defaultdict(list)
    records = []
    for source, entry in scope.rows:
        inv, statement = entry.invoice, entry.balance
        review, vendor = source.review, entry.entry.vendor
        fields = review.current.fields
        identity = (inv.id, inv.number, vendor)
        if vendor_key := _vendor_key(source):
            directory[vendor_key].append(source)
        month = inv.invoice_date.strftime("%Y-%m") if inv.invoice_date else "Undated"
        months[inv.currency, month].append(entry)
        datasets[c.REGISTER].append(
            (
                inv.id,
                review.id,
                inv.number,
                inv.invoice_date,
                inv.due_date,
                vendor,
                value(fields, "customer_name") if private else None,
                inv.purchase_order if private else None,
                inv.currency,
                inv.subtotal,
                inv.discount,
                inv.shipping,
                inv.additional_charges,
                inv.total_tax,
                inv.grand_total,
                statement.paid,
                statement.outstanding,
                str(statement.status),
                inv.review_status,
                inv.validation_status,
                source.duplicate_status,
                entry.entry.filename if private else None,
                source.method,
            )
        )
        for index, item in enumerate(review.current.items, 1):
            f = item.fields
            datasets[c.LINES].append(
                (
                    *identity,
                    inv.invoice_date,
                    value(f, "currency") or inv.currency,
                    f"{inv.id}:{index}",
                    value(f, "description") if private else None,
                    value(f, "sku") if private else None,
                    decimal_value(value(f, "quantity")),
                    value(f, "unit"),
                    decimal_value(value(f, "unit_price")),
                    decimal_value(value(f, "discount")),
                    percent(decimal_value(value(f, "tax_rate")), Decimal(100)),
                    decimal_value(value(f, "tax_amount")),
                    decimal_value(value(f, "total")),
                    ", ".join(sorted({str(field.status) for field in f.values()})),
                )
            )
        for kind, base, rate, amount in _taxes(fields):
            datasets[c.TAX].append(
                (
                    inv.number,
                    vendor,
                    inv.invoice_date,
                    inv.currency,
                    kind,
                    base,
                    rate,
                    amount,
                )
            )
            tax_summary[inv.currency, month, kind].append(amount)
        ledger = [event for event in entry.entry.payments if event.paid_on <= cfg.as_of]
        reversed_ids = {event.reverses_id for event in ledger if event.reverses_id}
        payment_rows = [
            (
                event.id,
                *identity,
                event.paid_on,
                event.currency,
                event.amount,
                event.method if private else None,
                event.reference if private else None,
                event.notes if private else None,
                "Reversal"
                if event.reverses_id
                else "Reversed"
                if event.id in reversed_ids
                else "Recorded",
                event.reverses_id,
            )
            for event in ledger
        ]
        datasets[c.PAYMENTS].extend(payment_rows)
        if statement.outstanding is None or statement.outstanding > ZERO:
            days = (inv.due_date - cfg.as_of).days if inv.due_date else None
            datasets[c.PAYABLE].append(
                (
                    inv.number,
                    vendor,
                    inv.invoice_date,
                    inv.due_date,
                    inv.currency,
                    inv.grand_total,
                    statement.paid,
                    statement.outstanding,
                    max(days, 0) if days is not None else None,
                    max(-days, 0) if days is not None else None,
                    str(statement.status),
                    inv.review_status,
                )
            )
        validation = list(_validation(review, identity, private))
        duplicates = list(_duplicates(source, scope, inv.number))
        history = list(_history(source, inv.number, private))
        datasets[c.VALIDATION].extend(validation)
        datasets[c.DUPLICATES].extend(duplicates)
        datasets[c.HISTORY].extend(history)
        if include_records:
            records.append(
                {
                    "invoice_id": inv.id,
                    "document_id": review.id,
                    "source": entry.entry.source,
                    "registry_revision": inv.revision,
                    "archived": bool(inv.archived_at),
                    "register": dict(
                        zip(
                            c.COLUMNS[c.REGISTER], datasets[c.REGISTER][-1], strict=True
                        )
                    ),
                    "original_extraction": snapshot(review.original, private),
                    "corrected_invoice": snapshot(review.current, private),
                    "validation": (
                        review.report.model_dump(mode="json") if review.report else None
                    )
                    if private
                    else _objects(c.VALIDATION, validation),
                    "duplicate_relationships": _objects(c.DUPLICATES, duplicates),
                    "review_history": _objects(c.HISTORY, history),
                    "review_evidence": [
                        event.model_dump(mode="json") for event in review.history
                    ]
                    if private
                    else None,
                    "payment_ledger": _objects(c.PAYMENTS, payment_rows),
                }
            )

    for key, rows in sorted(
        directory.items(),
        key=lambda pair: (pair[1][0].entry.vendor.casefold(), pair[0]),
    ):
        first = rows[0]
        fields = first.review.current.fields
        dates = [
            row.entry.invoice.invoice_date
            for row in rows
            if row.entry.invoice.invoice_date
        ]
        contact = tuple(
            (
                getattr(first.profile, attr)
                if first.profile
                else value(fields, f"vendor_{attr}")
            )
            if private
            else None
            for attr in ("tax_id", "address", "email", "phone")
        )
        datasets[c.DIRECTORY].append(
            (
                key,
                first.entry.vendor,
                *contact,
                len(rows),
                min(dates, default=None),
                max(dates, default=None),
            )
        )

    vendor_groups = defaultdict(list)
    for row in entries:
        vendor_groups[
            row.invoice.vendor_id,
            row.entry.vendor or "Unknown vendor",
            row.invoice.currency,
        ].append(row)
    for vendor in vendor_totals(entries):
        key = (vendor["vendor_id"], vendor["vendor"], vendor["currency"])
        datasets[c.VENDORS].append(
            (
                vendor["vendor"],
                vendor["currency"],
                vendor["invoices"],
                vendor["approved_invoices"],
                vendor["invoiced"],
                vendor["average"],
                vendor["tax"],
                vendor["paid"],
                vendor["outstanding"],
                _overdue(vendor_groups[key]),
                percent(vendor["concentration_percent"], Decimal(100)),
            )
        )
    for code, rows in groups.items():
        for period in time_series(rows):
            summary = totals(months[code, period["period"]])
            datasets[c.MONTH].append(
                (
                    period["period"],
                    code,
                    period["invoices"],
                    summary["approved_invoices"],
                    period["invoiced"],
                    summary["tax"],
                    summary["discount"],
                    summary["average"],
                    percent(period["change_percent"], Decimal(100)),
                    period["cumulative"],
                )
            )
    aged = []
    for item in aging(entries, cfg.as_of):
        code = item["currency"]
        datasets[c.AGING].append(
            (
                code,
                item["bucket"],
                item["invoices"],
                item["balance"],
                percent(item["balance"], totals(groups[code])["outstanding"]),
            )
        )
    by_vendor = defaultdict(list)
    for row in entries:
        by_vendor[row.entry.vendor or "Unknown vendor"].append(row)
    for name, rows in sorted(by_vendor.items()):
        denominators = {
            code: totals(values)["outstanding"]
            for code, values in by_currency(rows).items()
        }
        for item in aging(rows, cfg.as_of):
            aged.append(
                (
                    name,
                    item["currency"],
                    item["bucket"],
                    item["invoices"],
                    item["balance"],
                    percent(item["balance"], denominators[item["currency"]]),
                )
            )

    selected = len(entries)
    sources = dict(Counter(row.entry.source for row in entries))
    counts = {
        "Invoices": selected,
        "Approved invoices": sum(
            row.invoice.review_status == ReviewState.APPROVED for row in entries
        ),
        "Invoices requiring review": sum(
            row.invoice.review_status in REVIEW_NEEDED for row in entries
        ),
        "Confirmed duplicates": sum(
            src.duplicate_status == str(ReviewState.DUPLICATE) for src, _ in scope.rows
        ),
        "Invoices with duplicate candidates": sum(
            bool(
                src.duplicate_status
                and src.duplicate_status != str(ReviewState.DUPLICATE)
            )
            for src, _ in scope.rows
        ),
        "Line items": len(datasets[c.LINES]),
        "Vendors": len(directory),
        "Known currencies": sum(code is not None for code in groups),
        "Excluded records": scope.candidates - selected,
        "Overlapping source records": scope.overlaps,
    }
    warnings = []
    if cfg.include_unreviewed or cfg.include_duplicates or cfg.include_archived:
        warnings.append(
            "The selected scope can include unreviewed, duplicate or archived invoice values."
        )
    if any(
        row.invoice.validation_status in {"pending", "blocked", "attention"}
        for row in entries
    ):
        warnings.append(
            "Some selected invoices have unresolved or unevaluated validation results."
        )
    if any(row.balance.outstanding is None for row in entries):
        warnings.append(
            "Unknown balances are blank and are excluded from aging amounts."
        )
    if None in groups:
        warnings.append(
            "Unknown currencies are excluded from monetary aggregates and charts."
        )
    if any(row.invoice.invoice_date is None for row in entries):
        warnings.append("Undated invoices are excluded from monthly expenses.")
    metadata = {
        "title": cfg.title,
        "organization": cfg.organization,
        "as_of": cfg.as_of,
        "period_start": cfg.start,
        "period_end": cfg.end,
        "generated_at_utc": scope.generated_at,
        "source": cfg.source,
        "counts": counts,
        "record_sources": sources,
        "filters": asdict(cfg),
        "warnings": warnings,
        "decimal_encoding": "Exact base-10 JSON strings",
        "synthetic_records": sources.get("synthetic", 0),
    }
    controls = _controls(scope, metadata)
    datasets[c.EXEC] = list(counts.items())
    datasets[c.METHOD] = methodology(scope, metadata)

    sheets = {
        name: (Table(name, c.COLUMNS[name], tuple(datasets[name])),)
        for name in c.SHEETS
    }
    register = sheets[c.REGISTER][0]
    register_indexes = [
        register.columns.index(column) for column in cfg.register_columns
    ]
    sheets[c.REGISTER] = (
        Table(
            c.REGISTER,
            cfg.register_columns,
            tuple(
                tuple(row[index] for index in register_indexes) for row in register.rows
            ),
        ),
    )
    sheets[c.EXEC] += (
        Table(
            "Financial totals by currency",
            (
                "Currency",
                "Invoice count",
                "Approved invoice count",
                "Total invoiced amount",
                "Total tax",
                "Total paid amount",
                "Outstanding balance",
                "Overdue balance",
                "Unknown balance count",
            ),
            tuple(_money(groups)),
        ),
        Table(
            "Top vendors by currency",
            c.COLUMNS[c.VENDORS][:5],
            tuple(
                row[:5]
                for code in groups
                if code
                for row in [item for item in datasets[c.VENDORS] if item[1] == code][:5]
            ),
        ),
        Table(
            "Monthly invoiced expenses", c.COLUMNS[c.MONTH], tuple(datasets[c.MONTH])
        ),
    )
    sheets[c.EXEC] += (
        Table(
            "Reporting scope and filters",
            c.COLUMNS[c.EXEC],
            (*controls, *(("Data note", warning) for warning in warnings)),
        ),
    )
    sheets[c.TAX] += (
        Table(
            "Monthly reported tax by type",
            ("Currency", "Reporting month", "Tax type", "Tax amount"),
            tuple(
                (code, month, kind, observed_sum(values))
                for (code, month, kind), values in sorted(
                    tax_summary.items(),
                    key=lambda item: (item[0][0] or "", *item[0][1:]),
                )
                if code
            ),
        ),
    )
    sheets[c.AGING] += (
        Table("Aging by vendor", ("Vendor", *c.COLUMNS[c.AGING]), tuple(aged)),
    )
    chart_data = _chart_data(datasets, groups, tax_summary)
    return Report(
        scope,
        {name: sheets[name] for name in c.SHEETS if name in cfg.sheets},
        metadata,
        tuple(records) if include_records else None,
        chart_data,
    )


def _controls(scope, metadata):
    cfg = scope.config
    sources = metadata["record_sources"]
    filters = []
    for key in (
        "vendors",
        "currencies",
        "invoice_types",
        "payment_statuses",
        "review_statuses",
        "validation_statuses",
    ):
        filters.append(
            (
                key.replace("_", " ").capitalize(),
                ", ".join(getattr(cfg, key)) or "All within selected scope",
            )
        )
    controls = [
        ("Reporting date", cfg.as_of),
        ("Invoice date from", cfg.start),
        ("Invoice date through", cfg.end),
        ("Generated at (UTC)", scope.generated_at),
        ("Data source", cfg.source),
        (
            "Included origins",
            ", ".join(f"{key}: {value}" for key, value in sources.items()) or "None",
        ),
        ("Include archived", "Yes" if cfg.include_archived else "No"),
        ("Include duplicates", "Yes" if cfg.include_duplicates else "No"),
        ("Include unreviewed", "Yes" if cfg.include_unreviewed else "No"),
        ("Sensitive fields", "Included" if cfg.include_sensitive else "Excluded"),
        *filters,
    ]
    return controls


def methodology(scope, metadata):
    """Describe the same scope and conventions inside and outside Excel."""
    counts, warnings = metadata["counts"], metadata["warnings"]
    controls = _controls(scope, metadata)
    return [
        *controls,
        *counts.items(),
        *(("Data note", warning) for warning in warnings),
        (
            "Source versions",
            "Saved versions override overlapping session IDs/file hashes. The cutoff applies to invoice and payment dates, not to historical review, archive or opening balance reconstructions.",
        ),
        (
            "Currencies",
            "Monetary aggregates use one known invoice currency per group. Unknown amounts stay blank. No exchange-rate conversion.",
        ),
        (
            "Amounts",
            "Invoiced expense uses the grand total. Outstanding aggregates strictly positive known balances. Credits are not netted against payables.",
        ),
        (
            "Cash and payments",
            "Existing dated balance calculation combines verified/stated opening paid and signed ledger entries through the reporting date. The Payment History contains only ledger entries, including reversals.",
        ),
        (
            "Periods",
            "Monthly rows require a known invoice date. Month-over-month change requires a preceding contiguous month with a nonzero amount.",
        ),
        (
            "Aging",
            "Known positive balances by due date: not yet due (including cutoff day), 1–30, 31–60, 61–90, more than 90 days overdue, or unknown due date.",
        ),
        (
            "Tax basis",
            "Use stated components when available. GST is omitted when GST split components are stated; otherwise use aggregate stated tax only as an unsplit fallback. Component coverage may be incomplete. This is not a certified tax return.",
        ),
        (
            "Validation",
            "Critical and error findings can block approval. Warning and unable-to-evaluate outcomes require interpretation; passed and not-applicable are distinct.",
        ),
        (
            "Duplicate evidence",
            "Exact matches use file identity. Strong and possible candidates use business evidence; a confirmed duplicate is a review disposition.",
        ),
        (
            "Review status",
            "Approved means actively signed off. Awaiting, in review, ready, failed, rejected and confirmed duplicate states remain distinct.",
        ),
        (
            "Sensitive data",
            "Default output excludes contact details, tax IDs, customer and PO fields, filenames, line descriptions and SKUs, raw evidence, private review notes and payment references. Business invoice identifiers and vendor names remain.",
        ),
        (
            "Numeric precision",
            "Excel numbers use up to 15 significant digits. Values outside safe precision are exported as exact text where applicable. JSON encodes Decimals as base-10 strings.",
        ),
        (
            "Synthetic disclosure",
            "Records marked synthetic are seeded structured examples. Session extraction means the extraction pipeline ran; it can also be applied to synthetic test files.",
        ),
    ]


def _objects(sheet, rows):
    return [dict(zip(c.COLUMNS[sheet], row, strict=True)) for row in rows]


def _chart_data(datasets, groups, tax_summary):
    data = {}
    for code, rows in groups.items():
        if not code:
            continue
        monthly = [row for row in datasets[c.MONTH] if row[1] == code]
        vendors = [row for row in datasets[c.VENDORS] if row[1] == code][:10]
        tax_kind = defaultdict(list)
        for (currency, _, kind), values in tax_summary.items():
            if currency == code:
                tax_kind[kind].extend(values)
        data[code] = {
            "Monthly spending": [(row[0], row[4]) for row in monthly],
            "Monthly invoice volume": [(row[0], row[2]) for row in monthly],
            "Vendor spending": [(row[0], row[4]) for row in vendors],
            "Vendor concentration": [(row[0], row[10]) for row in vendors],
            "Tax breakdown": [
                (kind, observed_sum(values))
                for kind, values in sorted(tax_kind.items())
            ],
            "Payment status": [
                (status.replace("_", " ").title(), count)
                for status, count in status_counts(rows).items()
            ],
            "Accounts payable aging": [
                (row[1], row[3]) for row in datasets[c.AGING] if row[0] == code
            ],
        }
    return data
