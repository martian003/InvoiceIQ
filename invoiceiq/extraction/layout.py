"""Heuristic rows, blocks and candidate tables from source text geometry."""

import re
from collections import Counter
from collections.abc import Callable
from statistics import median

from invoiceiq.extraction.models import (
    Block,
    Box,
    Cell,
    Line,
    Method,
    Row,
    Table,
    normalize_text,
)

Position = Callable[[Line], Box | None]
_NUMBER = re.compile(r"^[+()\-]?\d[\d,.]*[%)]?$")


def native_reading_frame(
    lines: list[Line], width: float, height: float
) -> tuple[Position, float]:
    """Read dominant rotated native text upright while preserving its display boxes."""
    orientations: Counter[int] = Counter()
    for line in lines:
        if line.orientation_degrees is not None:
            orientations[line.orientation_degrees] += len(line.normalized_text)
    if not orientations:
        return lambda line: line.box, height
    angle, weight = orientations.most_common(1)[0]
    if angle == 0 or weight < 0.6 * orientations.total():
        return lambda line: line.box, height

    def upright(line: Line) -> Box | None:
        box = line.box
        if box is None:
            return None
        if angle == 90:
            return Box(
                left=box.top,
                right=box.bottom,
                top=width - box.right,
                bottom=width - box.left,
            )
        if angle == 270:
            return Box(
                left=height - box.bottom,
                right=height - box.top,
                top=box.left,
                bottom=box.right,
            )
        return Box(
            left=width - box.right,
            right=width - box.left,
            top=height - box.bottom,
            bottom=height - box.top,
        )

    return upright, width if angle in {90, 270} else height


def geometric_rows(
    lines: list[Line], position: Position = lambda line: line.box
) -> list[list[Line]]:
    """Group nearby horizontal fragments while retaining wide spatial gaps."""
    boxes = {id(line): position(line) for line in lines}
    available = [line for line in lines if boxes[id(line)] is not None]
    available.sort(key=lambda line: (boxes[id(line)].top, boxes[id(line)].left))
    rows: list[list[Line]] = []
    anchors: list[Box] = []
    for line in available:
        box = boxes[id(line)]
        center = (box.top + box.bottom) / 2
        candidates = [
            i
            for i in range(max(0, len(anchors) - 4), len(anchors))
            if abs(center - (anchors[i].top + anchors[i].bottom) / 2)
            <= max(2, min(box.height, anchors[i].height) * 0.44)
        ]
        if candidates:
            rows[candidates[-1]].append(line)
        else:
            anchors.append(box)
            rows.append([line])
    for row in rows:
        row.sort(key=lambda line: boxes[id(line)].left)
    rows.extend([line] for line in lines if boxes[id(line)] is None)
    return rows


def build_blocks(
    lines: list[Line], height: float, position: Position = lambda line: line.box
) -> tuple[list[Block], str]:
    """Produce approximate row-major reading order and nearby line groups."""
    rows = geometric_rows(lines, position)
    chunks: list[tuple[str, list[list[Line]]]] = []
    previous_bottom = None
    previous_method = None
    counter = 0
    for row in rows:
        boxes = [box for line in row if (box := position(line)) is not None]
        top = min((box.top for box in boxes), default=height / 2)
        bottom = max((box.bottom for box in boxes), default=top)
        kind = (
            "header_candidate"
            if top < height * 0.16
            else "footer_candidate"
            if top > height * 0.88
            else "body"
        )
        method = (
            row[0].method
            if all(line.method == row[0].method for line in row)
            else Method.HYBRID
        )
        if (
            not chunks
            or chunks[-1][0] != kind
            or previous_method != method
            or previous_bottom is None
            or top - previous_bottom > max(height * 0.014, (bottom - top) * 0.85)
        ):
            chunks.append((kind, []))
        chunks[-1][1].append(row)
        previous_bottom = bottom
        previous_method = method
        for line in row:
            line.order = counter
            counter += 1
    blocks = []
    for order, (kind, chunk) in enumerate(chunks):
        group = [line for row in chunk for line in row]
        boxes = [line.box for line in group if line.box is not None]
        method = (
            group[0].method
            if all(line.method == group[0].method for line in group)
            else Method.HYBRID
        )
        raw = "\n".join(" ".join(line.raw_text for line in row) for row in chunk)
        blocks.append(
            Block(
                page=group[0].page,
                method=method,
                kind=kind,
                order=order,
                raw_text=raw,
                normalized_text=normalize_text(raw),
                box=Box.enclosing(boxes) if boxes else None,
                lines=group,
            )
        )
    return blocks, "\n".join(block.raw_text for block in blocks)


def ocr_table_candidates(lines: list[Line], position: Position) -> list[Table]:
    """Group repeated aligned OCR rows conservatively, preserving cell bounds."""
    rows = geometric_rows(lines, position)
    groups: list[list[list[Line]]] = []
    active: list[list[Line]] = []
    for row in rows:
        if len(row) < 3 or not all(position(line) for line in row):
            if active:
                groups.append(active)
            active = []
            continue
        if active:
            first = active[0]
            last_y = position(active[-1][0]).bottom
            tolerance = median(position(line).height for line in row) * 2
            aligned = len(row) == len(first) and all(
                min(
                    abs(position(a).left - position(b).left),
                    abs(position(a).right - position(b).right),
                )
                <= tolerance
                for a, b in zip(row, first, strict=True)
            )
            if not aligned or position(row[0]).top - last_y > tolerance * 2:
                groups.append(active)
                active = []
        active.append(row)
    if active:
        groups.append(active)
    tables = []
    for group in groups:
        if (
            len(group) < 3
            or sum(
                any(_NUMBER.fullmatch(line.normalized_text) for line in row)
                for row in group
            )
            < 2
        ):
            continue
        table_rows = []
        for row in group:
            cells = [Cell(**line.model_dump(), column=i) for i, line in enumerate(row)]
            table_rows.append(
                Row(
                    page=row[0].page,
                    method=Method.OCR,
                    box=Box.enclosing([cell.box for cell in cells]),
                    cells=cells,
                )
            )
        tables.append(
            Table(
                page=group[0][0].page,
                method=Method.OCR,
                strategy="aligned_text_candidate",
                box=Box.enclosing([row.box for row in table_rows]),
                rows=table_rows,
            )
        )
    return tables
