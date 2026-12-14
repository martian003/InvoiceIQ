"""Bounded source preview reuse within the current private Streamlit session."""

from collections import OrderedDict

import streamlit as st

from invoiceiq.core.models import DocumentMetadata
from invoiceiq.ingestion.documents import render_preview


def session_preview(metadata: DocumentMetadata, content: bytes, page: int = 1) -> bytes:
    """Render once per file and page, retaining only a small private LRU."""
    cache = st.session_state.setdefault("source_previews", OrderedDict())
    key = (metadata.sha256, page)
    if key not in cache:
        cache[key] = render_preview(metadata, content, page)
    cache.move_to_end(key)
    while len(cache) > 6:
        cache.popitem(last=False)
    return cache[key]


def evict_preview(sha256: str | None = None) -> None:
    """Clear all previews or evict a removed file's cached pages."""
    if sha256 is None:
        st.session_state.pop("source_previews", None)
        return
    cache = st.session_state.get("source_previews", {})
    for key in [key for key in cache if key[0] == sha256]:
        del cache[key]
