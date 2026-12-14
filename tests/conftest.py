"""Protect the user's configured registry database during all automated tests."""

import pytest


@pytest.fixture(autouse=True)
def isolated_workspace(monkeypatch):
    """Default to a fresh session database unless a test selects a temporary file."""
    monkeypatch.setenv("INVOICEIQ_STORAGE", "demo")
    monkeypatch.delenv("INVOICEIQ_DB_PATH", raising=False)
