"""Shared safety policy for text leaving the application in CSV files."""

import re
from unicodedata import normalize

_CONTROL = re.compile(r"[\x00-\x08\x0b-\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def safe_csv_text(value: str) -> str:
    """Neutralize formula-like text without modifying numeric objects."""
    text = _CONTROL.sub("", value)
    stripped = re.sub(r"^[\s\ufeff\u200b]+", "", normalize("NFKC", text))
    if stripped.startswith(("=", "+", "-", "@")) or text.startswith(("\t", "\r", "\n")):
        return "'" + text
    return text


def safe_csv_value(value: object) -> object:
    """Keep native numerics numeric and serialize missing values as empty cells."""
    if isinstance(value, str):
        return safe_csv_text(value)
    return "" if value is None else value
