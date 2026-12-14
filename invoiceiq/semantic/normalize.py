"""Conservative locale-aware normalization for invoice evidence."""

import re
import unicodedata
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

CODES = frozenset(
    [
        "INR",
        "USD",
        "EUR",
        "GBP",
        "CAD",
        "AUD",
        "NZD",
        "SGD",
        "HKD",
        "JPY",
        "CNY",
        "CHF",
        "AED",
        "SAR",
        "ZAR",
        "BRL",
        "MXN",
        "NOK",
        "SEK",
        "DKK",
        "PLN",
        "KRW",
    ]
)
CODE_PATTERN = r"(?<![A-Za-z])(?:" + "|".join(sorted(CODES)) + r")(?![A-Za-z])"
SYMBOLS = {
    "₹": "INR",
    "€": "EUR",
    "£": "GBP",
    "US$": "USD",
    "CA$": "CAD",
    "C$": "CAD",
    "AU$": "AUD",
    "A$": "AUD",
    "HK$": "HKD",
    "NZ$": "NZD",
}
_AMOUNTS = re.compile(
    r"(?<![\w.])[+\-−]?(?:\d|[OoIl](?=[\d.,]))[\dOoIl]*(?:(?:[.,'’]|[ \u00a0\u202f](?=\d{3}(?:\D|$)))[\dOoIl]+)*(?![\w.])"
)
_CURRENCY_TOKENS = re.compile(r"(?:US|CA|AU|HK|NZ|[AC])\$|[₹€£$¥]|" + CODE_PATTERN)


def clean(text: str) -> str:
    """Normalize whitespace and canonical Unicode without rewriting identifiers."""
    return " ".join(unicodedata.normalize("NFC", text).split())


def currency(text: str) -> tuple[str | None, list[str]]:
    """Determine currency from explicit codes or unambiguous symbols."""
    tokens = _CURRENCY_TOKENS.findall(text)
    choices = {SYMBOLS.get(token, token) for token in tokens if token not in {"$", "¥"}}
    if len(choices) == 1:
        return next(iter(choices)), []
    if choices or tokens:
        return None, ["Currency marks are ambiguous or conflicting."]
    return None, []


def money(
    text: str, currency_code: str | None = None, *, percentage: bool = False
) -> tuple[Decimal | None, list[str]]:
    """Parse an individual amount, with warnings for uncertain separators or OCR repair."""
    token = clean(text).replace("−", "-")
    token = _CURRENCY_TOKENS.sub("", token).strip()
    negative = token.startswith("(") and token.endswith(")")
    if negative:
        token = token[1:-1].strip()
    if percentage:
        token = token.removesuffix("%").strip()
    if re.fullmatch(r"\d{1,3}(?:[ '’]\d{3})+(?:[,.]\d+)?", token):
        token = re.sub(r"[ '’]", "", token)
    token = token.lstrip("+")
    warnings = []
    if (
        re.search(r"[OoIl]", token)
        and re.fullmatch(r"-?[\dOoIl]+[.,][\dOoIl]{1,2}", token)
        and re.search(r"\d", token)
    ):
        token = token.translate(str.maketrans("OoIl", "0011"))
        warnings.append("Possible OCR character repair. Verify against the source.")
    if not re.fullmatch(r"-?\d+(?:[.,]\d+)*", token):
        return None, []
    if "," in token and "." in token:
        decimal_mark = "," if token.rfind(",") > token.rfind(".") else "."
        group_mark = "." if decimal_mark == "," else ","
        integer, fractional = token.rsplit(decimal_mark, 1)
        if decimal_mark in integer or not _grouping(integer, group_mark):
            return None, ["Numeric grouping is unclear."]
        token = integer.replace(group_mark, "") + "." + fractional
    elif "," in token or "." in token:
        mark = "," if "," in token else "."
        parts = token.split(mark)
        if len(parts) > 2:
            if not _grouping(token, mark):
                return None, ["Numeric grouping is unclear."]
            token = "".join(parts)
        elif len(parts[-1]) == 3 and len(parts[0].lstrip("-")) <= 3:
            if currency_code in {"INR", "USD", "GBP", "CAD", "AUD", "JPY"}:
                token = "".join(parts) if mark == "," else ".".join(parts)
            elif currency_code in {"EUR", "BRL"} and mark == ".":
                return None, ["The separator can represent grouping or a decimal."]
            else:
                return None, ["The separator can represent grouping or a decimal."]
        else:
            token = ".".join(parts)
    try:
        value = Decimal(token)
    except InvalidOperation:
        return None, []
    return (-abs(value) if negative else value), warnings


def _grouping(token: str, mark: str) -> bool:
    parts = token.lstrip("-").split(mark)
    if len(parts) == 1:
        return parts[0].isdigit()
    return (
        1 <= len(parts[0]) <= 3
        and len(parts[-1]) == 3
        and (
            all(len(part) == 3 for part in parts[1:-1])
            or all(len(part) == 2 for part in parts[1:-1])
        )
    )


def final_amount(text: str, *, minimum: int = 1) -> str | None:
    """Find the final numeric token, excluding percentages."""
    candidates = [
        match
        for match in _AMOUNTS.finditer(text)
        if not text[match.end() :].lstrip().startswith("%")
    ]
    if len(candidates) < minimum:
        return None
    match = candidates[-1]
    before, after = text[: match.start()].rstrip(), text[match.end() :].lstrip()
    return (
        ("(" if before.endswith("(") and after.startswith(")") else "")
        + match.group()
        + (")" if before.endswith("(") and after.startswith(")") else "")
    )


def invoice_date(text: str, order: str | None = None) -> tuple[date | None, list[str]]:
    """Parse visible dates and leave uncertain day/month order unresolved."""
    value = clean(text)
    value = re.sub(r"\bSept\b", "Sep", value, flags=re.IGNORECASE)
    value = re.sub(r"(?<=\d)(?:st|nd|rd|th)\b", "", value, flags=re.IGNORECASE)
    value = re.sub(r"\s*([./-])\s*", r"\1", value)
    matched = re.fullmatch(r"(\d{1,4})[-/.](\d{1,2})[-/.](\d{2,4})", value)
    if matched:
        first, middle, last = map(int, matched.groups())
        if len(matched[1]) == 4:
            year, month, day = first, middle, last
        elif len(matched[3]) == 4:
            year = last
            if first > 12 or order == "DMY" and middle <= 12:
                day, month = first, middle
            elif middle > 12 or order == "MDY" or first == middle:
                day, month = middle, first
            else:
                return None, ["Day and month order is ambiguous."]
        else:
            return None, ["The century is unclear in this two-digit year."]
        try:
            return date(year, month, day), []
        except ValueError:
            return None, ["Date is outside the valid calendar."]
    value = re.sub(r"(?<=\w)[,./-](?=\s|\w)", " ", value)
    for fmt in ("%d %b %Y", "%d %B %Y", "%b %d %Y", "%B %d %Y"):
        try:
            return datetime.strptime(clean(value), fmt).date(), []
        except ValueError:
            continue
    return None, []


def identifier(text: str) -> str | None:
    """Accept bounded identifiers while preserving their visible punctuation."""
    value = clean(text)
    if not 1 <= len(value) <= 80 or len(value.split()) > 4:
        return None
    if not re.fullmatch(r"[\w][\w .#/-]*", value):
        return None
    if not (
        any(char.isdigit() for char in value) or value.isupper() or len(value) == 1
    ):
        return None
    return value
