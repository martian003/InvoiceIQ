"""Verify invoice values and their wire representation."""

from decimal import Decimal

from invoiceiq.core.models import ExtractedField, Invoice, ProcessingStatus


def test_missing_amounts_and_confidence():
    invoice = Invoice()
    assert invoice.subtotal is invoice.total_tax is invoice.grand_total is None
    assert ExtractedField(raw=" 123 ").confidence is None


def test_invoice_json_round_trip():
    payload = {
        "metadata": {"number": "IQ-100", "invoice_date": "2025-01-01"},
        "currency": {"code": "GBP"},
        "subtotal": "10.01",
        "total_tax": "2.00",
        "grand_total": "12.01",
        "extracted_fields": {
            "grand_total": {"raw": "GBP 12.01", "normalized": "12.01"}
        },
    }
    invoice = Invoice.model_validate(payload)
    assert invoice.subtotal + invoice.total_tax == Decimal("12.01")
    assert Invoice.model_validate_json(invoice.model_dump_json()) == invoice
    assert invoice.extracted_fields["grand_total"].raw == "GBP 12.01"


def test_processing_statuses():
    assert {status.value for status in ProcessingStatus} == {
        "uploaded",
        "pending",
        "processing",
        "completed",
        "needs_review",
        "failed",
    }
