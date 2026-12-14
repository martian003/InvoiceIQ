"""Renderer references, reproducible evaluation metrics and safe export contracts."""

import json
from io import BytesIO
from zipfile import ZipFile

import pytest

from invoiceiq.demo.dataset import DatasetConfig, generate_dataset
from invoiceiq.demo.evaluate import (
    aggregate,
    evaluate_result,
    run_evaluation,
    text_errors,
)
from invoiceiq.extraction.exports import extraction_zip, table_csv
from invoiceiq.extraction.models import Cell, Method, Row, Settings, Table
from invoiceiq.extraction.service import process_document


def test_spreadsheet_formula_escaping_and_zip_members():
    dangerous = ["=A1", "  +cmd", "@SUM(1)", "-2", "\tunsafe", "safe", "Literal, value"]
    cells = [
        Cell(
            page=1,
            method=Method.OCR,
            column=index,
            raw_text=value,
            normalized_text=value,
        )
        for index, value in enumerate(dangerous)
    ]
    table = Table(
        page=1,
        method=Method.OCR,
        strategy="test",
        rows=[Row(page=1, method=Method.OCR, cells=cells)],
    )
    assert (
        table_csv(table)
        == "'=A1,'  +cmd,'@SUM(1),'-2,'\tunsafe,safe,\"Literal, value\"\r\n"
    )
    result = process_document("broken.pdf", b"bad")
    with ZipFile(
        BytesIO(
            extraction_zip([("../../hostile.pdf", result), ("hostile.pdf", result)])
        )
    ) as archive:
        assert archive.namelist() == [
            "001-hostile/text.txt",
            "001-hostile/extraction.json",
            "002-hostile/text.txt",
            "002-hostile/extraction.json",
        ]


def test_cer_wer_and_missing_reference():
    assert text_errors(" A\nB  Ｃ ", "A B D") == {
        "char_edits": 1,
        "reference_chars": 5,
        "word_edits": 1,
        "reference_words": 3,
    }
    row = {
        "document_id": "sample",
        "format": "digital_pdf",
        "split": "development",
        "page_count": 1,
    }
    failed = process_document("broken.pdf", b"bad")
    record = evaluate_result(row, {}, failed)
    assert record["cer"] is record["wer"] is None
    assert aggregate([record])["document_failure_rate"] == 1
    with_refs = evaluate_result(
        row, {"reference_text": {"source": "renderer_inputs", "pages": ["A B"]}}, failed
    )
    assert with_refs["cer"] == with_refs["wer"] == 1


def test_evaluation_reports_and_reference_coverage(tmp_path):
    dataset = tmp_path / "benchmark"
    manifest = generate_dataset(
        dataset, DatasetConfig(13, images=0, scanned=0, challenging=0)
    )
    row = next(
        item for item in manifest["documents"] if item["category"] == "multi_page"
    )
    annotation = json.loads(
        (dataset / row["annotation_path"]).read_text(encoding="utf-8")
    )
    reference = annotation["reference_text"]
    assert reference["source"] == "renderer_inputs"
    assert len(reference["pages"]) == row["page_count"]
    assert "Items continue" in reference["pages"][0]
    assert "Grand total" in reference["pages"][-1]
    output = tmp_path / "reports"
    report = run_evaluation(
        dataset,
        output,
        split="development",
        formats=("digital_pdf",),
        limit=3,
        settings=Settings(ocr_enabled=False),
    )
    assert (
        report["overall"]["documents"] == report["overall"]["reference_documents"] == 3
    )
    assert report["overall"]["classification_accuracy"] == 1
    assert report["overall"]["ocr_success_rate"] is None
    assert {name.name for name in output.iterdir()} == {
        "extraction.json",
        "documents.csv",
        "summary.csv",
    }
    assert all(item["split"] == "development" for item in report["documents"])
    with pytest.raises(ValueError, match="No benchmark documents"):
        run_evaluation(dataset, output, split="evaluation", formats=("jpeg",))
