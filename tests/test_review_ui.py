"""Exercise the public upload, validation, review and data quality workflow."""

from decimal import Decimal
from pathlib import Path

from streamlit.testing.v1 import AppTest

from invoiceiq.core.config import DEMO_DIR
from invoiceiq.validation.models import Outcome
from invoiceiq.validation.review import ReviewState


def _widget(app, kind, label):
    return next(item for item in getattr(app, kind) if item.label == label)


def test_clean_corrupted_and_duplicate_invoices_through_review():
    app = AppTest.from_file(
        Path(__file__).parents[1] / "app.py", default_timeout=25
    ).run()
    app.radio[0].set_value("Document Upload").run()
    inputs = app.file_uploader[0]
    for name in ("doc-0142.pdf", "doc-0012.pdf", "doc-0004.pdf", "doc-0197.pdf"):
        inputs.upload(
            name, (DEMO_DIR / "documents" / name).read_bytes(), "application/pdf"
        )
    inputs.run()
    app.radio[0].set_value("Processing Center").run()
    _widget(app, "button", "Process all").click().run()
    assert not app.exception
    app.radio[0].set_value("Review and Correction").run()
    assert not app.exception
    records = {row.filename: row for row in app.session_state.reviews.values()}
    assert len(records) == 4
    assert (
        records["doc-0004.pdf"].open_candidates[0].document_id
        == records["doc-0197.pdf"].id
    )
    target = records["doc-0012.pdf"]
    _widget(app, "selectbox", "Invoice to review").set_value(target.id).run()
    _widget(app, "button", "Start review").click().run()
    assert not app.exception
    assert target.state == ReviewState.UNDER
    _widget(
        app, "multiselect", "Treat omitted amounts as zero under the invoice convention"
    ).set_value(["additional_charges"]).run()
    _widget(app, "selectbox", "Line totals").set_value(True).run()
    _widget(app, "selectbox", "Invoice discount timing").set_value(False).run()
    _widget(app, "button", "Save changes").click().run()
    assert not app.exception
    gross = next(row for row in target.report.findings if row.rule_id == "grand_total")
    assert gross.status == Outcome.FAILED
    expected = gross.expected
    _widget(app, "selectbox", "Field section").set_value("Financial summary").run()
    _widget(app, "text_input", "Current grand total").set_value(str(expected)).run()
    app.radio[0].set_value("Overview").run()
    app.radio[0].set_value("Review and Correction").run()
    _widget(app, "selectbox", "Invoice to review").set_value(target.id).run()
    _widget(app, "button", "Save changes").click().run()
    assert not app.exception
    assert target.current.fields["grand_total"].value == expected
    assert target.original.fields["grand_total"].value != expected
    assert target.current.fields["grand_total"].value == Decimal(str(expected))
    assert (
        next(
            row for row in target.report.findings if row.rule_id == "grand_total"
        ).status
        == Outcome.PASSED
    )
    _widget(app, "button", "Mark ready").click().run()
    assert not app.exception
    _widget(app, "checkbox", "Confirm the selected decision").check().run()
    if target.report.blocking:
        _widget(app, "text_input", "Decision or override reason").set_value(
            "Reviewed all discrepancies in the synthetic source."
        ).run()
    _widget(app, "button", "Approve reviewed data").click().run()
    assert not app.exception and target.state == ReviewState.APPROVED
    app.radio[0].set_value("Data Quality").run()
    assert not app.exception and app.title[0].value == "Data Quality"
    assert app.metric[0].value == "4"
    app.radio[0].set_value("Document Upload").run()
    _widget(app, "button", "Clear session").click().run()
    assert "reviews" not in app.session_state
