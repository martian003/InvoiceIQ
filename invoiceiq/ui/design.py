"""Shared controls, formatters and styles for the light operations workspace."""

from collections.abc import Callable, Collection
from datetime import date, datetime
from decimal import Decimal
from functools import lru_cache, partial
from html import escape
from pathlib import Path

import streamlit as st

from invoiceiq.validation.finance import MINOR_UNITS

MISSING = "—"
COLORS = {
    "blue": "#2563EB",
    "violet": "#7C3AED",
    "emerald": "#059669",
    "amber": "#D97706",
    "red": "#DC2626",
    "slate": "#64748B",
}
_STATUS = {
    "validation_completed": "green",
    "needs_review": "orange",
    "under_review": "blue",
    "ready_for_approval": "violet",
    "approved": "green",
    "rejected": "red",
    "duplicate_confirmed": "violet",
    "processing_failed": "red",
    "completed": "green",
    "extracted": "green",
    "pending": "gray",
    "processing": "blue",
    "partial": "orange",
    "failed": "red",
    "missing": "gray",
    "ambiguous": "orange",
    "low_confidence": "orange",
    "requires_review": "orange",
    "derived": "violet",
    "passed": "green",
    "pass": "green",
    "warning": "orange",
    "attention": "orange",
    "blocked": "red",
    "error": "red",
    "critical": "red",
    "information": "gray",
    "paid": "green",
    "partially_paid": "blue",
    "unpaid": "gray",
    "overdue": "red",
    "credit_balance": "violet",
    "unknown": "gray",
    "unavailable": "gray",
    "archived": "gray",
    "unable_to_evaluate": "gray",
    "not_applicable": "gray",
    "exact_file_duplicate": "red",
    "strong_business_candidate": "orange",
    "possible_duplicate": "orange",
}


@lru_cache(maxsize=1)
def _stylesheet() -> str:
    return Path(__file__).with_suffix(".css").read_text(encoding="utf-8")


def apply_theme() -> None:
    """Load the static workspace stylesheet."""
    st.markdown(f"<style>{_stylesheet()}</style>", unsafe_allow_html=True)


def page_header(title: str, section: str, description: str) -> None:
    """Render a consistent accessible top-level heading."""
    st.markdown(
        f'<div class="iq-kicker">{escape(section)}</div>', unsafe_allow_html=True
    )
    st.title(title)
    st.caption(description)


def section_label(text: str) -> None:
    """Render a compact sidebar section label."""
    st.markdown(f'<div class="iq-section">{escape(text)}</div>', unsafe_allow_html=True)


def section_header(title: str, detail: str | None = None) -> None:
    """Render a native section heading with optional supporting context."""
    st.subheader(title)
    if detail:
        st.caption(detail)


def surface(key: str | None = None):
    """Create a bordered workspace panel."""
    return st.container(border=True, key=key)


def empty_state(title: str, detail: str) -> None:
    """Give empty workspaces a readable description and next step."""
    st.info(f"**{title}**\n\n{detail}")


def _save_preference(key: str, widget_key: str) -> None:
    st.session_state.setdefault("ui_preferences", {})[key] = st.session_state[
        widget_key
    ]


def remember(key: str, options: Collection | None = None) -> dict:
    """Retain selected controls while Streamlit removes inactive page widgets."""
    widget = f"ui_pref_{key}"
    saved = st.session_state.get("ui_preferences", {})
    if widget not in st.session_state and key in saved:
        value = saved[key]
        if isinstance(value, list) and options is not None:
            value = [option for option in value if option in options]
        if options is None or isinstance(value, list) or value in options:
            st.session_state[widget] = value
    return {"key": widget, "on_change": partial(_save_preference, key, widget)}


def status_label(status: object) -> str:
    """Label machine states with consistent readable text."""
    if status is None:
        return MISSING
    acronyms = {"ocr": "OCR", "pdf": "PDF", "gst": "GST"}
    words = str(status).replace("_", " ").split()
    return " ".join(acronyms.get(word.casefold(), word.title()) for word in words)


def status_color(status: object) -> str:
    """Return the shared semantic badge color for a state."""
    return _STATUS.get(str(status), "blue")


def status_badge(status: str) -> str:
    """Format a status for native Markdown tables and labels."""
    return f":{status_color(status)}-badge[{status_label(status)}]"


def format_badge(file_format: str) -> str:
    """Display a short document type label without exposing a machine enum."""
    color = {"pdf": "blue", "png": "violet", "jpeg": "gray"}.get(file_format, "gray")
    return f":{color}-badge[{file_format.upper()}]"


def format_amount(
    value: Decimal | None, code: str | None = None, *, display_precision: bool = False
) -> str:
    """Display base-ten amounts with grouping, optionally rounding a UI summary."""
    if value is None:
        return MISSING
    minimum = MINOR_UNITS.get(code, 2) if code else 0
    precision = (
        minimum if display_precision else max(minimum, -value.as_tuple().exponent)
    )
    result = f"{value:,.{precision}f}"
    return f"{result} {code}" if code else result


def format_date(value: date | str | None) -> str:
    """Format known dates consistently, retaining unclear source text."""
    if value is None:
        return MISSING
    if isinstance(value, date):
        return f"{value.day:02} {value:%b %Y}"
    try:
        return format_date(date.fromisoformat(value))
    except ValueError:
        return value


def format_time(value: datetime | None) -> str:
    """Render a compact UTC event label."""
    return f"{format_date(value)} · {value:%H:%M} UTC" if value else MISSING


def metrics(values: dict) -> None:
    """Render a compact operational count or monetary summary row."""
    for column, (label, value) in zip(
        st.columns(len(values), gap="small"), values.items(), strict=True
    ):
        column.metric(label, value, border=True)


def prepared_download(
    label: str,
    data: bytes | str | Callable,
    filename: str,
    mime: str,
    *,
    key: str | None = None,
) -> None:
    """Render an existing output without rerunning the working page on download."""
    st.download_button(label, data, filename, mime, key=key, on_click="ignore")
