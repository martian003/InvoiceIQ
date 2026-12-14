"""Exercise the public Streamlit entry point with a temporary demo dataset."""

import sys
from pathlib import Path

from streamlit.testing.v1 import AppTest

from invoiceiq.demo.dataset import DatasetConfig, generate_dataset


def test_navigation_and_document_session(tmp_path, monkeypatch):
    root = tmp_path / "demo"
    manifest = generate_dataset(root, DatasetConfig(9))
    monkeypatch.setattr("invoiceiq.ui.app.DEMO_DIR", root)
    app = AppTest.from_file(
        Path(__file__).parents[1] / "app.py", default_timeout=15
    ).run()
    assert not app.exception
    assert app.title[0].value == "InvoiceIQ"
    app.radio[0].set_value("Document Upload").run()
    assert not app.exception

    document = next(row for row in manifest["documents"] if row["page_count"] > 1)
    data = (root / document["document_path"]).read_bytes()
    app.file_uploader[0].upload("valid.pdf", data, "application/pdf").upload(
        "invalid.pdf", b"incorrect content", "application/pdf"
    ).run()
    assert not app.exception
    assert len(app.session_state.documents) == 1
    assert "invalid.pdf" in app.error[0].value
    app.number_input[0].set_value(2).run()
    assert not app.exception
    app.radio[0].set_value("Overview").run()
    assert app.metric[0].value == "1"

    app.radio[0].set_value("Document Upload").run()
    next(
        button for button in app.button if button.label == "Remove selected"
    ).click().run()
    assert not app.session_state.documents
    app.multiselect[0].set_value([document["document_id"]]).run()
    next(
        button for button in app.button if button.label == "Add demo documents"
    ).click().run()
    assert len(app.session_state.documents) == 1
    next(
        button for button in app.button if button.label == "Clear session"
    ).click().run()
    assert not app.session_state.documents
    app.radio[0].set_value("Processing Center").run()
    assert not app.exception
    assert "Phase 2" in app.info[0].value


def test_processing_center_digital_workflow(tmp_path, monkeypatch):
    for package in ("paddle", "paddleocr", "cv2"):
        monkeypatch.setitem(sys.modules, package, None)
    root = tmp_path / "demo"
    manifest = generate_dataset(root, DatasetConfig(3, images=0, scanned=0))
    monkeypatch.setattr("invoiceiq.ui.app.DEMO_DIR", root)
    app = AppTest.from_file(
        Path(__file__).parents[1] / "app.py", default_timeout=15
    ).run()
    app.radio[0].set_value("Document Upload").run()
    app.multiselect[0].set_value([manifest["documents"][0]["document_id"]]).run()
    next(
        button for button in app.button if button.label == "Add demo documents"
    ).click().run()
    app.radio[0].set_value("Processing Center").run()
    assert not app.exception
    assert app.title[0].value == "Processing Center"
    next(button for button in app.button if button.label == "Process all").click().run()
    assert not app.exception
    assert app.metric[1].value == "1"
    assert any("Invoice" in code.value for code in app.code)
    next(
        button for button in app.button if button.label == "Prepare batch ZIP"
    ).click().run()
    assert not app.exception
    app.radio[0].set_value("Document Upload").run()
    next(
        button for button in app.button if button.label == "Clear session"
    ).click().run()
    assert "extraction_results" not in app.session_state
