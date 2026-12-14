"""Resolve invoice fields from extracted document evidence without template identifiers."""

import re
from collections import defaultdict
from collections.abc import Iterable, Iterator
from time import perf_counter

from invoiceiq.extraction.models import DEFAULT_SETTINGS, DocumentResult, Line, Settings
from invoiceiq.extraction.service import process_batch, process_document

from .aliases import FIELD_ALIASES
from .candidates import Match, evidence, match_label, rows_for, select
from .items import item_columns, page_items
from .models import Evidence, InvoiceData, InvoiceResult
from .normalize import (
    CODE_PATTERN,
    clean,
    currency,
    final_amount,
    identifier,
    invoice_date,
    money,
)
from .parties import party_candidates

_PARTIES = (
    "vendor_name",
    "vendor_address",
    "vendor_tax_id",
    "vendor_email",
    "vendor_phone",
    "customer_name",
    "customer_address",
    "customer_tax_id",
    "billing_address",
    "shipping_address",
)
_MONEY = {
    "subtotal",
    "discount",
    "shipping",
    "additional_charges",
    "total_tax",
    "cgst",
    "sgst",
    "igst",
    "vat",
    "gst",
    "grand_total",
    "amount_paid",
    "amount_due",
}
_ATOM_FIELDS = {"cgst", "sgst", "igst", "gst", "vat"}
_TERMS = re.compile(
    r"(?i)\b(?:net\s*\d{1,3}(?:\s*days)?|due\s+on\s+receipt|payable\s+on\s+receipt|"
    r"within\s+\d{1,3}\s+days|\d{1,3}\s+days)\b"
)
_METHOD = re.compile(
    r"(?i)\b(?:bank transfer|wire transfer|direct debit|credit card|debit card|card|cash|cheque|check|UPI|ACH)\b"
)
_TITLE = re.compile(
    r"(?i)^(?:(?:[\w-]+\s+){0,4}(?:invoice|receipt|credit note|debit note))$"
)
_LOCALE = {
    "united kingdom": "DMY",
    "india": "DMY",
    "ireland": "DMY",
    "australia": "DMY",
    "new zealand": "DMY",
    "united states": "MDY",
    "usa": "MDY",
}
_COUNTRY = re.compile(r"(?i)(?:^|[,\s])(" + "|".join(_LOCALE) + r")$")


def _value(field: str, raw: str, code: str | None, order: str | None):
    if field in _MONEY:
        if field in _ATOM_FIELDS and "%" in raw and raw.rstrip().endswith("%"):
            return None, []
        value, warnings = money(raw, code)
        if value is None and not warnings and field in _ATOM_FIELDS:
            base_context = re.split(r"\bon\b", raw, maxsplit=1, flags=re.IGNORECASE)
            tail = final_amount(
                base_context[-1], minimum=2 if len(base_context) > 1 else 1
            )
            if tail and (
                "%" in raw or re.search(r"\b(?:on|amount)\b", raw, re.IGNORECASE)
            ):
                return money(tail, code)
        return value, warnings
    if field in {"invoice_date", "due_date"}:
        return invoice_date(raw, order)
    if field in {"payment_terms", "payment_method"}:
        value = clean(raw)
        return (value if value and len(value) <= 100 else None), []
    return identifier(raw), []


def _nearby(
    rows: list[list[Line]],
    index: int,
    column: int,
    match: Match,
    aliases: dict[str, tuple[str, ...]],
) -> list[tuple[Line, str, int]]:
    anchor = rows[index][column]
    if match.rest:
        return [(anchor, match.rest, 94)]
    values = []
    if column + 1 < len(rows[index]):
        neighbor = rows[index][column + 1]
        if not match_label(neighbor.raw_text, aliases, fuzzy=False) and (
            not anchor.box
            or not neighbor.box
            or (match.key in _MONEY and len(rows[index]) == 2)
            or neighbor.box.left - anchor.box.right < 225
        ):
            values.append((neighbor, neighbor.raw_text, 88))
    if index + 1 < len(rows) and match.alias not in {
        "total",
        "tax",
        "discount",
        "shipping",
    }:
        for neighbor in rows[index + 1]:
            if match_label(neighbor.raw_text, aliases, fuzzy=False):
                continue
            if anchor.box and neighbor.box:
                gap = neighbor.box.top - anchor.box.bottom
                horizontal = abs(neighbor.box.left - anchor.box.left)
                if -4 <= gap <= max(22, anchor.box.height * 2.1) and horizontal <= 25:
                    values.append(
                        (neighbor, neighbor.raw_text, 79 - round(horizontal / 5))
                    )
            elif len(rows[index + 1]) == 1 and column == 0:
                values.append((neighbor, neighbor.raw_text, 68))
    return values


def _currency_candidates(
    pages: list[tuple], aliases: dict[str, tuple[str, ...]]
) -> list[Evidence]:
    found = []
    for _, rows in pages:
        for row in rows:
            for line in row:
                text = clean(line.raw_text)
                label = match_label(
                    text, {"currency": aliases.get("currency", ())}, fuzzy=False
                )
                match = re.search(CODE_PATTERN, text)
                symbol = re.search(r"[₹€£$¥]", text)
                if label and not label.rest:
                    column = row.index(line)
                    raw = row[column + 1].raw_text if column + 1 < len(row) else ""
                    source = row[column + 1] if column + 1 < len(row) else line
                else:
                    raw, source = (label.rest if label else text), line
                if (
                    not label
                    and not symbol
                    and not (
                        match
                        and (
                            text == match.group()
                            or re.search(r"\d|[/|]|currency", text, re.IGNORECASE)
                        )
                    )
                ):
                    continue
                code, warnings = currency(raw.upper() if label else raw)
                if code or warnings:
                    found.append(
                        evidence(
                            source,
                            code,
                            99 if label else 94 if match else 85,
                            raw=raw,
                            label=label.alias if label else "currency mark",
                            warnings=warnings,
                        )
                    )
    explicit = [candidate for candidate in found if candidate.value is not None]
    return explicit or found


def _date_order(pages: list[tuple]) -> str | None:
    orders = set()
    for _, rows in pages:
        for row in rows:
            for line in row:
                if matched := _COUNTRY.search(clean(line.raw_text)):
                    orders.add(_LOCALE[matched[1].casefold()])
    return next(iter(orders)) if len(orders) == 1 else None


def _match_fields(
    pages: list[tuple],
    aliases: dict[str, tuple[str, ...]],
    code: str | None,
    order: str | None,
    candidates: dict[str, list[Evidence]],
) -> None:
    for page, rows in pages:
        for index, row in enumerate(rows):
            if len(item_columns(row)) >= 3:
                continue
            for column, line in enumerate(row):
                text = clean(line.raw_text)
                match = match_label(text, aliases)
                if match and match.key != "currency":
                    for source, raw, score in _nearby(
                        rows, index, column, match, aliases
                    ):
                        if match.alias in {"no.", "date", "order"} and index > 15:
                            continue
                        if (
                            match.key in _ATOM_FIELDS
                            and match.rest
                            and source is line
                            and "%" in raw
                            and column + 1 < len(row)
                        ):
                            next_value = row[column + 1]
                            if money(next_value.raw_text, code)[0] is not None:
                                source = next_value
                                raw = source.raw_text
                        value, warnings = _value(match.key, raw, code, order)
                        if value is None and not warnings:
                            continue
                        weak = (
                            9
                            if match.alias in {"no.", "date", "total", "order", "due"}
                            else 0
                        )
                        candidates[match.key].append(
                            evidence(
                                source,
                                value,
                                score * match.strength - weak,
                                raw=raw,
                                label=match.alias,
                                warnings=warnings,
                            )
                        )
                if (
                    index < 4
                    and _TITLE.fullmatch(text)
                    and page.classification.number == 1
                ):
                    candidates["invoice_type"].append(
                        evidence(line, text, 90, label="document heading")
                    )
                if terms := _TERMS.search(text):
                    candidates["payment_terms"].append(
                        evidence(line, terms.group(), 83, raw=terms.group())
                    )
                if payment := _METHOD.search(text):
                    prefix = text[: payment.start()]
                    if (
                        match
                        and match.key == "payment_method"
                        or _TERMS.search(prefix)
                        or "payment" in prefix.casefold()
                    ):
                        candidates["payment_method"].append(
                            evidence(line, payment.group(), 84, raw=payment.group())
                        )


def extract_invoice(
    document: DocumentResult, *, aliases: dict[str, tuple[str, ...]] | None = None
) -> InvoiceData:
    """Extract invoice fields and line items using only Phase 2 results and alias configuration."""
    started = perf_counter()
    registry = {**FIELD_ALIASES, **(aliases or {})}
    page_rows = [(page, rows_for(page)) for page in document.pages]
    candidates = defaultdict(list)
    candidates["currency"] = _currency_candidates(page_rows, registry)
    selected_currency = select(candidates["currency"])
    code = selected_currency.value if isinstance(selected_currency.value, str) else None
    _match_fields(page_rows, registry, code, _date_order(page_rows), candidates)
    items = []
    header = None
    for page, rows in page_rows:
        for key, values in party_candidates(rows, page.classification.width).items():
            candidates[key].extend(values)
        page_values, header = page_items(page, rows, code, header)
        items.extend(page_values)
    fields = {
        key: select(candidates[key]) for key in (*registry, "invoice_type", *_PARTIES)
    }
    warnings = []
    if document.errors or any(page.errors for page in document.pages):
        warnings.append(
            "Some document content was unavailable. Review the document processing diagnostics."
        )
    if document.pages and not items:
        warnings.append(
            "No line-item rows could be identified from available table evidence."
        )
    if not page_rows or not any(rows for _, rows in page_rows):
        warnings.append("No document text was available for invoice extraction.")
    return InvoiceData(
        fields=fields, items=items, warnings=warnings, seconds=perf_counter() - started
    )


def process_invoice(
    filename: str, content: bytes, settings: Settings = DEFAULT_SETTINGS
) -> InvoiceResult:
    """Run document processing and semantic extraction for a single invoice."""
    document = process_document(filename, content, settings)
    return InvoiceResult(document=document, invoice=extract_invoice(document))


def process_invoices(
    documents: Iterable[tuple[str, bytes]], settings: Settings = DEFAULT_SETTINGS
) -> Iterator[InvoiceResult]:
    """Stream structured results through the existing bounded document batch."""
    for document in process_batch(documents, settings):
        yield InvoiceResult(document=document, invoice=extract_invoice(document))
