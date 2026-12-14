"""Smoke-test cross-page preferences and downloads through the public app."""

from pathlib import Path

from streamlit.testing.v1 import AppTest

from invoiceiq.demo.dataset import DatasetConfig, generate_dataset


def test_output_hub_and_queue_preferences(tmp_path, monkeypatch):
    demo = tmp_path / "demo"
    manifest = generate_dataset(demo, DatasetConfig(3, scanned=0, images=0))
    monkeypatch.setattr("invoiceiq.ui.app.DEMO_DIR", demo)
    document = manifest["documents"][0]
    app = AppTest.from_file(
        Path(__file__).parents[1] / "app.py", default_timeout=20
    ).run()
    app.radio[1].set_value("Reports and Exports").run()
    assert app.title[0].value == "Reports and Exports"
    assert not app.exception
    assert not app.get("download_button")

    app.radio[0].set_value("Document Upload").run()
    app.multiselect[0].set_value([document["document_id"]]).run()
    next(
        button for button in app.button if button.label == "Add demo documents"
    ).click().run()
    app.radio[0].set_value("Processing Center").run()
    query = next(
        widget for widget in app.text_input if widget.label == "Search documents"
    )
    query.set_value(document["document_id"]).run()
    next(button for button in app.button if button.label == "Process all").click().run()
    assert not app.exception
    assert app.session_state.extraction_results

    app.radio[1].set_value("Reports and Exports").run()
    assert not app.exception
    labels = {control.proto.label for control in app.get("download_button")}
    assert {"Download extracted text", "Download extraction evidence"} <= labels

    app.radio[0].set_value("Processing Center").run()
    query = next(
        widget for widget in app.text_input if widget.label == "Search documents"
    )
    assert query.value == document["document_id"]
    assert not app.exception
