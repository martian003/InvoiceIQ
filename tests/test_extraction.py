"""Classification, native text, mixed-page recovery and cache behavior."""

from io import BytesIO

import pymupdf
import pytest
from PIL import Image

from invoiceiq.extraction.classify import classify_document
from invoiceiq.extraction.models import (
    Box,
    Confidence,
    DocumentResult,
    DocumentType,
    Line,
    Method,
    PageType,
    Settings,
    Status,
)
from invoiceiq.extraction.ocr import OCRError, OCRResult
from invoiceiq.extraction.service import (
    ExtractionCache,
    process_batch,
    process_document,
)
from invoiceiq.ingestion.documents import inspect_document


def image_bytes(kind="PNG"):
    output = BytesIO()
    Image.new("RGB", (640, 820), "white").save(output, kind)
    return output.getvalue()


def add_native(pdf, *, table=False):
    page = pdf.new_page(width=600, height=800)
    page.insert_text((50, 45), "Invoice from Example Trading Company")
    page.insert_text((50, 75), "Items, services and invoice information below")
    if table:
        for x in (45, 150, 220, 300):
            page.draw_line((x, 100), (x, 192))
        for y in (100, 123, 146, 169, 192):
            page.draw_line((45, y), (300, y))
        for index, values in enumerate(
            (
                ("Name", "Units", "Price"),
                ("Widget", "2", "24.00"),
                ("Service", "1", "9.00"),
                ("Packing", "3", "5.50"),
            )
        ):
            for x, value in zip((50, 155, 225), values, strict=True):
                page.insert_text((x, 115 + index * 23), value)
    return page


def add_scan(pdf, *, label=None):
    page = pdf.new_page(width=600, height=800)
    page.insert_image(page.rect, stream=image_bytes())
    if label:
        page.insert_text((34, 55), label)
    return page


@pytest.mark.parametrize(
    ("suffix", "encoding", "expected"),
    [
        ("png", "PNG", DocumentType.PNG),
        ("jpg", "JPEG", DocumentType.JPEG),
    ],
)
def test_image_classification(suffix, encoding, expected):
    result = classify_document(f"sample.{suffix}", image_bytes(encoding))
    assert result.type == expected
    assert result.pages[0].strategy == Method.OCR
    assert result.pages[0].unit == "px"


def test_pdf_classification_and_tiny_text_layer():
    with pymupdf.open() as pdf:
        add_native(pdf)
        add_scan(pdf, label="1")
        report = classify_document("hybrid.pdf", pdf.tobytes())
        assert report.type == DocumentType.HYBRID
        assert [page.type for page in report.pages] == [
            PageType.DIGITAL,
            PageType.SCANNED,
        ]
        assert report.pages[1].image_coverage > 0.9
        assert report.pages[1].text_chars == 1
    with pymupdf.open() as pdf:
        add_scan(pdf)
        assert classify_document("scan.pdf", pdf.tobytes()).type == DocumentType.SCANNED
        page = pdf[0]
        page.insert_text(
            (34, 55), "Detailed invoice notes for a substantial selectable text layer"
        )
        page.insert_text(
            (34, 78), "Second block with order information and settlement notes"
        )
        assert (
            classify_document("same-page.pdf", pdf.tobytes()).pages[0].strategy
            == Method.HYBRID
        )
    assert classify_document("broken.pdf", b"garbage").type == DocumentType.INVALID


def test_native_tables_empty_pages_and_rotation():
    with pymupdf.open() as pdf:
        add_native(pdf, table=True)
        add_native(pdf).set_rotation(90)
        pdf.new_page()
        result = process_document("text.pdf", pdf.tobytes())
    assert result.classification.type == DocumentType.DIGITAL
    assert result.status == Status.COMPLETED
    first, turned, empty = result.pages
    assert "Widget" in first.raw_text
    assert first.raw_text.count("Widget") == 1
    assert any(table.strategy == "ruled" for table in first.tables)
    assert any(
        cell and cell.raw_text == "24.00"
        for table in first.tables
        for row in table.rows
        for cell in row.cells
    )
    assert any(line.words for block in first.blocks for line in block.lines)
    assert all(
        line.confidence is None for block in first.blocks for line in block.lines
    )
    assert turned.classification.rotation == 90 and turned.classification.width == 800
    assert "Trading" in turned.raw_text
    assert turned.raw_text.splitlines() == [
        "Invoice from Example Trading Company",
        "Items, services and invoice information below",
    ]
    assert all(
        0 <= line.box.left < line.box.right <= 800
        for block in turned.blocks
        for line in block.lines
    )
    assert empty.classification.type == PageType.EMPTY and empty.warnings
    assert DocumentResult.model_validate_json(result.model_dump_json()) == result


class MockBackend:
    """Deterministic page adapter for ordinary unit tests."""

    def __init__(self, fail_pages=()):
        self.calls = 0
        self.fail_pages = fail_pages

    def recognize(self, raster, page, *, auto_orient):
        self.calls += 1
        if page.number in self.fail_pages:
            raise OCRError("mock_failure", "Mock OCR failed.")
        line = Line(
            page=page.number,
            method=Method.OCR,
            raw_text="  Recognized   text ",
            normalized_text="Recognized text",
            box=Box(left=6, top=10, right=120, bottom=20),
            confidence=Confidence(recognition=0.72),
        )
        return OCRResult([line], 0.01, raster.transform, raster.steps)


def test_partial_and_page_limit_with_batch():
    with pymupdf.open() as pdf:
        add_native(pdf)
        add_scan(pdf)
        add_scan(pdf)
        content = pdf.tobytes()
    progress = []
    backend = MockBackend(fail_pages=(2,))
    result = process_document(
        "mixed.pdf",
        content,
        backend=backend,
        progress=lambda done, total: progress.append((done, total)),
    )
    assert result.status == Status.PARTIAL
    assert [page.status for page in result.pages] == [
        Status.COMPLETED,
        Status.FAILED,
        Status.COMPLETED,
    ]
    assert result.pages[1].errors[0].code == "mock_failure"
    assert result.pages[2].normalized_text == "Recognized text"
    assert result.statistics.pages_processed == 2
    assert progress == [(1, 3), (2, 3), (3, 3)]
    batch = list(
        process_batch(
            [("mixed.pdf", content), ("invalid.pdf", b"?")],
            Settings(max_pages=1),
            backend=backend,
        )
    )
    assert batch[0].status == Status.PARTIAL and batch[0].errors[0].code == "page_limit"
    assert batch[1].status == Status.FAILED


def test_digital_extraction_with_ocr_disabled_and_cache():
    backend = MockBackend()
    data = image_bytes()
    metadata = inspect_document("sample.png", data)
    cache = ExtractionCache(max_entries=2)
    default = Settings()
    first = cache.process(metadata, data, default, backend=backend)
    alias = cache.process(
        inspect_document("alias.png", data), data, default, backend=backend
    )
    assert first.raw_text == alias.raw_text and alias.metadata.filename == "alias.png"
    assert backend.calls == 1
    assert (
        cache.process(metadata, data, Settings(dpi=260), backend=backend).status
        == Status.COMPLETED
    )
    assert (
        cache.process(
            metadata, data, Settings(ocr_enabled=False), backend=backend
        ).status
        == Status.FAILED
    )
    cache.forget(metadata.sha256)
    cache.process(metadata, data, default, backend=backend)
    assert backend.calls == 3


def test_same_page_native_text_survives_unavailable_ocr():
    class UnavailableBackend:
        calls = 0

        def recognize(self, raster, page, *, auto_orient):
            self.calls += 1
            raise OCRError("ocr_dependencies", "OCR stack is unavailable.")

    backend = UnavailableBackend()
    with pymupdf.open() as pdf:
        for _ in range(2):
            page = add_scan(pdf)
            page.insert_text((40, 55), "This page has a valid native invoice heading")
            page.insert_text((40, 75), "The image may contain other commercial text")
        content = pdf.tobytes()
    result = process_document("mixed.pdf", content, backend=backend)
    assert result.status == Status.PARTIAL
    assert all(page.classification.strategy == Method.HYBRID for page in result.pages)
    assert all(page.errors[0].code == "ocr_dependencies" for page in result.pages)
    assert all("valid native invoice heading" in page.raw_text for page in result.pages)
    assert backend.calls == 1
