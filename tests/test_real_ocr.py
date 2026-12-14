"""Opt-in PaddleOCR integration smoke test, using only synthetic invoice inputs."""

import os
from random import Random

import pytest
from faker import Faker

from invoiceiq.demo.invoices import make_invoice
from invoiceiq.demo.layouts import LAYOUTS, render_pdf
from invoiceiq.demo.raster import encode_document
from invoiceiq.extraction.models import DocumentType, Method, Settings, Status
from invoiceiq.extraction.service import process_document


@pytest.mark.skipif(
    os.environ.get("INVOICEIQ_REAL_OCR") != "1",
    reason="Opt-in local OCR model integration",
)
def test_real_paddleocr_smoke():
    fake = Faker("en_US")
    fake.seed_instance(42)
    invoice = make_invoice(0, Random(42), fake, "indian_gst")
    pdf = render_pdf(invoice, LAYOUTS[0], "indian_gst")
    image, _ = encode_document(
        pdf, "png", [{"name": "rotation", "value": 90}], Random(43)
    )
    result = process_document("rotated-synthetic.png", image, Settings())
    page = result.pages[0]
    print(
        f"Real PaddleOCR: {result.status}, {page.ocr_seconds:.2f}s; {page.transforms}"
    )
    assert result.status == Status.COMPLETED
    assert result.classification.type == DocumentType.PNG
    assert page.classification.strategy == Method.OCR
    assert any(
        "Paddle document orientation" in transform for transform in page.transforms
    )
    assert "Invoice" in result.raw_text and invoice.metadata.number in result.raw_text
    assert page.source_to_ocr is not None
    assert any(
        line.polygon and line.confidence.recognition is not None
        for block in page.blocks
        for line in block.lines
    )
