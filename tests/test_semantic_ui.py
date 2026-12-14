"""Verify invoice source navigation and session cleanup in the Streamlit app."""

from pathlib import Path

import pymupdf
from streamlit.testing.v1 import AppTest


def test_source_field_moves_to_its_page():
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((40, 60), "Commercial Invoice")
        page = pdf.new_page()
        page.insert_text((40, 60), "Invoice Number: SECOND-123")
        page.insert_text((40, 95), "Invoice Total: USD 72.41")
        content = pdf.tobytes()

    app = AppTest.from_file(
        Path(__file__).parents[1] / "app.py", default_timeout=15
    ).run()
    app.radio[0].set_value("Document Upload").run()
    app.file_uploader[0].upload("second-page.pdf", content, "application/pdf").run()
    app.radio[0].set_value("Processing Center").run()
    next(button for button in app.button if button.label == "Process all").click().run()
    assert not app.exception
    target = next(
        select for select in app.selectbox if select.label == "Highlight a field"
    )
    target.set_value("Invoice Number").run()
    assert not app.exception
    assert next(select for select in app.selectbox if select.label == "Page").value == 2
    assert (
        next(iter(app.session_state.semantic_results.values()))
        .fields["invoice_number"]
        .value
        == "SECOND-123"
    )
    app.radio[0].set_value("Document Upload").run()
    next(
        button for button in app.button if button.label == "Clear session"
    ).click().run()
    assert "semantic_results" not in app.session_state
