"""Light invoice registry, vendor profiles, manual ledger and export tools."""

import json
from datetime import date
from decimal import Decimal, InvalidOperation
from uuid import uuid4

import streamlit as st

from invoiceiq.ingestion.documents import inspect_document
from invoiceiq.registry.analytics import as_of_entries, vendor_candidates, vendor_totals
from invoiceiq.registry.db import RegistryError
from invoiceiq.registry.exports import (
    audit_rows,
    export_csv,
    invoice_json,
    payment_rows,
    registry_row,
)
from invoiceiq.registry.payments import (
    PaymentStatus,
    balance,
    correct_payment,
    record_payment,
    reverse_payment,
    set_opening_balance,
)
from invoiceiq.registry.repository import Details, Filters, Intake, Registry
from invoiceiq.registry.seed import seed_demo
from invoiceiq.ui.design import (
    format_amount,
    format_date,
    metrics,
    page_header,
    remember,
    status_label,
)
from invoiceiq.ui.preview import session_preview
from invoiceiq.ui.registry_session import (
    navigate,
    registry,
    storage_mode,
    storage_notice,
)
from invoiceiq.validation.review import ReviewState

_REVIEW = [state.value for state in ReviewState]


def _decimal(raw: str) -> Decimal:
    try:
        value = Decimal(raw.strip())
    except InvalidOperation as exc:
        raise RegistryError("Enter a valid decimal amount.") from exc
    if not value.is_finite():
        raise RegistryError("Enter a finite decimal amount.")
    return value


def _display(rows: list[dict]) -> None:
    def format_value(key, value, row):
        if isinstance(value, date):
            return format_date(value)
        if isinstance(value, Decimal):
            if key.endswith("_percent"):
                return f"{value:,.2f}%"
            currency = row.get("currency", row.get("Currency"))
            return format_amount(value, currency).removesuffix(f" {currency}")
        if isinstance(value, str) and (
            key.lower().replace(" ", "_").endswith("_status")
            or key in {"Status", "Review", "Validation", "Payment"}
        ):
            return status_label(value)
        return value

    if rows:
        st.dataframe(
            [
                {
                    key.replace("_", " ").capitalize()
                    if "_" in key
                    else key.capitalize()
                    if key.islower()
                    else key: format_value(key, value, row)
                    for key, value in row.items()
                }
                for row in rows
            ],
            hide_index=True,
            width="stretch",
        )
    else:
        st.caption("No records match this view.")


def _mutate(action, *args, **kwargs) -> None:
    try:
        result = action(*args, **kwargs)
    except (RegistryError, OSError) as exc:
        st.error(str(exc))
    else:
        st.session_state.registry_feedback = (
            f"Added {result} synthetic records."
            if action is seed_demo
            else "Registry updated."
        )
        st.rerun()


def save_review(record) -> None:
    """Offer explicit storage of the current review, separately from document retention."""
    with st.expander("Save to Invoice Registry"):
        storage_notice()
        if storage_mode() == "local" and record.id in st.session_state.documents:
            st.checkbox(
                "Retain the original file in the local database",
                key=f"retain_{record.id}",
                help="Optional. Backups will include retained documents.",
            )
        if st.button("Save invoice to registry", key=f"registry_save_{record.id}"):
            _save_review_action(record)


def _save_review_action(record) -> None:
    try:
        current = registry()
        revisions = st.session_state.setdefault("registry_revisions", {})
        entry = st.session_state.documents.get(record.id)
        extraction = st.session_state.get("extraction_results", {}).get(record.id)
        original = st.session_state.get("intake_originals", {}).get(record.id)
        saved = current.save(
            record,
            Intake(
                metadata=entry[0] if entry else None,
                original_name=original[0] if original else None,
                uploaded_at=original[1] if original else None,
                method=extraction.classification.type.value if extraction else None,
                duration=extraction.statistics.duration_seconds if extraction else None,
                content=entry[1]
                if entry
                and storage_mode() == "local"
                and st.session_state.get(f"retain_{record.id}")
                else None,
            ),
            expected_revision=revisions.get(record.id),
        )
        revisions[record.id] = saved
        st.success(f"Saved registry revision {saved}.")
    except (RegistryError, OSError) as exc:
        st.error(str(exc))


def _select_filters(current: Registry) -> tuple[Filters, str, date]:
    vendors = {item.id: item.name for item in current.vendors()}
    currencies, types = current.options()
    a, b, c = st.columns([2, 1, 1])
    search = a.text_input(
        "Search saved invoices",
        placeholder="Number, vendor or filename",
        **remember("registry_search"),
    )
    vendor = b.selectbox(
        "Registry vendor",
        [None, *vendors],
        format_func=lambda key: vendors.get(key, "All vendors"),
        **remember("registry_vendor", [None, *vendors]),
    )
    code = c.selectbox(
        "Registry currency",
        [None, *currencies],
        format_func=lambda key: key or "All currencies",
        **remember("registry_currency", [None, *currencies]),
    )
    a, b, c = st.columns(3)
    payment_options = ["all", *(item.value for item in PaymentStatus)]
    payment = a.selectbox(
        "Payment status",
        payment_options,
        format_func=status_label,
        **remember("registry_payment", payment_options),
    )
    archive = b.selectbox(
        "Archive visibility",
        ["active", "archived", "all"],
        format_func=status_label,
        **remember("registry_archive"),
    )
    as_of = c.date_input(
        "Balance reporting date",
        value=date.today(),
        format="DD/MM/YYYY",
        **remember("registry_asof"),
    )
    with st.expander("More registry filters"):
        a, b, c, d = st.columns(4)
        review = a.selectbox(
            "Review status",
            ["all", *_REVIEW],
            format_func=status_label,
            **remember("registry_review"),
        )
        validation = b.selectbox(
            "Validation status",
            ["all", "pending", "blocked", "attention", "passed"],
            format_func=status_label,
            **remember("registry_validation"),
        )
        order = c.selectbox(
            "Sort invoices",
            ["recent", "invoice_date", "due_date", "amount", "vendor"],
            format_func=status_label,
            **remember("registry_sort"),
        )
        kind = d.selectbox(
            "Invoice type",
            ["all", *types],
            **remember("registry_kind", ["all", *types]),
        )
        a, b, c, d = st.columns(4)
        start = a.date_input(
            "From invoice date",
            value=None,
            format="DD/MM/YYYY",
            **remember("registry_start"),
        )
        end = b.date_input(
            "Through invoice date",
            value=None,
            format="DD/MM/YYYY",
            **remember("registry_end"),
        )
        minimum = c.text_input("Minimum amount", **remember("registry_min"))
        maximum = d.text_input("Maximum amount", **remember("registry_max"))
    return (
        Filters(
            query=search,
            vendor_id=vendor,
            start=start,
            end=end,
            currency=code,
            review=None if review == "all" else review,
            validation=None if validation == "all" else validation,
            invoice_type=None if kind == "all" else kind,
            minimum=_decimal(minimum) if minimum else None,
            maximum=_decimal(maximum) if maximum else None,
            archived=archive,
            sort=order,
        ),
        payment,
        as_of,
    )


def _preview(view: Details) -> None:
    metadata_content = st.session_state.documents.get(view.entry.invoice.id)
    if metadata_content is None and view.document.original_bytes is not None:
        content = view.document.original_bytes
        metadata_content = (inspect_document(view.document.filename, content), content)
    if metadata_content is None:
        st.info(
            "The original document is unavailable. Its extracted values and provenance are saved."
        )
    else:
        metadata, content = metadata_content
        page = st.number_input(
            "Saved source page",
            min_value=1,
            max_value=metadata.page_count or 1,
            key=f"saved_page_{view.entry.invoice.id}",
        )
        st.image(session_preview(metadata, content, page), width="stretch")


def _open_review(view: Details, *, reload: bool = False) -> None:
    key = view.entry.invoice.id
    reviews = st.session_state.setdefault("reviews", {})
    revisions = st.session_state.setdefault("registry_revisions", {})
    if key not in reviews or reload:
        reviews[key] = view.review
        revisions[key] = view.entry.invoice.revision
        st.session_state.get("review_drafts", {}).pop(key, None)
    st.session_state.registry_review_selection = key
    navigate("Review and Correction")


def _payments(current: Registry, view: Details, as_of: date) -> None:
    invoice = view.entry.invoice
    statement = balance(invoice, view.entry.payments, as_of)
    st.caption(
        f"Currency {invoice.currency or 'Unknown'} · Reporting date {as_of.isoformat()}"
    )
    _display(
        [
            {
                "Extracted paid": invoice.extracted_paid,
                "Opening paid used": statement.opening_paid,
                "Manual net payments": statement.manual_paid,
                "Total paid": statement.paid,
                "Outstanding": statement.outstanding,
                "Status": statement.status.value,
            }
        ]
    )
    rows = payment_rows(view)
    _display(rows)
    if rows:
        st.download_button(
            "Payment history CSV", export_csv(rows), "payments.csv", "text/csv"
        )
    if invoice.archived_at or invoice.review_status in {
        ReviewState.DUPLICATE,
        ReviewState.REJECTED,
    }:
        st.info("Restore or reopen this invoice to record payment activity.")
        return
    key = invoice.id
    with st.form(f"payment_{key}"):
        a, b = st.columns(2)
        amount = a.text_input("Payment amount")
        day = b.date_input("Payment date", value=date.today())
        a, b = st.columns(2)
        method = a.text_input("Method", max_chars=120)
        reference = b.text_input("Reference", max_chars=240)
        notes = st.text_area("Payment notes", max_chars=1500)
        confirmed = st.checkbox(
            "This payment occurred after the invoice’s printed paid amount and is new to the ledger"
        )
        if st.form_submit_button("Record payment"):
            if not confirmed:
                st.error("Confirm that the payment is new to the ledger.")
            else:
                try:
                    parsed = _decimal(amount)
                except RegistryError as exc:
                    st.error(str(exc))
                else:
                    token = st.session_state.setdefault(f"pay_token_{key}", uuid4().hex)
                    try:
                        record_payment(
                            current,
                            key,
                            parsed,
                            day,
                            method=method,
                            reference=reference,
                            notes=notes,
                            entry_id=token,
                        )
                    except RegistryError as exc:
                        st.error(str(exc))
                    else:
                        del st.session_state[f"pay_token_{key}"]
                        st.session_state.registry_feedback = "Payment recorded."
                        st.rerun()
    with st.expander("Set verified opening paid amount"), st.form(f"opening_{key}"):
        value = st.text_input(
            "Opening paid amount",
            help="Enter 0 only when no payment was represented at issue.",
        )
        reason = st.text_input("Opening amount reason", max_chars=1500)
        if st.form_submit_button("Confirm opening paid"):
            try:
                _mutate(set_opening_balance, current, key, _decimal(value), reason)
            except RegistryError as exc:
                st.error(str(exc))
    reversed_ids = {p.reverses_id for p in view.entry.payments if p.reverses_id}
    editable = {
        p.id: p
        for p in view.entry.payments
        if not p.reverses_id and p.id not in reversed_ids
    }
    if editable:
        with st.expander("Reverse or correct a payment"), st.form(f"reverse_{key}"):
            target = st.selectbox(
                "Payment to change",
                list(editable),
                format_func=lambda ident: (
                    f"{editable[ident].paid_on} · {editable[ident].amount}"
                ),
            )
            day = st.date_input("Effective reversal date")
            reason = st.text_input("Correction or reversal reason", max_chars=1500)
            replacement = st.text_input("Replacement amount for a correction")
            confirmed = st.checkbox("Confirm the ledger change")
            reverse, correct = st.columns(2)
            undo = reverse.form_submit_button("Reverse payment")
            replace = correct.form_submit_button("Correct payment")
            if undo or replace:
                if not confirmed:
                    st.error("Confirm the ledger change.")
                else:
                    try:
                        if undo:
                            _mutate(reverse_payment, current, key, target, day, reason)
                        else:
                            _mutate(
                                correct_payment,
                                current,
                                key,
                                target,
                                day,
                                _decimal(replacement),
                                reason,
                            )
                    except RegistryError as exc:
                        st.error(str(exc))


def _details(current: Registry, key: str, as_of: date) -> None:
    view = current.details(key)
    st.subheader(view.entry.invoice.number or view.document.filename)
    st.caption(
        f"{view.document.source.title()} · Revision {view.entry.invoice.revision} · {view.entry.invoice.review_status.replace('_', ' ').title()}"
    )
    first, second, third, fourth = st.tabs(
        [
            "Invoice and source",
            "Validation and versions",
            "Payments",
            "Actions and exports",
        ]
    )
    with first:
        a, b = st.columns(2)
        with a:
            _display([registry_row(view.entry, as_of)])
            st.markdown("**Vendor and customer**")
            for party in (view.vendor, view.customer):
                if party:
                    _display(
                        [
                            {
                                name: getattr(party, name, None)
                                for name in (
                                    "name",
                                    "tax_id",
                                    "address",
                                    "billing_address",
                                    "shipping_address",
                                    "email",
                                    "phone",
                                )
                            }
                        ]
                    )
            _display(
                [
                    {
                        "Description": row.description,
                        "SKU": row.sku,
                        "Quantity": row.quantity,
                        "Unit": row.unit,
                        "Unit price": row.unit_price,
                        "Discount": row.discount,
                        "Tax": row.tax_amount,
                        "Total": row.total,
                    }
                    for row in view.lines
                ]
            )
            _display(
                [
                    {
                        "Tax": row.kind,
                        "Rate": row.rate,
                        "Base": row.base,
                        "Amount": row.amount,
                    }
                    for row in view.taxes
                ]
            )
        with b:
            _preview(view)
    with second:
        _display(
            [
                {
                    "Rule": row.rule_id,
                    "Status": row.status,
                    "Severity": row.severity,
                    "Field": row.field,
                    "Observed": row.observed,
                    "Expected": row.expected,
                    "Explanation": row.explanation,
                }
                for row in view.review.report.findings
            ]
            if view.review.report
            else []
        )
        _display(
            [
                {
                    "Candidate": row.candidate_id,
                    "Classification": row.classification,
                    "Decision": row.decision,
                    "Evidence": ", ".join(row.evidence.get("criteria", [])),
                }
                for row in view.duplicates
            ]
        )
        selected = st.selectbox(
            "Stored invoice version",
            [item.revision for item in view.versions],
            index=len(view.versions) - 1,
        )
        snapshot = next(
            item.snapshot for item in view.versions if item.revision == selected
        )
        if selected == 0:
            st.caption(
                "Original extracted snapshot"
                if view.document.source == "extracted"
                else "Original synthetic input"
            )
        st.json(snapshot.get("current", snapshot), expanded=False)
        _display(
            [
                {
                    "Event": row.action,
                    "Reviewer": row.reviewer,
                    "UTC time": row.created_at,
                }
                for row in view.events
            ]
        )
    with third:
        _payments(current, view, as_of)
    with fourth:
        archived = bool(view.entry.invoice.archived_at)
        if not archived and st.button("Open saved invoice for review"):
            _open_review(view)
        stale = view.entry.invoice.id in st.session_state.get("reviews", {}) and (
            st.session_state.get("registry_revisions", {}).get(key)
            != view.entry.invoice.revision
        )
        if stale:
            confirm_reload = st.checkbox(
                "Replace unsaved session edits with the stored version",
                key=f"reload_confirm_{key}",
            )
            if st.button(
                "Reload stored review", disabled=not confirm_reload, key=f"reload_{key}"
            ):
                _open_review(view, reload=True)
        confirmation = st.checkbox(
            "Confirm archive status change", key=f"archive_confirm_{key}_{archived}"
        )
        label = "Restore archived invoice" if archived else "Archive invoice"
        if st.button(label, disabled=not confirmation, key=f"archive_{key}"):
            _mutate(current.archive, key, archived=not archived)
        st.download_button(
            "Invoice JSON", invoice_json([view]), "invoice.json", "application/json"
        )
        st.download_button(
            "Audit history JSON",
            json.dumps(audit_rows(view), default=str, indent=2),
            "audit.json",
            "application/json",
        )


def _vendor_tab(current: Registry) -> None:
    search = st.text_input("Search vendor profiles")
    matches = {vendor.id: vendor for vendor in current.vendors(search)}
    if not matches:
        st.info("Vendor profiles appear once invoices with vendor details are saved.")
        return
    key = st.selectbox(
        "Vendor profile", list(matches), format_func=lambda key: matches[key].name
    )
    vendor = matches[key]
    _display(
        [
            {
                "Vendor": vendor.name,
                "Tax identifier": vendor.tax_id,
                "Address": vendor.address,
                "Email": vendor.email,
                "Phone": vendor.phone,
            }
        ]
    )
    as_of = st.date_input("Vendor reporting date", value=date.today())
    entries = current.entries(Filters(vendor_id=key))
    _display(vendor_totals(as_of_entries(entries, as_of)))
    _display([registry_row(row, as_of) for row in entries])
    st.markdown("**Possible matching vendors**")
    _display(vendor_candidates(vendor, current.vendors()))
    st.download_button(
        "Vendor profiles CSV",
        export_csv(
            [
                {
                    "name": item.name,
                    "tax_id": item.tax_id,
                    "email": item.email,
                    "phone": item.phone,
                    "address": item.address,
                }
                for item in matches.values()
            ]
        ),
        "vendors.csv",
        "text/csv",
    )


def registry_page() -> None:
    """Render saved invoice management for the active storage scope."""
    page_header(
        "Invoice Registry",
        "Saved invoices",
        "Find saved versions, manage payment records and inspect vendor histories.",
    )
    storage_notice()
    try:
        current = registry()
        if message := st.session_state.pop("registry_feedback", None):
            st.success(message)
        with st.expander("Workspace setup and backups"):
            if st.button("Initialize synthetic demo records"):
                _mutate(seed_demo, current)
            if storage_mode() == "local":
                st.caption(
                    "Backups may contain sensitive invoice data and explicitly retained originals."
                )
                if st.button("Prepare SQLite backup"):
                    st.download_button(
                        "Download database backup",
                        current.database.backup(),
                        "invoiceiq-backup.sqlite3",
                        "application/vnd.sqlite3",
                        on_click="ignore",
                    )
        invoices, vendors = st.tabs(
            ["Saved invoices", "Vendor intelligence"],
            key="registry_sections",
            on_change="rerun",
        )
        if vendors.open:
            with vendors:
                _vendor_tab(current)
        if not invoices.open:
            return
        with invoices:
            summary = st.container()
            filters, payments, as_of = _select_filters(current)
            all_rows = current.entries(Filters(archived="all"))
            active = as_of_entries(all_rows, as_of)
            with summary:
                metrics(
                    {
                        "Saved": len(all_rows),
                        "Approved": sum(
                            row.invoice.review_status == ReviewState.APPROVED
                            and not row.invoice.archived_at
                            for row in all_rows
                        ),
                        "Awaiting review": sum(
                            row.invoice.review_status
                            not in {
                                ReviewState.APPROVED,
                                ReviewState.REJECTED,
                                ReviewState.DUPLICATE,
                            }
                            and not row.invoice.archived_at
                            for row in all_rows
                        ),
                        "Outstanding": sum(
                            row.balance.outstanding is not None
                            and row.balance.outstanding > 0
                            for row in active
                        ),
                        "Overdue": sum(row.balance.overdue for row in active),
                        "Archived": sum(
                            row.invoice.archived_at is not None for row in all_rows
                        ),
                    }
                )
            page_size = 25
            if payments == "all":
                _, count = current.page(filters, limit=1)
                filtered = None
            else:
                filtered = [
                    row
                    for row in current.entries(filters)
                    if balance(row.invoice, row.payments, as_of).status == payments
                ]
                count = len(filtered)
            if not count:
                st.info(
                    "No saved invoices match these filters. Save a review or initialize synthetic examples."
                )
            else:
                max_page = (count - 1) // page_size + 1
                page = 1
                if max_page > 1:
                    page = st.number_input("Registry page", 1, max_page, 1)
                start = (page - 1) * page_size
                rows = (
                    current.page(filters, offset=start, limit=page_size)[0]
                    if filtered is None
                    else filtered[start : start + page_size]
                )
                st.caption(f"{count} matching invoices")
                visible_columns = (
                    "Invoice",
                    "Vendor",
                    "Invoice date",
                    "Due date",
                    "Currency",
                    "Grand total",
                    "Paid",
                    "Balance",
                    "Payment status",
                    "Review",
                    "Validation",
                )
                summaries = [registry_row(row, as_of) for row in rows]
                _display(
                    [
                        {column: row[column] for column in visible_columns}
                        for row in summaries
                    ]
                )
                keys = {
                    row.invoice.id: f"{row.invoice.number or row.filename} · {row.vendor or 'Unknown vendor'}"
                    for row in rows
                }
                with st.expander("Export saved invoices"):
                    chosen = st.multiselect(
                        "Select invoices to export", list(keys), format_func=keys.get
                    )
                    if st.button("Prepare selected exports", disabled=not chosen):
                        st.download_button(
                            "Selected invoice JSON",
                            invoice_json([current.details(key) for key in chosen]),
                            "selected-invoices.json",
                            "application/json",
                            on_click="ignore",
                        )
                    if st.button("Prepare registry CSV"):
                        export = (
                            current.entries(filters) if filtered is None else filtered
                        )
                        st.download_button(
                            "Download registry CSV",
                            export_csv([registry_row(row, as_of) for row in export]),
                            "registry.csv",
                            "text/csv",
                            on_click="ignore",
                        )
                key = st.selectbox(
                    "Saved invoice to inspect",
                    list(keys),
                    format_func=keys.get,
                    **remember("registry_selected", list(keys)),
                )
                _details(current, key, as_of)
    except (RegistryError, OSError, ValueError) as exc:
        st.error(str(exc))
