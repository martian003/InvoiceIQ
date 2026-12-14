"""Test semantic extraction on hand-built invoice layouts and source evidence."""

import json
from datetime import date
from decimal import Decimal
from io import BytesIO
from zipfile import ZipFile

import pymupdf
import pytest

from invoiceiq.demo.evaluate_invoices import _row_pairs, score_invoice, summarize
from invoiceiq.semantic.candidates import match_label
from invoiceiq.semantic.exports import batch_json, invoice_zip, summary_csv
from invoiceiq.semantic.models import FieldStatus, InvoiceField
from invoiceiq.semantic.normalize import currency, invoice_date, money
from invoiceiq.semantic.service import (
    extract_invoice,
    process_invoice,
    process_invoices,
)

D = Decimal


def _pdf(*pages):
    with pymupdf.open() as doc:
        for fixtures in pages:
            page = doc.new_page(width=640, height=820)
            for x, y, text in fixtures:
                page.insert_text((x, y), text, fontsize=9)
        return doc.tobytes()


def _fields(*text):
    return [(42, 40 + i * 22, value) for i, value in enumerate(text)]


@pytest.mark.parametrize(
    ("raw", "code", "expected"),
    [
        ("INR 12,34,567.20", "INR", D("1234567.20")),
        ("USD 1,234.56", "USD", D("1234.56")),
        ("1.234,56 EUR", "EUR", D("1234.56")),
        ("(1 234,50)", "EUR", D("-1234.50")),
        ("(£4.00)", "GBP", D("-4.00")),
        ("1,234", "USD", D("1234")),
        ("1,234", None, None),
    ],
)
def test_money_formats(raw, code, expected):
    assert money(raw, code)[0] == expected


def test_currency_dates_and_ocr_artifact_warnings():
    assert currency("$35.00") == (
        None,
        ["Currency marks are ambiguous or conflicting."],
    )
    assert currency("CAD $35.00")[0] == "CAD"
    assert currency("€35.00")[0] == "EUR"
    assert currency("USD 9, EUR 9")[0] is None
    repaired, warnings = money("1O.0O", "USD")
    assert repaired == D("10.00") and warnings
    assert money("WHOLESALE")[0] is None
    assert invoice_date("Sep 3, 2025")[0] == date(2025, 9, 3)
    assert invoice_date("3rd September 2025")[0] == date(2025, 9, 3)
    assert invoice_date("2025 / 09 / 03")[0] == date(2025, 9, 3)
    assert invoice_date("03/09/2025")[0] is None
    assert invoice_date("03/09/2025", "DMY")[0] == date(2025, 9, 3)
    assert invoice_date("30/02/2025")[0] is None


def test_unknown_layout_roles_amounts_and_source_boxes():
    entries = _fields(
        "Commercial Invoice",
        "Tax Invoice Number: NK-620",
        "Issve Date: Sept 3, 2025",
        "Payment Due: 2025-09-24",
        "Purchase Order: PO-S-40",
        "Reference: REF-X-2",
        "Currency: CAD",
    )
    entries += [
        (46, 210, "Buyer"),
        (320, 210, "Issued by"),
        (46, 228, "Bright Works Ltd"),
        (320, 228, "Northlight Supply Co"),
        (46, 243, "16 Stone Street"),
        (320, 243, "24 Painted Road"),
        (46, 258, "Toronto"),
        (320, 258, "Calgary"),
        (46, 273, "VAT Number: CA1234567"),
        (320, 273, "Tax ID: CA8765432"),
        (320, 288, "orders@sample.example"),
        (320, 303, "Phone: +1 403 555 0110"),
        (46, 318, "Ship To"),
        (46, 335, "30 Every Avenue"),
        (46, 350, "Edmonton"),
        (45, 395, "Total Before Tax"),
        (180, 395, "120.00"),
        (45, 416, "VAT 10% on 120.00"),
        (180, 416, "12.00"),
        (45, 438, "Total VAT"),
        (180, 438, "12.00"),
        (45, 460, "Total Including Tax: 132.00"),
        (45, 482, "Amount Paid: 32.00"),
        (45, 504, "Amount Payable: 100.00"),
        (45, 526, "Payment Terms: Net 21"),
        (45, 548, "Payment Method: Bank transfer"),
    ]
    body = _pdf(entries)
    result = process_invoice("layout.pdf", body)
    fields = result.invoice.fields
    assert fields["invoice_number"].value == "NK-620"
    assert fields["reference_number"].value == "REF-X-2"
    assert fields["invoice_date"].value == date(2025, 9, 3)
    assert fields["purchase_order"].value == "PO-S-40"
    assert fields["due_date"].value == date(2025, 9, 24)
    for name, value in {
        "vendor_name": "Northlight Supply Co",
        "customer_name": "Bright Works Ltd",
        "vendor_address": "24 Painted Road\nCalgary",
        "customer_address": "16 Stone Street\nToronto",
        "shipping_address": "30 Every Avenue\nEdmonton",
        "vendor_tax_id": "CA8765432",
        "customer_tax_id": "CA1234567",
        "vendor_email": "orders@sample.example",
        "currency": "CAD",
        "subtotal": D(120),
        "vat": D(12),
        "total_tax": D(12),
        "grand_total": D(132),
        "amount_due": D(100),
        "amount_paid": D(32),
        "payment_method": "Bank transfer",
    }.items():
        assert fields[name].value == value, name
    assert fields["vendor_phone"].value == "+1 403 555 0110"
    evidence = fields["subtotal"].source
    assert evidence.raw == "120.00" and evidence.page == 1 and evidence.box.left >= 175
    assert fields["invoice_number"].source.source_text == "Tax Invoice Number: NK-620"
    assert evidence.ocr_confidence is None
    assert (
        json.loads(batch_json([result]))[0]["invoice"]["fields"]["grand_total"]["value"]
        == "132.00"
    )


def test_fuzzy_alias_spatial_dates_conflicting_values_and_custom_registry():
    assert (
        match_label("Invoicc Number: RV-01", {"number": ("invoice number",)}).strength
        < 1
    )
    page = [
        (40, 42, "Invoice No: X-123"),
        (240, 42, "Issue Date"),
        (240, 64, "03/04/2025"),
        (40, 94, "Invoice Number: X-321"),
        (40, 116, "Voucher Key: V-99"),
    ]
    document = process_invoice("ambiguous.pdf", _pdf(page)).document
    fields = extract_invoice(
        document, aliases={"reference_number": ("voucher key",)}
    ).fields
    assert fields["invoice_number"].status == FieldStatus.AMBIGUOUS
    assert {
        fields["invoice_number"].source.value,
        fields["invoice_number"].alternatives[0].value,
    } == {"X-123", "X-321"}
    assert (
        fields["invoice_date"].value is None
        and fields["invoice_date"].status == FieldStatus.AMBIGUOUS
    )
    assert fields["reference_number"].value == "V-99"
    assert fields["grand_total"].status == FieldStatus.MISSING


def test_two_pages_variable_columns_wrapped_description_and_summary_rows():
    header = [
        (40, 80, "Item code"),
        (126, 80, "Description"),
        (295, 80, "Unit"),
        (345, 80, "Qty"),
        (400, 80, "Unit price"),
        (494, 80, "Tax %"),
        (555, 80, "Total"),
    ]
    first = header + [
        (40, 106, "D-10"),
        (126, 106, "Measuring bracket"),
        (299, 106, "EA"),
        (352, 106, "3"),
        (412, 106, "7.25"),
        (503, 106, "5"),
        (560, 106, "21.75"),
        (126, 117, "with gasket"),
        (40, 145, "Subtotal"),
        (560, 145, "21.75"),
    ]
    second = header + [
        (40, 110, "D-20"),
        (126, 110, "Seal ring"),
        (352, 110, "4"),
        (412, 110, "2.10"),
        (503, 110, "5"),
        (560, 110, "8.40"),
        (40, 155, "Grand total"),
        (560, 155, "30.15"),
    ]
    result = process_invoice("items.pdf", _pdf(first, second))
    assert len(result.invoice.items) == 2
    a, b = result.invoice.items
    assert a.fields["description"].value == "Measuring bracket with gasket"
    assert a.fields["unit"].value == "EA" and b.fields["unit"].value is None
    assert b.page == 2 and b.fields["total"].value == D("8.40")
    assert a.fields["quantity"].value == D("3")
    assert result.invoice.fields["grand_total"].value == D("30.15")


def test_tax_components_unresolved_currency_and_safe_batch_output():
    good = _pdf(
        _fields(
            "Invoice",
            "CGST 6%: 6.00",
            "SGST 6%: 6.00",
            "IGST: 12.00",
            "Grand Total: $112.00",
            "Invoice Date: 2025-06-01",
        )
    )
    result, invalid = process_invoices([("safe.pdf", good), ("invalid.pdf", b"?")])
    fields = result.invoice.fields
    assert [fields[key].value for key in ("cgst", "sgst", "igst")] == [
        D(6),
        D(6),
        D(12),
    ]
    assert fields["currency"].status == FieldStatus.AMBIGUOUS
    assert invalid.document.errors and invalid.invoice.warnings
    base_only = process_invoice(
        "tax-base.pdf", _pdf(_fields("Invoice", "VAT 10% on 120.00"))
    )
    assert base_only.invoice.fields["vat"].value is None
    fields["reference_number"] = InvoiceField(value="=HYPERLINK(1)")
    assert "'=HYPERLINK(1)" in summary_csv(result)
    with ZipFile(BytesIO(invoice_zip([("../private/safe.pdf", result)]))) as archive:
        assert "001-safe/invoice.json" in archive.namelist()
        assert len(archive.namelist()) == 3


def test_benchmark_scores_displayed_values_and_missing_extra_rows():
    result = process_invoice(
        "amount.pdf", _pdf(_fields("Invoice No: TEST-01", "Total: 107.00"))
    )
    row = score_invoice(
        {"metadata": {"number": "TEST-01"}, "grand_total": "107.00"}, result.invoice
    )
    summary = summarize([{**row, "processing_seconds": 0.02, "semantic_seconds": 0.01}])
    assert summary["fields"]["grand_total"]["accuracy"] == 1
    assert summary["missing_field_detection"] == 1
    assert summary["line_recall"] is None
    original = [{"sku": "1", "description": "A"}, {"sku": "2", "description": "B"}]
    actual = [{"sku": "2", "description": "B"}, {"sku": "3", "description": "C"}]
    assert _row_pairs(original, actual) == [(1, 0)]
