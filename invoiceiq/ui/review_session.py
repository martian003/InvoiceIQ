"""Connect extraction results to the current Streamlit review workspace."""

import streamlit as st

from invoiceiq.extraction.models import DocumentResult, Status
from invoiceiq.registry.db import RegistryError
from invoiceiq.semantic.models import InvoiceData, InvoiceResult
from invoiceiq.ui.registry_session import registry, storage_mode
from invoiceiq.validation.review import (
    AuditEvent,
    ReviewRecord,
    create_record,
    refresh_duplicates,
)


def review_records() -> dict[str, ReviewRecord]:
    """Return the session-owned review records."""
    return st.session_state.setdefault("reviews", {})


def refresh_workspace_duplicates(records: dict[str, ReviewRecord]) -> None:
    """Compare session evidence with the active authorized registry."""
    saved = ()
    if records:
        try:
            store = registry(initialize=storage_mode() == "local")
            if store is not None:
                saved = tuple(store.duplicate_inputs())
        except (RegistryError, OSError) as exc:
            st.warning(f"Saved duplicate comparison is unavailable. {exc}")
    refresh_duplicates(records, saved)


def register_reviews(
    results: dict[str, DocumentResult], invoices: dict[str, InvoiceData]
) -> None:
    """Validate newly extracted invoices without overwriting human review versions."""
    records = review_records()
    changed = False
    for key, result in results.items():
        if key not in invoices or not result.metadata:
            continue
        prior = records.get(key)
        if prior and not _can_recover(prior, result):
            continue
        current = create_record(
            key, InvoiceResult(document=result, invoice=invoices[key])
        )
        if prior:
            current.history = [
                *prior.history,
                AuditEvent(
                    action="extraction_recovered",
                    version=0,
                    previous_state=prior.state,
                    current_state=current.state,
                    validation_before=prior.report,
                    validation_after=current.report,
                ),
            ]
        records[key] = current
        changed = True
    if changed:
        refresh_workspace_duplicates(records)


def _can_recover(record: ReviewRecord, result: DocumentResult) -> bool:
    rank = {Status.FAILED: 0, Status.PARTIAL: 1, Status.COMPLETED: 2}
    return (
        not record.version
        and not record.decisions
        and record.id not in st.session_state.get("registry_revisions", {})
        and all(
            event.action in {"validated", "duplicate_routing", "extraction_recovered"}
            for event in record.history
        )
        and rank.get(result.status, 0) > rank.get(record.processing_status, 0)
    )


def remove_review(key: str) -> None:
    """Remove private review and draft data with its accepted document."""
    records = st.session_state.get("reviews", {})
    records.pop(key, None)
    st.session_state.get("review_drafts", {}).pop(key, None)
    if st.session_state.get("review_editor_bases"):
        bases = st.session_state.review_editor_bases
        for marker in [
            marker for marker in bases if marker.startswith(f"review_items_{key}_")
        ]:
            del bases[marker]
    refresh_workspace_duplicates(records)
