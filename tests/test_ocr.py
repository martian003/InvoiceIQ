"""Raster transforms, Paddle result mapping and lazy CPU initialization."""

import sys
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image, ImageDraw

from invoiceiq.extraction.models import Method, PageClassification, PageType, Settings
from invoiceiq.extraction.ocr import OCRError, PaddleBackend, parse_paddle_result
from invoiceiq.extraction.preprocess import (
    Raster,
    RasterError,
    grayscale_threshold,
    load_image,
    map_polygon,
    prepare_raster,
    rotation_geometry,
)


def image():
    source = Image.new("RGB", (300, 200), "#eeeeee")
    draw = ImageDraw.Draw(source)
    for y in range(30, 170, 20):
        draw.line((20, y, 260, y + 12), fill="#777777", width=2)
    return source


def source_page():
    return PageClassification(
        number=1,
        type=PageType.IMAGE,
        strategy=Method.OCR,
        reason="Image",
        width=300,
        height=200,
        unit="px",
    )


def test_base_enhancement_and_invalid_image():
    original = image()
    prepared = prepare_raster(Raster(original), Settings(profile="standard"))
    assert prepared.image.mode == "L" and original.mode == "RGB"
    assert "contrast" in prepared.steps[0]
    with pytest.raises(RasterError, match="decode"):
        load_image(b"invalid")


def test_cv_threshold_deskew_rotation_and_inverse():
    pytest.importorskip("cv2")
    original = image()
    assert set(grayscale_threshold(original, adaptive=False).get_flattened_data()) <= {
        0,
        255,
    }
    assert set(grayscale_threshold(original, adaptive=True).get_flattened_data()) <= {
        0,
        255,
    }
    quiet = prepare_raster(Raster(original), Settings(profile="noisy"))
    assert "Median noise reduction" in quiet.steps
    prepared = prepare_raster(
        Raster(original), Settings(profile="low_resolution", rotation=90, deskew=True)
    )
    leveled = prepare_raster(Raster(original), Settings(deskew=True))
    assert any(step.startswith("Deskew") for step in leveled.steps)
    initial = [(10, 15), (65, 82)]
    transformed = [(prepared.transform @ [x, y, 1])[:2] for x, y in initial]
    assert np.allclose(map_polygon(transformed, prepared.transform, 300, 200), initial)


def test_ocr_result_distinguishes_low_missing_and_geometry():
    raw = {
        "rec_texts": ["total", "value"],
        "rec_scores": [0.1],
        "rec_boxes": [[1, 2, 20, 8], [2, 12, 20, 18]],
    }
    parsed = parse_paddle_result(raw, Raster(image()), source_page())
    assert parsed.lines[0].confidence.recognition == 0.1
    assert parsed.lines[1].confidence.recognition is None
    assert parsed.lines[0].confidence.detection is None
    assert parsed.lines[0].polygon == [(1, 2), (20, 2), (20, 8), (1, 8)]


def test_auto_rotation_geometry():
    pytest.importorskip("cv2")
    original = [(20, 30), (95, 30), (95, 45), (20, 45)]
    rotation, _ = rotation_geometry(300, 200, 90)
    polygon = [(rotation @ [x, y, 1])[:2] for x, y in original]
    raw = {
        "rec_texts": ["total"],
        "doc_preprocessor_res": {"angle": 90},
        "rec_polys": [polygon],
    }
    parsed = parse_paddle_result(raw, Raster(image()), source_page())
    assert np.allclose(parsed.lines[0].polygon, original)
    assert parsed.steps[-1].endswith("90 degrees")


def test_lazy_reuse_and_actionable_errors(monkeypatch):
    constructors = []

    class Engine:
        def __init__(self, **kwargs):
            constructors.append(kwargs)

        def predict(self, pixels, **options):
            assert pixels.shape == (200, 300, 3)
            assert options["use_doc_orientation_classify"] is False
            return [{"rec_texts": ["receipt"]}]

    monkeypatch.setitem(sys.modules, "paddleocr", SimpleNamespace(PaddleOCR=Engine))
    backend = PaddleBackend()
    assert not constructors
    for _ in range(2):
        assert backend.recognize(
            Raster(image()), source_page(), auto_orient=False
        ).lines
    assert len(constructors) == 1 and constructors[0]["device"] == "cpu"

    def no_weights(**kwargs):
        raise FileNotFoundError("model weights")

    monkeypatch.setitem(sys.modules, "paddleocr", SimpleNamespace(PaddleOCR=no_weights))
    with pytest.raises(OCRError) as missing_model:
        PaddleBackend().recognize(Raster(image()), source_page(), auto_orient=False)
    assert missing_model.value.code == "ocr_models"
    monkeypatch.setitem(sys.modules, "paddleocr", None)
    with pytest.raises(OCRError) as missing:
        PaddleBackend().recognize(Raster(image()), source_page(), auto_orient=False)
    assert missing.value.code == "ocr_dependencies"


def test_backend_predict_and_initialization_failures(monkeypatch):
    class BrokenEngine:
        def predict(self, *args, **kwargs):
            raise RuntimeError("backend runtime error")

    monkeypatch.setitem(
        sys.modules,
        "paddleocr",
        SimpleNamespace(PaddleOCR=lambda **kwargs: BrokenEngine()),
    )
    with pytest.raises(OCRError) as caught:
        PaddleBackend().recognize(Raster(image()), source_page(), auto_orient=False)
    assert caught.value.code == "ocr_processing"

    def invalid_engine(**kwargs):
        raise ValueError("invalid runtime")

    monkeypatch.setitem(
        sys.modules, "paddleocr", SimpleNamespace(PaddleOCR=invalid_engine)
    )
    with pytest.raises(OCRError) as caught:
        PaddleBackend().recognize(Raster(image()), source_page(), auto_orient=False)
    assert caught.value.code == "ocr_initialization"


def test_aligned_ocr_rows_form_spatial_table_candidates():
    from invoiceiq.extraction.layout import ocr_table_candidates
    from invoiceiq.extraction.models import Box, Line

    lines = []
    for index, values in enumerate(
        [("Name", "Qty", "Cost"), ("Bolt", "2", "10.00"), ("Tape", "4", "6.00")]
    ):
        for column, raw in enumerate(values):
            left, top = 15 + 75 * column, 40 + 21 * index
            lines.append(
                Line(
                    page=1,
                    method=Method.OCR,
                    raw_text=raw,
                    normalized_text=raw,
                    box=Box(left=left, top=top, right=left + 26, bottom=top + 12),
                )
            )
    tables = ocr_table_candidates(lines, lambda line: line.box)
    assert len(tables) == 1 and tables[0].strategy == "aligned_text_candidate"
    assert tables[0].rows[-1].cells[-1].raw_text == "6.00"
    assert not ocr_table_candidates(lines[:6], lambda line: line.box)
