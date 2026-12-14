"""Currency-specific financial reporting for the saved registry."""

from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal

import streamlit as st

from invoiceiq.registry.analytics import (
    aging,
    as_of_entries,
    by_currency,
    obligations,
    product_totals,
    status_counts,
    tax_totals,
    time_series,
    totals,
    vendor_totals,
)
from invoiceiq.registry.db import RegistryError
from invoiceiq.registry.payments import PaymentStatus
from invoiceiq.registry.repository import Filters
from invoiceiq.ui.charts import report_chart
from invoiceiq.ui.design import metrics, page_header, remember, status_label
from invoiceiq.ui.registry import _display
from invoiceiq.ui.registry_session import registry, storage_notice
from invoiceiq.validation.finance import MINOR_UNITS
from invoiceiq.validation.review import ReviewState


def _stat(value, code: str) -> str:
    places = MINOR_UNITS.get(code, 2)
    return f"{value:,.{places}f} {code}" if value is not None else "—"


def _search(rows: list[dict], query: str) -> list[dict]:
    if not query:
        return rows
    return [
        row
        for row in rows
        if any(query in str(value).casefold() for value in row.values())
    ]


def analytics_page() -> None:
    """Render approved invoice spending, vendors, products, taxes and aging."""
    page_header(
        "Expense Analytics",
        "Financial intelligence",
        "Analyze saved invoices, cash entries, and aging by currency.",
    )
    storage_notice()
    try:
        current = registry()
        currencies, types = current.options()
        vendors = {vendor.id: vendor.name for vendor in current.vendors()}
        a, b, c, d = st.columns(4)
        cutoff = a.date_input(
            "Report as of",
            value=date.today(),
            format="DD/MM/YYYY",
            **remember("analytics_cutoff"),
        )
        code = b.selectbox(
            "Reporting currency",
            [None, *currencies],
            format_func=lambda key: key or "All currencies, separately",
            **remember("analytics_currency", [None, *currencies]),
        )
        vendor = c.selectbox(
            "Analytics vendor",
            [None, *vendors],
            format_func=lambda key: vendors.get(key, "All vendors"),
            **remember("analytics_vendor", [None, *vendors]),
        )
        invoice_type = d.selectbox(
            "Analytics invoice type",
            [None, *types],
            format_func=lambda key: key or "All invoice types",
        )
        with st.expander("Date range and reporting scope"):
            a, b, c, d = st.columns(4)
            start = a.date_input("Invoice dates from", value=None, format="DD/MM/YYYY")
            end = b.date_input("Invoice dates through", value=None, format="DD/MM/YYYY")
            payment = c.selectbox(
                "Analytics payment status",
                ["all", *(state.value for state in PaymentStatus)],
                format_func=status_label,
            )
            expanded = st.checkbox("Include drafts and other unreviewed records")
            status = d.selectbox(
                "Analytics review status",
                [None, *(state.value for state in ReviewState)],
                format_func=lambda key: (
                    key or ("All selected statuses" if expanded else "Approved only")
                ),
                disabled=not expanded,
            )
        if expanded:
            st.warning(
                "This view includes values from invoices that may still require review."
            )
        filters = Filters(
            vendor_id=vendor,
            currency=code,
            invoice_type=invoice_type,
            review=status if expanded else None,
            start=start,
            end=end,
            approved_only=not expanded,
        )
        entries = as_of_entries(
            current.entries(filters), cutoff, approved_only=not expanded
        )
        if payment != "all":
            entries = [row for row in entries if row.balance.status == payment]
        groups = by_currency(entries)
        if not groups:
            st.info("No saved invoices match these reporting filters.")
            return
        if None in groups:
            st.caption(
                f"{len(groups[None])} invoices with unknown currency are excluded from monetary charts."
            )
        codes = sorted(key for key in groups if key)
        if not codes:
            st.info("A known currency is needed for monetary analytics.")
            return
        query = (
            st.text_input(
                "Search supporting analytics tables", **remember("analytics_search")
            )
            .strip()
            .casefold()
        )
        overview, vendor_tab, products, tax, payment_tab = st.tabs(
            [
                "Spending Overview",
                "Vendor Intelligence",
                "Product and Service Analysis",
                "Tax Analysis",
                "Payment and Aging Analysis",
            ],
            key="expense_sections",
            on_change="rerun",
        )
        if overview.open:
            with overview:
                a, b = st.columns(2)
                periods = ["month", "quarter", "year"]
                period = a.selectbox(
                    "Spending periods",
                    periods,
                    format_func=status_label,
                    **remember("analytics_period", periods),
                )
                focus = b.selectbox(
                    "Chart currency",
                    codes,
                    **remember("spending_chart_currency", codes),
                )
                stats = totals(groups[focus])
                metrics(
                    {
                        "Approved invoice value": _stat(stats["approved_value"], focus),
                        "Invoiced average": _stat(stats["average"], focus),
                        "Outstanding": _stat(stats["outstanding"], focus),
                    }
                )
                series = time_series(groups[focus], period)
                a, b = st.columns(2)
                with a:
                    report_chart(
                        series,
                        "period",
                        "invoiced",
                        f"Invoiced spending · {focus}",
                        kind="line",
                        currency=focus,
                    )
                with b:
                    report_chart(series, "period", "invoices", "Invoice volume")
                with st.expander("Spending breakdown and period data"):
                    _display(
                        [
                            {"Currency": currency, **totals(groups[currency])}
                            for currency in codes
                        ]
                    )
                    _display(_search(series, query))
        if vendor_tab.open:
            with vendor_tab:
                rows = vendor_totals(entries)
                _display(_search(rows, query))
                focus = st.selectbox(
                    "Vendor chart currency",
                    codes,
                    **remember("vendor_chart_currency", codes),
                )
                top = [row for row in rows if row["currency"] == focus][:10]
                a, b = st.columns(2)
                with a:
                    report_chart(
                        top,
                        "vendor",
                        "invoiced",
                        f"Top vendors · {focus}",
                        horizontal=True,
                    )
                with b:
                    report_chart(
                        top,
                        "vendor",
                        "concentration_percent",
                        "Share of invoiced value (%)",
                        horizontal=True,
                    )
                vendor_choices = {
                    row["vendor_id"]: row["vendor"]
                    for row in top
                    if row["vendor_id"] is not None
                }
                if vendor_choices:
                    selected = st.selectbox(
                        "Vendor spending trend",
                        list(vendor_choices),
                        format_func=vendor_choices.get,
                    )
                    report_chart(
                        time_series(
                            [
                                row
                                for row in groups[focus]
                                if row.invoice.vendor_id == selected
                            ]
                        ),
                        "period",
                        "invoiced",
                        f"Monthly vendor spending · {focus}",
                        kind="line",
                        currency=focus,
                    )
        if products.open:
            with products:
                rows = product_totals(current, entries)
                _display(_search(rows, query))
                focus = st.selectbox(
                    "Product chart currency",
                    codes,
                    **remember("product_chart_currency", codes),
                )
                spending = defaultdict(Decimal)
                for row in rows:
                    if row["currency"] == focus and row["spend"] is not None:
                        spending[row["description"]] += row["spend"]
                top = sorted(spending.items(), key=lambda item: -item[1])[:10]
                report_chart(
                    [{"Description": key, "Spend": value} for key, value in top],
                    "Description",
                    "Spend",
                    f"Stated line spending · {focus}",
                    horizontal=True,
                )
        if tax.open:
            with tax:
                rows = tax_totals(current, entries)
                _display(_search(rows, query))
                summary = []
                for currency in codes:
                    observations = Counter(
                        "Declared tax exempt"
                        if "tax exempt"
                        in (row.invoice.invoice_type or "").lower().replace("-", " ")
                        else "Tax unavailable"
                        if row.invoice.total_tax is None
                        else "Stated zero tax"
                        if row.invoice.total_tax == 0
                        else "Stated nonzero tax"
                        for row in groups[currency]
                    )
                    summary.extend(
                        {"Currency": currency, "Tax evidence": label, "Invoices": count}
                        for label, count in observations.items()
                    )
                _display(summary)
                focus = st.selectbox(
                    "Tax chart currency", codes, **remember("tax_chart_currency", codes)
                )
                components = defaultdict(Decimal)
                for row in rows:
                    if row["currency"] == focus and row["amount"] is not None:
                        components[row["tax"]] += row["amount"]
                report_chart(
                    [
                        {"Tax type": key, "Amount": value}
                        for key, value in components.items()
                    ],
                    "Tax type",
                    "Amount",
                    f"Stated tax components · {focus}",
                )
        if payment_tab.open:
            with payment_tab:
                st.caption(
                    "Recorded cash shows manual payments and reversals. Opening paid and invoice values are reported separately."
                )
                _display(
                    [
                        {
                            "Currency": currency,
                            **{
                                key: value
                                for key, value in totals(groups[currency]).items()
                                if key
                                in {
                                    "paid",
                                    "recorded_cash",
                                    "outstanding",
                                    "credits",
                                    "unknown_balances",
                                    "overdue",
                                }
                            },
                        }
                        for currency in codes
                    ]
                )
                buckets = aging(entries, cutoff)
                _display(_search(buckets, query))
                focus = st.selectbox(
                    "Aging chart currency",
                    codes,
                    **remember("aging_chart_currency", codes),
                )
                a, b = st.columns(2)
                with a:
                    report_chart(
                        [row for row in buckets if row["currency"] == focus],
                        "bucket",
                        "balance",
                        f"Accounts payable aging · {focus}",
                        horizontal=True,
                    )
                with b:
                    report_chart(
                        [
                            {"Status": key, "Invoices": value}
                            for key, value in status_counts(groups[focus]).items()
                        ],
                        "Status",
                        "Invoices",
                        "Payment status",
                    )
                st.markdown("**Upcoming obligations · next 30 days**")
                _display(_search(obligations(entries, cutoff), query))
                st.markdown("**Overdue invoices**")
                _display(
                    _search(
                        [
                            {
                                "Invoice": row.invoice.number,
                                "Vendor": row.entry.vendor,
                                "Currency": row.invoice.currency,
                                "Due date": row.invoice.due_date,
                                "Balance": row.balance.outstanding,
                            }
                            for row in entries
                            if row.balance.overdue
                        ],
                        query,
                    )
                )
    except (RegistryError, OSError) as exc:
        st.error(str(exc))
