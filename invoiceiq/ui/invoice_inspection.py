"""Presentation of structured invoice values and source evidence."""

from io import BytesIO

import streamlit as st
from PIL import Image, ImageDraw

from invoiceiq.extraction.models import PageClassification
from invoiceiq.semantic.exports import items_csv, summary_csv
from invoiceiq.semantic.models import Evidence, InvoiceField, InvoiceResult

from .design import status_badge

SECTIONS = {
    "Invoice details": (
        "invoice_number",
        "invoice_date",
        "due_date",
        "purchase_order",
        "reference_number",
        "invoice_type",
    ),
    "Vendor details": (
        "vendor_name",
        "vendor_address",
        "vendor_tax_id",
        "vendor_email",
        "vendor_phone",
    ),
    "Customer details": (
        "customer_name",
        "customer_address",
        "customer_tax_id",
        "billing_address",
        "shipping_address",
    ),
    "Financial summary": (
        "currency",
        "subtotal",
        "discount",
        "shipping",
        "additional_charges",
        "total_tax",
        "grand_total",
        "amount_paid",
        "amount_due",
    ),
    "Tax breakdown": ("cgst", "sgst", "igst", "vat", "gst"),
    "Payment information": ("payment_terms", "payment_method"),
}


def _name(key: str) -> str:
    return key.replace("_", " ").title()


def draw_field(image: bytes, source: Evidence, page: PageClassification) -> bytes:
    """Highlight the field on a preview in original display coordinates."""
    with Image.open(BytesIO(image)) as original:
        output = original.convert("RGB")
    box = source.box
    if box is None:
        return image
    sx, sy = output.width / page.width, output.height / page.height
    bounds = (box.left * sx, box.top * sy, box.right * sx, box.bottom * sy)
    draw = ImageDraw.Draw(output, "RGBA")
    draw.rectangle(
        bounds, fill=(124, 58, 237, 48), outline=(124, 58, 237, 255), width=3
    )
    buffer = BytesIO()
    output.save(buffer, "PNG")
    return buffer.getvalue()


def _evidence_details(field: InvoiceField) -> None:
    for warn in field.warnings:
        st.warning(warn)
    for index, source in enumerate([field.source, *field.alternatives]):
        if source is None:
            continue
        st.caption(
            f"{'Selected source' if index == 0 else 'Alternative'} · Page {source.page} · {source.method.value}"
        )
        st.text(source.raw)
        if source.source_text and source.source_text != source.raw:
            st.caption("Source text")
            st.text(source.source_text)
        st.caption(
            f"Matched label · {source.label or 'Context evidence'}  |  Ranking score · {source.score:g}/100"
        )
        if source.ocr_confidence is not None:
            st.caption(f"OCR recognition confidence · {source.ocr_confidence:.1%}")
        if index:
            for warning in source.warnings:
                st.caption(warning)


def invoice_tab(result: InvoiceResult, stem: str) -> None:
    """Show invoice sections, line items and provenance without correction controls."""
    for warning in result.invoice.warnings:
        st.warning(warning)
    columns = st.columns(3)
    columns[0].download_button(
        "Invoice JSON",
        result.invoice.model_dump_json(indent=2),
        f"{stem}-invoice.json",
        "application/json",
        on_click="ignore",
    )
    columns[1].download_button(
        "Summary CSV",
        summary_csv(result),
        f"{stem}-summary.csv",
        "text/csv",
        on_click="ignore",
    )
    columns[2].download_button(
        "Line items CSV",
        items_csv(result),
        f"{stem}-items.csv",
        "text/csv",
        on_click="ignore",
        disabled=not result.invoice.items,
    )
    for section, keys in SECTIONS.items():
        with st.expander(section, expanded=section == "Invoice details"):
            for key in keys:
                field = result.invoice.fields[key]
                left, right = st.columns([1, 2])
                left.caption(_name(key))
                right.markdown(status_badge(field.status.value))
                if field.value is not None:
                    right.text(str(field.value))
                if field.source or field.warnings:
                    with right.popover(
                        "Source and alternatives", use_container_width=False
                    ):
                        _evidence_details(field)
    st.subheader("Line items")
    if not result.invoice.items:
        st.caption("No item rows detected.")
        return
    st.dataframe(
        [
            {
                "Page": item.page,
                **{
                    _name(key): str(field.value) if field.value is not None else None
                    for key, field in item.fields.items()
                },
            }
            for item in result.invoice.items
        ],
        hide_index=True,
    )
    selected = st.selectbox(
        "Line item evidence",
        range(len(result.invoice.items)),
        format_func=lambda index: (
            f"Row {index + 1} · Page {result.invoice.items[index].page}"
        ),
    )
    item = result.invoice.items[selected]
    field_key = st.selectbox("Column evidence", list(item.fields), format_func=_name)
    field = item.fields[field_key]
    st.markdown(status_badge(field.status.value))
    _evidence_details(field)
