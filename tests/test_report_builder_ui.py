"""Exercise actual extraction through the report builder and its session boundary."""

from io import BytesIO
from pathlib import Path

from openpyxl import load_workbook
from streamlit.testing.v1 import AppTest

from invoiceiq.core.config import DEMO_DIR
from invoiceiq.reporting import config as c
from invoiceiq.reporting.export import EXCEL


def _launch():
    return AppTest.from_file(
        Path(__file__).parents[1] / "app.py", default_timeout=30
    ).run()


def _widget(app, group, title):
    return next(item for item in getattr(app, group) if item.label == title)


def test_report_builder_digital_invoice_to_download():
    app = _launch()
    app.radio[0].set_value("Document Upload").run()
    source = DEMO_DIR / "documents" / "doc-0142.pdf"
    app.file_uploader[0].upload(
        source.name, source.read_bytes(), "application/pdf"
    ).run()
    app.radio[0].set_value("Processing Center").run()
    _widget(app, "button", "Process all").click().run()
    assert not app.exception
    app.radio[1].set_value("Reports and Exports").run()
    _widget(app, "selectbox", "Report source").set_value(c.Source.SESSION).run()
    _widget(app, "selectbox", "Report preset").set_value(
        "Basic Invoice Extraction"
    ).run()
    _widget(app, "checkbox", "Include unreviewed or rejected").check().run()
    _widget(app, "multiselect", "Output formats").set_value([EXCEL]).run()
    _widget(app, "button", "Generate Excel Report").click().run()
    assert not app.exception
    _, metadata, delivery, elapsed = app.session_state.report_builder_result
    assert metadata["counts"]["Invoices"] == 1
    assert elapsed > 0
    workbook = load_workbook(BytesIO(delivery.files[EXCEL].data))
    assert workbook.sheetnames == list(c.PRESETS["Basic Invoice Extraction"][0])
    assert workbook[c.REGISTER]["C6"].value == "IQ-00142"
    assert "Download Excel Workbook" in {
        control.proto.label for control in app.get("download_button")
    }

    app.radio[0].set_value("Overview").run()
    app.radio[1].set_value("Reports and Exports").run()
    assert (
        _widget(app, "selectbox", "Report preset").value == "Basic Invoice Extraction"
    )
    assert "Download Excel Workbook" in {
        control.proto.label for control in app.get("download_button")
    }
    _widget(app, "text_input", "Organization").set_value("Another customer").run()
    assert "report_builder_result" not in app.session_state

    isolated = _launch()
    isolated.radio[1].set_value("Reports and Exports").run()
    assert "report_builder_result" not in isolated.session_state
    assert "Download Excel Workbook" not in {
        control.proto.label for control in isolated.get("download_button")
    }
