"""Lazy local PaddleOCR adapter that preserves backend confidence and geometry."""

from dataclasses import dataclass
from math import isfinite
from threading import RLock
from time import perf_counter
from typing import Protocol

import numpy as np
from numpy.typing import NDArray

from invoiceiq.extraction.models import (
    Box,
    Confidence,
    Line,
    Method,
    PageClassification,
    normalize_text,
)
from invoiceiq.extraction.preprocess import Raster, map_polygon, rotation_geometry


class OCRError(RuntimeError):
    """A safe OCR setup or inference error."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass
class OCRResult:
    """Recognized lines and preprocessing metadata."""

    lines: list[Line]
    seconds: float
    transform: NDArray
    steps: list[str]


class OCRBackend(Protocol):
    """Page-level recognition contract for local backends and tests."""

    def recognize(
        self, raster: Raster, page: PageClassification, *, auto_orient: bool
    ) -> OCRResult:
        """Recognize one prepared raster."""


def _score(value: object) -> float | None:
    if value is None:
        return None
    result = float(value)
    return result if isfinite(result) and 0 <= result <= 1 else None


def parse_paddle_result(
    result: dict, raster: Raster, page: PageClassification
) -> OCRResult:
    """Parse PaddleOCR 3.x result mappings without inventing scores."""
    transform = raster.transform.copy()
    steps = raster.steps.copy()
    angle = result.get("doc_preprocessor_res", {}).get("angle", -1)
    if angle in {90, 180, 270}:
        rotation, _ = rotation_geometry(*raster.image.size, angle)
        transform = rotation @ transform
        steps.append(f"Paddle document orientation: {angle} degrees")
    lines = []
    scores = result.get("rec_scores", [])
    polygons = result.get("rec_polys", [])
    boxes = result.get("rec_boxes", [])
    texts = result.get("rec_texts")
    if texts is None:
        raise ValueError("Missing recognition text results.")
    for index, text in enumerate(texts):
        if not text.strip():
            continue
        polygon = None
        if index < len(polygons):
            polygon = polygons[index]
        elif index < len(boxes):
            left, top, right, bottom = boxes[index]
            polygon = [(left, top), (right, top), (right, bottom), (left, bottom)]
        mapped = (
            map_polygon(polygon, transform, page.width, page.height)
            if polygon is not None
            else None
        )
        bounds = None
        if mapped:
            xs, ys = zip(*mapped, strict=True)
            bounds = Box(left=min(xs), top=min(ys), right=max(xs), bottom=max(ys))
        recognition = _score(scores[index]) if index < len(scores) else None
        lines.append(
            Line(
                page=page.number,
                method=Method.OCR,
                raw_text=text,
                normalized_text=normalize_text(text),
                box=bounds,
                polygon=mapped,
                confidence=Confidence(recognition=recognition),
                order=index,
            )
        )
    return OCRResult(lines, 0, transform, steps)


class PaddleBackend:
    """Reuse one CPU engine. Serialize model initialization and inference."""

    def __init__(self) -> None:
        self._engine = None
        self._lock = RLock()
        self._auto_orient: bool | None = None

    def _initialize(self, auto_orient: bool):
        try:
            from paddleocr import PaddleOCR
        except (ImportError, OSError) as exc:
            raise OCRError(
                "ocr_dependencies",
                "Install the optional OCR CPU stack with uv sync --extra ocr.",
            ) from exc
        try:
            return PaddleOCR(
                device="cpu",
                text_detection_model_name="PP-OCRv5_mobile_det",
                text_recognition_model_name="en_PP-OCRv5_mobile_rec",
                doc_orientation_classify_model_name="PP-LCNet_x1_0_doc_ori",
                use_doc_orientation_classify=auto_orient,
                use_doc_unwarping=False,
                use_textline_orientation=False,
                enable_mkldnn=False,
                cpu_threads=4,
                text_det_limit_side_len=1600,
                text_det_limit_type="max",
            )
        except ImportError as exc:
            raise OCRError(
                "ocr_dependencies",
                "PaddleOCR inference dependencies could not be imported. Run uv sync --extra ocr.",
            ) from exc
        except Exception as exc:
            diagnostic = str(exc).lower()
            if isinstance(exc, FileNotFoundError) or any(
                word in diagnostic
                for word in (
                    "download",
                    "model source",
                    "connection",
                    "offline",
                    "huggingface",
                )
            ):
                raise OCRError(
                    "ocr_models",
                    "OCR model files are unavailable. Check the model cache and first-use network access.",
                ) from exc
            raise OCRError(
                "ocr_initialization",
                "PaddleOCR could not initialize the local CPU models.",
            ) from exc

    def recognize(
        self, raster: Raster, page: PageClassification, *, auto_orient: bool
    ) -> OCRResult:
        """Extract one page using the tested PaddleOCR predict API."""
        started = perf_counter()
        with self._lock:
            if self._engine is None or (auto_orient and not self._auto_orient):
                self._engine = self._initialize(auto_orient)
                self._auto_orient = auto_orient
            try:
                # PaddleX takes BGR ndarray input and returns a result mapping per image.
                pixels = np.asarray(raster.image.convert("RGB"))[:, :, ::-1].copy()
                answer = next(
                    iter(
                        self._engine.predict(
                            pixels, use_doc_orientation_classify=auto_orient
                        )
                    )
                )
                parsed = parse_paddle_result(answer, raster, page)
            except Exception as exc:
                raise OCRError(
                    "ocr_processing",
                    "The local OCR engine could not process this page.",
                ) from exc
        parsed.seconds = perf_counter() - started
        return parsed


DEFAULT_BACKEND = PaddleBackend()
