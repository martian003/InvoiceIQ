"""Route pages by the density and quality of selectable text and raster artwork."""

from collections.abc import Iterable
from io import BytesIO

import pymupdf
from PIL import Image, ImageOps

from invoiceiq.core.exceptions import DocumentError
from invoiceiq.extraction.models import (
    Box,
    Classification,
    DocumentType,
    Issue,
    Method,
    PageClassification,
    PageType,
)
from invoiceiq.ingestion.documents import inspect_document


def display_box(page: pymupdf.Page, bbox: Iterable[float]) -> Box:
    """Map an unrotated PDF rectangle to displayed PDF points."""
    rect = pymupdf.Rect(bbox) * page.rotation_matrix
    return Box(left=rect.x0, top=rect.y0, right=rect.x1, bottom=rect.y1)


def _coverage(rectangles: list, width: float, height: float) -> float:
    # Count occupied cells once, even for overlapping images or text blocks.
    divisions = 32
    occupied = set()
    for x0, y0, x1, y1 in rectangles:
        left, right = max(0, x0 / width), min(1, x1 / width)
        top, bottom = max(0, y0 / height), min(1, y1 / height)
        if left >= right or top >= bottom:
            continue
        for y in range(
            int(top * divisions), min(divisions, int(bottom * divisions) + 1)
        ):
            for x in range(
                int(left * divisions), min(divisions, int(right * divisions) + 1)
            ):
                occupied.add((x, y))
    return len(occupied) / divisions**2


def classify_pdf_page(page: pymupdf.Page) -> PageClassification:
    """Measure text usability, distribution and image coverage for one page."""
    rect = page.rect
    number = page.number + 1
    blocks = [block for block in page.get_text("blocks") if block[6] == 0]
    raw = "".join(block[4] for block in blocks)
    meaningful = sum(char.isalnum() for char in raw)
    visible = sum(not char.isspace() for char in raw)
    broken = sum(char in "\ufffd\x00" or "\ue000" <= char <= "\uf8ff" for char in raw)
    words = sum(any(char.isalnum() for char in token) for token in raw.split())
    text_boxes = [
        tuple(display_box(page, block[:4]).model_dump().values()) for block in blocks
    ]
    image_boxes = [
        tuple(display_box(page, image["bbox"]).model_dump().values())
        for image in page.get_image_info()
    ]
    text_coverage = _coverage(text_boxes, rect.width, rect.height)
    image_coverage = _coverage(image_boxes, rect.width, rect.height)
    unusable = visible > 0 and (broken / visible > 0.10 or meaningful / visible < 0.35)
    substantial = (
        meaningful >= 24
        and words >= 4
        and not unusable
        and (len(blocks) >= 2 or text_coverage >= 0.015)
    )
    warnings = []
    if unusable:
        warnings.append(
            Issue(
                code="unusable_text_layer",
                page=number,
                message="The selectable layer contains little usable text.",
            )
        )
    if image_coverage >= 0.30:
        if substantial:
            kind, strategy, reason = (
                PageType.HYBRID,
                Method.HYBRID,
                "Substantial raster artwork and selectable text.",
            )
        else:
            kind, strategy, reason = (
                PageType.SCANNED,
                Method.OCR,
                "Raster-dominant page with little usable selectable text.",
            )
    elif unusable or (not meaningful and image_boxes):
        kind, strategy, reason = (
            PageType.SCANNED,
            Method.OCR,
            "Content needs raster recognition.",
        )
    elif meaningful:
        kind, strategy, reason = (
            PageType.DIGITAL,
            Method.DIGITAL,
            "Usable selectable text and limited raster artwork.",
        )
    elif not page.get_drawings():
        kind, strategy, reason = (
            PageType.EMPTY,
            Method.NONE,
            "No selectable text, raster artwork or vector marks.",
        )
        warnings.append(
            Issue(code="empty_page", page=number, message="This page appears empty.")
        )
    else:
        kind, strategy, reason = (
            PageType.UNKNOWN,
            Method.OCR,
            "Vector marks could contain outlined text.",
        )
    return PageClassification(
        number=number,
        type=kind,
        strategy=strategy,
        reason=reason,
        width=rect.width,
        height=rect.height,
        unit="pt",
        rotation=page.rotation,
        meaningful_chars=meaningful,
        text_chars=visible,
        text_coverage=text_coverage,
        image_coverage=image_coverage,
        text_blocks=len(blocks),
        warnings=warnings,
    )


def classify_open_pdf(pdf: pymupdf.Document) -> Classification:
    """Classify validated PDF pages, retaining a fallback for unreadable pages."""
    pages = []
    for page in pdf:
        try:
            pages.append(classify_pdf_page(page))
        except (RuntimeError, ValueError, OverflowError):
            pages.append(
                PageClassification(
                    number=page.number + 1,
                    type=PageType.UNKNOWN,
                    strategy=Method.OCR,
                    reason="Page inspection failed. Attempt raster recognition.",
                    width=page.rect.width,
                    height=page.rect.height,
                    unit="pt",
                    warnings=[
                        Issue(
                            code="classification_failed",
                            page=page.number + 1,
                            message="Unable to inspect the page content.",
                        )
                    ],
                )
            )
    kinds = {page.type for page in pages} - {PageType.EMPTY}
    if PageType.HYBRID in kinds or (PageType.DIGITAL in kinds and len(kinds) > 1):
        kind = DocumentType.HYBRID
    elif kinds & {PageType.SCANNED, PageType.UNKNOWN}:
        kind = DocumentType.SCANNED
    else:
        kind = DocumentType.DIGITAL
    return Classification(type=kind, pages=pages)


def classify_image(content: bytes, file_format: str) -> Classification:
    """Classify a validated image in its EXIF-oriented display coordinates."""
    with Image.open(BytesIO(content)) as image:
        width, height = ImageOps.exif_transpose(image).size
    return Classification(
        type=DocumentType(file_format),
        pages=[
            PageClassification(
                number=1,
                type=PageType.IMAGE,
                strategy=Method.OCR,
                reason="Single-frame raster image.",
                width=width,
                height=height,
                unit="px",
                image_coverage=1,
            ),
        ],
    )


def classify_document(filename: str, content: bytes) -> Classification:
    """Validate and classify a document without loading OCR."""
    try:
        metadata = inspect_document(filename, content)
        if metadata.format != "pdf":
            return classify_image(content, metadata.format)
        with pymupdf.open(stream=content, filetype="pdf") as pdf:
            return classify_open_pdf(pdf)
    except DocumentError as exc:
        return Classification(
            type=DocumentType.INVALID,
            errors=[
                Issue(code="invalid_document", message=str(exc)),
            ],
        )
