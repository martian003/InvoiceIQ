"""Session access boundary for demo and explicit local registry modes."""

from os import environ

import streamlit as st

from invoiceiq.core.config import hosted_demo
from invoiceiq.registry.db import Database, RegistryError, configured_path
from invoiceiq.registry.repository import Registry


def storage_mode() -> str:
    """Return the deployment-controlled workspace mode."""
    return (
        "demo"
        if hosted_demo()
        else environ.get("INVOICEIQ_STORAGE", "demo").strip().lower()
    )


def registry(*, initialize: bool = True) -> Registry | None:
    """Create isolated demo storage or open the configured single-owner local database."""
    mode = storage_mode()
    if mode not in {"demo", "local"}:
        raise RegistryError("INVOICEIQ_STORAGE must be demo or local.")
    path = configured_path() if mode == "local" else None
    scope = (mode, path)
    existing = st.session_state.get("invoice_registry")
    if existing is not None and st.session_state.get("invoice_registry_scope") == scope:
        return existing
    if not initialize:
        return None
    if existing is not None:
        existing.database.close()
    current = Registry(Database(path))
    st.session_state.invoice_registry = current
    st.session_state.invoice_registry_scope = scope
    return current


def navigate(page: str) -> None:
    """Request a route before the navigation widgets are recreated."""
    st.session_state.registry_route = page
    st.rerun()


def storage_notice() -> None:
    """Name the active privacy boundary in the workspace."""
    if storage_mode() == "local":
        st.caption(
            "Local persistent workspace · Saved data remains in the configured SQLite file."
        )
    else:
        st.caption(
            "Session demo workspace · Saved data disappears when this session ends or the app restarts."
        )
