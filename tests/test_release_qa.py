"""Regression controls for release audit findings and host isolation."""

from datetime import date
from decimal import Decimal
from pathlib import Path

from sqlalchemy import event
from streamlit.testing.v1 import AppTest

from invoiceiq.core.config import DEMO_DIR, session_limits
from invoiceiq.core.spreadsheet import safe_csv_text
from invoiceiq.extraction.models import Status
from invoiceiq.extraction.service import ExtractionCache
from invoiceiq.registry.db import Database
from invoiceiq.registry.exports import export_csv
from invoiceiq.registry.repository import Registry
from invoiceiq.registry.seed import seed_demo
from invoiceiq.reporting.collect import collect
from invoiceiq.reporting.config import ReportConfig, Source
from invoiceiq.reporting.export import EXCEL
from invoiceiq.ui.registry_session import storage_mode


def _widget(app, group, label):
    return next(value for value in getattr(app, group) if value.label == label)


def _launch():
    return AppTest.from_file(
        Path(__file__).parents[1] / "app.py", default_timeout=30
    ).run()


def test_report_bulk_reads_match_details_without_loading_originals():
    database = Database()
    try:
        registry = Registry(database)
        seed_demo(registry)
        statements = []
        event.listen(
            database.engine,
            "before_cursor_execute",
            lambda *args: statements.append(args[2]),
        )
        result = collect(
            ReportConfig(as_of=date(2026, 12, 31), include_unreviewed=True), registry
        )
        assert len(result.rows) == 14
        assert len(statements) <= 10
        assert not any("original_bytes" in statement for statement in statements)
        for row, entry in result.rows:
            details = registry.details(entry.invoice.id, include_original=False)
            assert row.review.model_dump() == details.review.model_dump()
            assert [(p.id, p.amount) for p in entry.entry.payments] == [
                (p.id, p.amount) for p in details.entry.payments
            ]
    finally:
        database.close()


def test_legacy_csv_preserves_negative_numbers_and_escapes_external_headers():
    csv = export_csv(
        [{"=bad header": "\ufeff \u200b\t＝payload", "Debit": Decimal("-4.25")}]
    )
    assert csv.splitlines()[0] == "'=bad header,Debit"
    assert csv.splitlines()[1].endswith(",-4.25")
    assert "'\ufeff" in csv.splitlines()[1]
    assert safe_csv_text("\x00  \ufeff +2") == "'  \ufeff +2"


def test_hosted_limits_and_storage_are_isolated(monkeypatch):
    monkeypatch.setenv("INVOICEIQ_STORAGE", "local")
    monkeypatch.setenv("INVOICEIQ_HOSTED_DEMO", "1")
    assert storage_mode() == "demo"
    assert session_limits() == (32 * 1024**2, 12)


def test_recovered_extraction_updates_review_and_removal_invalidates_report(
    monkeypatch,
):
    original = ExtractionCache.process
    first = True

    def fail_once(self, *args, **kwargs):
        nonlocal first
        actual = original(self, *args, **kwargs)
        if first:
            first = False
            return actual.model_copy(update={"status": Status.FAILED})
        return actual

    monkeypatch.setattr(ExtractionCache, "process", fail_once)
    app = _launch()
    source = DEMO_DIR / "documents" / "doc-0142.pdf"
    app.radio[0].set_value("Document Upload").run()
    # A second file can have the same name; dispatch uses inspected content.
    app.file_uploader[0].upload(
        source.name, source.read_bytes(), "application/octet-stream"
    ).run()
    assert len(app.session_state.documents) == 1
    app.radio[0].set_value("Processing Center").run()
    _widget(app, "button", "Process all").click().run()
    record = next(iter(app.session_state.reviews.values()))
    assert record.processing_status == Status.FAILED
    _widget(app, "button", "Retry failed or partial").click().run()
    record = next(iter(app.session_state.reviews.values()))
    assert record.processing_status == Status.COMPLETED
    assert any(event.action == "extraction_recovered" for event in record.history)
    assert record.original.fields["invoice_number"].value == "IQ-00142"

    app.radio[1].set_value("Reports and Exports").run()
    _widget(app, "selectbox", "Report source").set_value(Source.SESSION).run()
    _widget(app, "checkbox", "Include unreviewed or rejected").check().run()
    _widget(app, "multiselect", "Output formats").set_value([EXCEL]).run()
    _widget(app, "button", "Generate Excel Report").click().run()
    assert (
        not app.exception
        and app.session_state.report_builder_result[1]["counts"]["Invoices"] == 1
    )
    app.radio[0].set_value("Document Upload").run()
    _widget(app, "button", "Remove selected").click().run()
    assert not app.session_state.documents
    assert "report_builder_result" not in app.session_state
    assert not app.exception
