"""Label matching, geometric evidence and deterministic candidate selection."""

import re
from dataclasses import dataclass
from functools import lru_cache

from rapidfuzz.fuzz import ratio

from invoiceiq.extraction.layout import geometric_rows, native_reading_frame
from invoiceiq.extraction.models import Line, PageResult, Text

from .models import Evidence, FieldStatus, InvoiceField, Value
from .normalize import clean


@dataclass(frozen=True)
class Match:
    """An alias match with remaining inline text and matching strength."""

    key: str
    alias: str
    rest: str
    strength: float


@lru_cache(maxsize=512)
def _pattern(alias: str) -> re.Pattern:
    literal = re.escape(alias).replace(r"\ ", r"\s+")
    return re.compile(r"^" + literal + r"(?![\w])\s*[:#–—-]?\s*(.*)$", re.IGNORECASE)


def match_label(
    text: str, aliases: dict[str, tuple[str, ...]], *, fuzzy: bool = True
) -> Match | None:
    """Match a leading label, preferring the longest exact match."""
    value = clean(text)
    pairs = sorted(
        ((key, alias) for key, names in aliases.items() for alias in names),
        key=lambda pair: len(pair[1]),
        reverse=True,
    )
    for key, alias in pairs:
        if matched := _pattern(alias).match(value):
            return Match(key, alias, matched[1].strip(), 1.0)
    if not fuzzy or not value:
        return None
    best = None
    for key, alias in pairs:
        if len(alias) < 7:
            continue
        tokens = value.split(maxsplit=len(alias.split()))
        prefix = " ".join(tokens[: len(alias.split())]).rstrip(":").casefold()
        score = ratio(prefix, alias.casefold()) / 100
        if score >= 0.86 and (best is None or score > best.strength):
            rest = tokens[-1] if len(tokens) > len(alias.split()) else ""
            best = Match(key, alias, rest, score)
    return best


def rows_for(page: PageResult) -> list[list[Line]]:
    """Build reading rows in the native display orientation where available."""
    lines = [
        line for block in page.blocks for line in block.lines if line.raw_text.strip()
    ]
    if page.source_to_ocr and all(line.orientation_degrees is None for line in lines):
        matrix = page.source_to_ocr

        def prepared_position(line: Line):
            box = line.box
            if box is None:
                return None
            points = line.polygon or [
                (box.left, box.top),
                (box.right, box.top),
                (box.right, box.bottom),
                (box.left, box.bottom),
            ]
            x = [matrix[0][0] * a + matrix[0][1] * b + matrix[0][2] for a, b in points]
            y = [matrix[1][0] * a + matrix[1][1] * b + matrix[1][2] for a, b in points]
            return box.model_copy(
                update={
                    "left": min(x),
                    "top": min(y),
                    "right": max(x),
                    "bottom": max(y),
                }
            )

        return geometric_rows(lines, prepared_position)
    position, _ = native_reading_frame(
        lines, page.classification.width, page.classification.height
    )
    return geometric_rows(lines, position)


def evidence(
    source: Text,
    value: Value | None,
    score: float,
    *,
    raw: str | None = None,
    label: str | None = None,
    warnings: list[str] | None = None,
) -> Evidence:
    """Attach available source information and bounded heuristic evidence strength."""
    confidence = source.confidence.recognition if source.confidence else None
    penalty = (1 - confidence) * 12 if confidence is not None else 0
    return Evidence(
        raw=source.raw_text if raw is None else raw,
        source_text=source.raw_text,
        value=value,
        page=source.page,
        box=source.box,
        method=source.method,
        label=label,
        ocr_confidence=confidence,
        score=round(max(0, min(100, score - penalty)), 2),
        warnings=warnings or [],
    )


def select(candidates: list[Evidence]) -> InvoiceField:
    """Rank candidates, retain conflicts and leave close competing values unresolved."""
    if not candidates:
        return InvoiceField()
    unique = {}
    for candidate in sorted(candidates, key=lambda entry: (-entry.score, entry.page)):
        value = candidate.value
        key = (
            type(value),
            clean(value).casefold() if isinstance(value, str) else value,
            candidate.raw if value is None else None,
        )
        unique.setdefault(key, candidate)
    first, *others = unique.values()
    warnings = list(first.warnings)
    if first.value is None:
        status = (
            FieldStatus.AMBIGUOUS
            if any(
                "ambiguous" in w.lower()
                or "unclear" in w.lower()
                or "separator" in w.lower()
                or "conflicting" in w.lower()
                for w in warnings
            )
            else FieldStatus.REQUIRES_REVIEW
        )
    elif others and others[0].value is not None and first.score - others[0].score <= 6:
        status = FieldStatus.AMBIGUOUS
        warnings.append("Multiple different values have similar evidence.")
    elif first.warnings:
        status = FieldStatus.REQUIRES_REVIEW
    elif (
        first.score < 65
        or first.ocr_confidence is not None
        and first.ocr_confidence < 0.55
    ):
        status = FieldStatus.LOW_CONFIDENCE
    else:
        status = FieldStatus.EXTRACTED
    value = None if status == FieldStatus.AMBIGUOUS else first.value
    return InvoiceField(
        value=value,
        status=status,
        source=first,
        alternatives=others[:6],
        warnings=warnings,
    )
