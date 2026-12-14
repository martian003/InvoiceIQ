"""Native PDF text and pdfplumber table extraction."""

from collections import defaultdict
from math import atan2, degrees

import pdfplumber
import pymupdf

from invoiceiq.extraction.classify import display_box
from invoiceiq.extraction.models import (
    Box,
    Cell,
    Line,
    Method,
    Row,
    Table,
    Word,
    normalize_text,
)


def pdf_lines(page: pymupdf.Page) -> list[Line]:
    """Extract native text, assigning words and font evidence to source lines."""
    words = defaultdict(list)
    for x0, y0, x1, y1, raw, block, line, _ in page.get_text("words"):
        words[block, line].append(
            Word(
                page=page.number + 1,
                method=Method.DIGITAL,
                box=display_box(page, (x0, y0, x1, y1)),
                raw_text=raw,
                normalized_text=normalize_text(raw),
            )
        )
    flags = pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES
    result = []
    for block in page.get_text("dict", flags=flags)["blocks"]:
        if block["type"] != 0:
            continue
        for index, line in enumerate(block["lines"]):
            spans = line["spans"]
            raw = "".join(span["text"] for span in spans)
            if raw.strip():
                dx, dy = line["dir"]
                angle = degrees(atan2(dy, dx)) + page.rotation
                result.append(
                    Line(
                        page=page.number + 1,
                        method=Method.DIGITAL,
                        box=display_box(page, line["bbox"]),
                        raw_text=raw,
                        normalized_text=normalize_text(raw),
                        order=len(result),
                        orientation_degrees=round(angle / 90) * 90 % 360,
                        font_names=list(dict.fromkeys(span["font"] for span in spans)),
                        font_sizes=list(
                            dict.fromkeys(round(span["size"], 2) for span in spans)
                        ),
                        words=words[block["number"], index],
                    )
                )
    return result


def _box(page: pdfplumber.page.Page, value: tuple) -> Box:
    left, top, right, bottom = value
    page_left, page_top = page.bbox[:2]
    return Box(
        left=left - page_left,
        top=top - page_top,
        right=right - page_left,
        bottom=bottom - page_top,
    )


def pdf_tables(page: pdfplumber.page.Page, number: int) -> list[Table]:
    """Find ruled tables and plausible whitespace-aligned candidates."""
    detected = []
    for strategy in ("lines", "text"):
        settings = {"vertical_strategy": strategy, "horizontal_strategy": strategy}
        for table in page.find_tables(settings):
            box = _box(page, table.bbox)
            if any(
                box.intersection(other.box) >= 0.65 * min(box.area, other.box.area)
                for other in detected
            ):
                continue
            rows = []
            for row, values in zip(table.rows, table.extract(), strict=True):
                cells = [
                    Cell(
                        page=number,
                        method=Method.DIGITAL,
                        column=column,
                        box=_box(page, cell),
                        raw_text=value or "",
                        normalized_text=normalize_text(value or ""),
                    )
                    if cell
                    else None
                    for column, (cell, value) in enumerate(
                        zip(row.cells, values, strict=True)
                    )
                ]
                used = [cell for cell in cells if cell and cell.normalized_text]
                if used:
                    rows.append(
                        Row(
                            page=number,
                            method=Method.DIGITAL,
                            box=_box(page, row.bbox),
                            cells=cells,
                        )
                    )
            minimum = 2 if strategy == "lines" else 3
            if len(rows) < minimum or max(len(row.cells) for row in rows) < minimum:
                continue
            if (
                strategy == "text"
                and sum(
                    sum(bool(cell and cell.normalized_text) for cell in row.cells) >= 3
                    for row in rows
                )
                < 3
            ):
                continue
            detected.append(
                Table(
                    page=number,
                    method=Method.DIGITAL,
                    box=box,
                    strategy="ruled" if strategy == "lines" else "whitespace_candidate",
                    rows=rows,
                )
            )
    return detected
