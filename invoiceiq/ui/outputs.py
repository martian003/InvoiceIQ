"""An export workspace backed by the existing Phase 2–5 serializers."""

import json
from datetime import date
from functools import partial

import streamlit as st

from invoiceiq.extraction.exports import export_stem, extraction_zip
from invoiceiq.registry.db import RegistryError
from invoiceiq.registry.exports import (
    audit_rows,
    export_csv,
    invoice_json,
    payment_rows,
    registry_row,
)
from invoiceiq.registry.repository import Filters
from invoiceiq.semantic.exports import items_csv, summary_csv
from invoiceiq.semantic.models import InvoiceResult
from invoiceiq.ui.design import (
    empty_state,
    page_header,
    prepared_download,
    remember,
    section_header,
    surface,
)
from invoiceiq.ui.registry_session import registry, storage_notice
from invoiceiq.ui.report_builder import report_builder
from invoiceiq.validation.exports import (
    audit_json,
    corrected_items,
    corrected_json,
    duplicate_json,
    review_zip,
    reviewed_summary,
    validation_csv,
    validation_json,
)

SESSION_EXTRACT = "Extracted invoice data"
SESSION_REVIEW = "Reviewed invoice data"
REGISTRY = "Invoice registry"
VALIDATION = "Validation reports"
DUPLICATES = "Duplicate reports"
PAYMENTS = "Payment history"
AUDIT = "Audit history"
BATCH = "Batch document extraction"

_CATEGORIES = (
    SESSION_EXTRACT,
    SESSION_REVIEW,
    REGISTRY,
    VALIDATION,
    DUPLICATES,
    PAYMENTS,
    AUDIT,
    BATCH,
)
_FORMATS = {
    SESSION_EXTRACT: "TXT, JSON, CSV",
    SESSION_REVIEW: "JSON, CSV, ZIP",
    REGISTRY: "JSON, CSV",
    VALIDATION: "JSON, CSV",
    DUPLICATES: "JSON",
    PAYMENTS: "CSV",
    AUDIT: "JSON",
    BATCH: "ZIP",
}
_JSON = "application/json"
_CSV = "text/csv"


def _batch_extract() -> None:
    state = st.session_state
    results = state.get("extraction_results", {})
    if not results:
        empty_state(
            "No extracted documents",
            "Run extraction in Processing Center to create a batch download.",
        )
        return
    choices = st.multiselect(
        "Documents for batch",
        list(results),
        default=list(results),
        format_func=lambda key: (
            results[key].metadata.filename if results[key].metadata else key
        ),
    )
    if st.button("Prepare batch document ZIP", type="primary", disabled=not choices):
        try:
            archive = extraction_zip(
                [
                    (
                        results[key].metadata.filename
                        if results[key].metadata
                        else key,
                        results[key],
                    )
                    for key in choices
                ]
            )
        except ValueError as exc:
            st.error(str(exc))
        else:
            prepared_download(
                "Download document ZIP",
                archive,
                "invoiceiq-extraction.zip",
                "application/zip",
            )


def _session_extract() -> None:
    results = st.session_state.get("extraction_results", {})
    semantic = st.session_state.get("semantic_results", {})
    if not results:
        empty_state(
            "No extracted documents", "Add a document and run it in Processing Center."
        )
        return
    key = st.selectbox(
        "Extracted document",
        list(results),
        format_func=lambda key: (
            results[key].metadata.filename if results[key].metadata else key
        ),
    )
    document = results[key]
    stem = export_stem(document.metadata.filename if document.metadata else key)
    prepared_download(
        "Download extracted text", document.raw_text, f"{stem}.txt", "text/plain"
    )
    prepared_download(
        "Download extraction evidence",
        partial(document.model_dump_json, indent=2),
        f"{stem}-extraction.json",
        _JSON,
    )
    if key in semantic:
        invoice = InvoiceResult.model_validate(
            {"document": document.model_dump(), "invoice": semantic[key].model_dump()}
        )
        prepared_download(
            "Download extracted invoice",
            partial(invoice.invoice.model_dump_json, indent=2),
            f"{stem}-invoice.json",
            _JSON,
        )
        prepared_download(
            "Download extracted summary",
            partial(summary_csv, invoice),
            f"{stem}-summary.csv",
            _CSV,
        )
        if invoice.invoice.items:
            prepared_download(
                "Download extracted line items",
                partial(items_csv, invoice),
                f"{stem}-items.csv",
                _CSV,
            )


def _review_downloads(category: str, record, scope: str) -> None:
    stem = export_stem(record.filename)
    artifacts = {
        SESSION_REVIEW: (
            ("Download reviewed invoice", corrected_json, "invoice.json", _JSON),
            ("Download reviewed line items", corrected_items, "items.csv", _CSV),
        ),
        VALIDATION: (
            ("Download validation JSON", validation_json, "validation.json", _JSON),
            ("Download validation CSV", validation_csv, "validation.csv", _CSV),
        ),
        DUPLICATES: (
            ("Download duplicate evidence", duplicate_json, "duplicates.json", _JSON),
        ),
        AUDIT: (("Download review audit", audit_json, "audit.json", _JSON),),
    }
    if category == VALIDATION and record.report is None:
        empty_state("No validation report", "Run validation in Review and Correction.")
        return
    st.caption(f"{scope} · {record.state.value.replace('_', ' ').title()}")
    for label, serializer, suffix, mime in artifacts[category]:
        prepared_download(label, partial(serializer, record), f"{stem}-{suffix}", mime)


def _saved_view(current, category: str) -> None:
    search = st.text_input(
        "Search saved invoices",
        placeholder="Invoice, filename or vendor",
        key="output_saved_query",
    )
    filters = Filters(query=search, archived="all")
    rows, count = current.page(filters, limit=50)
    if not count:
        empty_state(
            "No matching saved invoices",
            "Save an invoice from Review and Correction or initialize synthetic records in Invoice Registry.",
        )
        return
    if category == REGISTRY:
        cutoff = st.date_input("Balance reporting date", value=date.today())
        prepared_download(
            "Download registry CSV",
            lambda: export_csv(
                [registry_row(row, cutoff) for row in current.entries(filters)]
            ),
            "invoice-registry.csv",
            _CSV,
        )
        prepared_download(
            "Download vendor profiles CSV",
            lambda: export_csv(
                [
                    {
                        "Vendor": vendor.name,
                        "Tax identifier": vendor.tax_id,
                        "Email": vendor.email,
                        "Phone": vendor.phone,
                        "Address": vendor.address,
                    }
                    for vendor in current.vendors()
                ]
            ),
            "vendor-profiles.csv",
            _CSV,
        )
    if count > 50:
        st.caption(
            "Showing the first 50 matches for selection. Refine the search to find a specific invoice."
        )
    choices = {
        row.invoice.id: f"{row.invoice.number or row.filename} · {row.vendor or 'Vendor unavailable'}"
        for row in rows
    }
    key = st.selectbox("Saved invoice", list(choices), format_func=choices.get)
    view = current.details(key)
    stem = export_stem(view.document.filename)
    if category == REGISTRY:
        prepared_download(
            "Download saved invoice JSON",
            lambda: invoice_json([view]),
            f"{stem}-registry.json",
            _JSON,
        )
    elif category == PAYMENTS:
        if view.entry.payments:
            prepared_download(
                "Download payment history CSV",
                lambda: export_csv(payment_rows(view)),
                f"{stem}-payments.csv",
                _CSV,
            )
        else:
            empty_state(
                "No manual payment entries",
                "Record payments on the saved invoice in Invoice Registry.",
            )
    elif category == AUDIT:
        prepared_download(
            "Download saved audit history",
            lambda: json.dumps(audit_rows(view), default=str, indent=2),
            f"{stem}-saved-audit.json",
            _JSON,
        )
    else:
        _review_downloads(category, view.review, "Saved registry version")


def reports_page() -> None:
    """Offer working downloads with explicit data scope and availability."""
    page_header(
        "Reports and Exports",
        "Output",
        "Download existing invoice, review and registry records.",
    )
    storage_notice()
    report_builder()
    with st.expander("Existing document and registry exports"):
        _existing_exports()


def _existing_exports() -> None:
    with surface("output-picker"):
        category = st.selectbox(
            "Export category", _CATEGORIES, **remember("export_category", _CATEGORIES)
        )
        st.caption(f"Available formats · {_FORMATS[category]}")
    section_header(category)
    if category == BATCH:
        _batch_extract()
        return
    if category == SESSION_EXTRACT:
        _session_extract()
        return
    try:
        if category in {REGISTRY, PAYMENTS}:
            _saved_view(registry(), category)
            return
        scope = st.radio(
            "Data scope", ["Current session", "Saved registry"], horizontal=True
        )
        if scope == "Saved registry":
            _saved_view(registry(), category)
            return
        records = st.session_state.get("reviews", {})
        if not records:
            empty_state(
                "No session review records",
                "Process documents or change the data scope to Saved registry.",
            )
            return
        key = st.selectbox(
            "Review record",
            list(records),
            format_func=lambda key: records[key].filename,
        )
        _review_downloads(category, records[key], scope)
        if category == SESSION_REVIEW:
            rows = list(records.values())
            prepared_download(
                "Download reviewed summary CSV",
                partial(reviewed_summary, rows),
                "reviewed-summary.csv",
                _CSV,
            )
            if st.button("Prepare review ZIP"):
                try:
                    archive = review_zip(rows)
                except ValueError as exc:
                    st.error(str(exc))
                else:
                    prepared_download(
                        "Download reviewed ZIP",
                        archive,
                        "invoiceiq-review.zip",
                        "application/zip",
                    )
    except (RegistryError, OSError) as exc:
        st.error(str(exc))
