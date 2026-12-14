"""Detect item tables from headers, structured cells and aligned text rows."""

import re

from rapidfuzz.fuzz import ratio

from invoiceiq.extraction.models import Box, PageResult, Text

from .aliases import ITEM_ALIASES
from .candidates import evidence, select
from .models import InvoiceField, InvoiceItem
from .normalize import clean, identifier, money

_NUMERIC = {"quantity", "unit_price", "discount", "tax_rate", "tax_amount", "total"}
_STOP = re.compile(
    r"(?i)^(?:sub\s*total|grand total|invoice total|total tax|tax total|amount due|balance due|"
    r"amount paid|invoice discount|shipping|payment|taxable amount|items continue|total(?:\s|$))"
)
_HEADERS = {
    alias.rstrip(".").casefold(): key
    for key, aliases in ITEM_ALIASES.items()
    for alias in aliases
}


def item_columns(row: list[Text | None]) -> dict[int, str]:
    """Match table labels while keeping generic Unit and Rate contextual."""
    found: dict[int, str] = {}
    tokens = [
        clean(cell.raw_text).rstrip(".").casefold() if cell else "" for cell in row
    ]
    explicit_price = any(
        _HEADERS.get(token) == "unit_price" and token not in {"unit", "rate"}
        for token in tokens
    )
    for index, token in enumerate(tokens):
        key = _HEADERS.get(token)
        if token == "unit" and explicit_price:
            key = "unit"
        elif token == "rate" and explicit_price and "tax_rate" not in found.values():
            key = "tax_rate"
        elif key is None and len(token) >= 6:
            score, candidate = max(
                (ratio(token, label), name)
                for label, name in _HEADERS.items()
                if len(label) >= 6
            )
            if score >= 88:
                key = candidate
        if key and key not in found.values():
            found[index] = key
    values = set(found.values())
    if "tax_rate" not in values and "unit_price" in values:
        # A bare Rate next to a distinct price column denotes the percentage.
        for index, cell in enumerate(row):
            if (
                cell
                and clean(cell.raw_text).casefold() == "rate"
                and index not in found
            ):
                found[index] = "tax_rate"
    if "description" not in values or not (
        values & {"quantity", "unit_price", "total"}
    ):
        return {}
    return found if len(found) >= 2 else {}


def _line(
    row: list[Text | None], mapping: dict[int, str], currency: str | None, score: float
) -> InvoiceItem | None:
    fields = {}
    for index, key in mapping.items():
        cell = row[index] if index < len(row) else None
        if cell is None or not clean(cell.raw_text):
            continue
        raw = clean(cell.raw_text)
        if key == "description" and _STOP.match(raw):
            return None
        if key in _NUMERIC:
            value, warnings = money(raw, currency, percentage=key == "tax_rate")
        else:
            value, warnings = (identifier(raw) if key == "sku" else raw), []
        if value is not None or warnings:
            fields[key] = select(
                [
                    evidence(
                        cell,
                        value,
                        score,
                        label=key.replace("_", " "),
                        warnings=warnings,
                    )
                ]
            )
    numeric_count = sum(
        key in fields and fields[key].value is not None for key in _NUMERIC
    )
    has_identifier = any(key in fields for key in ("description", "sku"))
    if not has_identifier or not numeric_count:
        return None
    if "description" in fields and fields["description"].value:
        description = str(fields["description"].value)
        if not any(char.isalpha() for char in description):
            return None
    return InvoiceItem(
        page=next(cell.page for cell in row if cell),
        fields={key: fields.get(key, InvoiceField()) for key in ITEM_ALIASES},
    )


def _columnize(
    row: list[Text], header: list[Text], mapping: dict[int, str], currency: str | None
) -> list[Text | None]:
    if len(row) == len(header) and all(
        key not in _NUMERIC
        or money(row[index].raw_text, currency, percentage=key == "tax_rate")[0]
        is not None
        for index, key in mapping.items()
    ):
        return list(row)
    if not all(cell.box for cell in header):
        return []
    aligned: list[Text | None] = [None for _ in header]
    for atom in row:
        if atom.box is None:
            continue
        center = (atom.box.left + atom.box.right) / 2
        choices = []
        for index, cell in enumerate(header):
            left = cell.box.left - 8
            right = (
                header[index + 1].box.left - 3
                if index + 1 < len(header)
                else cell.box.right + 65
            )
            if left <= center <= right or abs(atom.box.left - cell.box.left) <= 7:
                choices.append(index)
        if len(choices) != 1:
            continue
        index = choices[0]
        if previous := aligned[index]:
            if mapping.get(index) == "description":
                aligned[index] = previous.model_copy(
                    update={
                        "raw_text": previous.raw_text + " " + atom.raw_text,
                        "box": Box.enclosing([previous.box, atom.box]),
                        "confidence": None,
                    }
                )
            else:
                aligned[index] = None
        else:
            aligned[index] = atom
    return aligned


def _continuation(
    item: InvoiceItem, cells: list[Text | None], mapping: dict[int, str]
) -> None:
    if len([cell for cell in cells if cell]) != 1:
        return
    description_column = next(
        (index for index, key in mapping.items() if key == "description"), None
    )
    if description_column is None or description_column >= len(cells):
        return
    continuation = cells[description_column]
    description = item.fields["description"]
    if not continuation or not description.source or _STOP.match(continuation.raw_text):
        return
    before, after = description.source.box, continuation.box
    if (
        not before
        or not after
        or after.top - before.bottom > max(12, before.height * 1.2)
    ):
        return
    raw = description.source.raw + "\n" + continuation.raw_text
    source = description.source.model_copy(
        update={
            "raw": raw,
            "value": clean(raw),
            "box": Box.enclosing([before, after]),
            "ocr_confidence": None,
        }
    )
    item.fields["description"] = select([source])


def page_items(
    page: PageResult,
    rows: list[list[Text]],
    currency: str | None,
    previous_header: list[Text] | None = None,
) -> tuple[list[InvoiceItem], list[Text] | None]:
    """Choose the stronger page reconstruction, avoiding duplicate rows from competing backends."""
    table_items = []
    for table in page.tables:
        candidates = []
        mapping = {}
        for table_row in table.rows:
            cells = table_row.cells
            if new_mapping := item_columns(cells):
                mapping = new_mapping
                continue
            first = next(
                (cell for cell in cells if cell and cell.raw_text.strip()), None
            )
            if not first:
                continue
            if _STOP.match(first.raw_text):
                mapping = {}
            if not mapping:
                continue
            item = _line(
                cells, mapping, currency, 92 if table.strategy == "ruled" else 78
            )
            if item:
                candidates.append(item)
            elif candidates:
                _continuation(candidates[-1], cells, mapping)
        if len(candidates) > len(table_items):
            table_items = candidates

    spatial = []
    header = previous_header
    mapping = item_columns(list(header)) if header else {}
    latest = header
    for row in rows:
        if new_mapping := item_columns(row):
            header, mapping, latest = row, new_mapping, row
            continue
        if _STOP.match(row[0].raw_text):
            header, mapping = None, {}
            continue
        if not mapping or not header:
            continue
        cells = _columnize(row, header, mapping, currency)
        if item := _line(cells, mapping, currency, 87):
            spatial.append(item)
        elif spatial:
            _continuation(spatial[-1], cells, mapping)

    def completeness(items: list[InvoiceItem]) -> tuple[int, int]:
        return len(items), sum(
            field.value is not None for item in items for field in item.fields.values()
        )

    return (
        spatial if completeness(spatial) >= completeness(table_items) else table_items
    ), latest
