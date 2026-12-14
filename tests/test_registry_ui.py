"""Run the public upload-to-review-to-registry-to-analytics workflow."""

from pathlib import Path

from streamlit.testing.v1 import AppTest

from invoiceiq.core.config import DEMO_DIR
from invoiceiq.registry.db import Database
from invoiceiq.registry.repository import Registry


def _widget(app, kind, label):
    return next(item for item in getattr(app, kind) if item.label == label)


def _launch():
    return AppTest.from_file(
        Path(__file__).parents[1] / "app.py", default_timeout=25
    ).run()


def test_upload_approval_save_restart_payment_and_analytics(tmp_path, monkeypatch):
    path = tmp_path / "private-local.sqlite3"
    monkeypatch.setenv("INVOICEIQ_STORAGE", "local")
    monkeypatch.setenv("INVOICEIQ_DB_PATH", str(path))
    app = _launch()
    app.radio[0].set_value("Document Upload").run()
    filename = "doc-0142.pdf"
    app.file_uploader[0].upload(
        filename, (DEMO_DIR / "documents" / filename).read_bytes(), "application/pdf"
    ).run()
    app.radio[0].set_value("Processing Center").run()
    _widget(app, "button", "Process all").click().run()
    app.radio[0].set_value("Review and Correction").run()
    _widget(app, "button", "Save invoice to registry").click().run()
    assert not app.exception
    key = next(iter(app.session_state.reviews))
    _widget(app, "button", "Start review").click().run()
    _widget(app, "button", "Mark ready").click().run()
    _widget(app, "checkbox", "Confirm the selected decision").check().run()
    _widget(app, "button", "Approve reviewed data").click().run()
    _widget(app, "button", "Save invoice to registry").click().run()
    assert not app.exception
    app.radio[0].set_value("Invoice Registry").run()
    assert not app.exception and app.title[0].value == "Invoice Registry"

    fresh = _launch()
    assert not fresh.exception and not fresh.session_state.documents
    fresh.radio[0].set_value("Invoice Registry").run()
    assert not fresh.exception
    _widget(fresh, "text_input", "Opening paid amount").set_value("0")
    _widget(fresh, "text_input", "Opening amount reason").set_value(
        "No printed payment in this synthetic example."
    )
    _widget(fresh, "button", "Confirm opening paid").click().run()
    _widget(fresh, "text_input", "Payment amount").set_value("10.25")
    _widget(
        fresh,
        "checkbox",
        "This payment occurred after the invoice’s printed paid amount and is new to the ledger",
    ).check()
    _widget(fresh, "button", "Record payment").click().run()
    assert not fresh.exception
    db = Database(path)
    try:
        details = Registry(db).details(key)
        assert details.entry.invoice.review_status == "approved"
        assert details.entry.invoice.revision == 2
        assert len(details.entry.payments) == 1
        assert str(details.entry.payments[0].amount) == "10.25"
        assert details.document.original_bytes is None
        assert any(item.action == "approved" for item in details.events)
    finally:
        db.close()
    fresh.radio[0].set_value("Expense Analytics").run()
    assert not fresh.exception and fresh.title[0].value == "Expense Analytics"
    assert any(
        metric.label == "Outstanding" and "1,841.49" in metric.value
        for metric in fresh.metric
    )
