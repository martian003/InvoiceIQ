"""Protect spreadsheet cells, paths and exported snapshot data."""

import re
from datetime import date, datetime
from decimal import Decimal
from pathlib import PureWindowsPath
from unicodedata import normalize

from invoiceiq.core.spreadsheet import safe_csv_text

_CONTROL = re.compile(r"[\x00-\x08\x0b-\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
_PRIVATE = re.compile(
    r"address|email|phone|tax_id|bank|iban|swift|routing|account_number|contact|customer|purchase_order|reference|signature|notes?",
    re.IGNORECASE,
)


def safe_name(value: str, fallback: str = "invoiceiq") -> str:
    """Return a bounded portable filename component without directories."""
    base = PureWindowsPath(value).name
    clean = re.sub(r"[^A-Za-z0-9._-]+", "-", normalize("NFKD", base)).strip(".- ")
    if not clean or PureWindowsPath(clean).is_reserved():
        return fallback
    return clean[:90].rstrip(". ")


def excel_text(value: str) -> str:
    """Remove characters that are illegal in spreadsheet XML."""
    return _CONTROL.sub("", value)[:32767]


def csv_text(value: str) -> str:
    """Neutralize spreadsheet formulas even after whitespace or control prefixes."""
    return safe_csv_text(value)


def private_field(name: str) -> bool:
    """Identify private fields when preparing audit and invoice projections."""
    return bool(_PRIVATE.search(name))


def snapshot(invoice, sensitive: bool) -> dict:
    """Keep full evidence only when the user explicitly enables sensitive output."""
    if sensitive:
        return invoice.model_dump(mode="json")

    def fields(values):
        return {
            key: {"value": field.value, "status": field.status}
            for key, field in values.items()
            if not private_field(key) and key not in {"description", "sku"}
        }

    return {
        "fields": fields(invoice.fields),
        "items": [
            {"page": item.page, "fields": fields(item.fields)} for item in invoice.items
        ],
    }


def json_value(value):
    """Represent Decimal and dates losslessly without converting money to floats."""
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    raise TypeError(f"Cannot serialize report value type {type(value).__name__}.")
