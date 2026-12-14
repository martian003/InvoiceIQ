"""Exercise ingestion at the same boundary as Streamlit."""

from hashlib import sha256
from io import BytesIO

import pymupdf
import pytest
from PIL import Image

from invoiceiq.core.config import MAX_PDF_PAGES
from invoiceiq.core.exceptions import DocumentError
from invoiceiq.ingestion.documents import (
    inspect_document,
    render_preview,
    sanitize_filename,
)


def sample_pdf(pages=2, *, encrypted=False):
    with pymupdf.open() as pdf:
        for index in range(pages):
            pdf.new_page().insert_text((30, 40), f"Page {index + 1}")
        if encrypted:
            return pdf.tobytes(
                encryption=pymupdf.PDF_ENCRYPT_AES_256,
                owner_pw="owner",
                user_pw="reader",
            )
        return pdf.tobytes()


def sample_image(kind="PNG", width=34, height=21):
    output = BytesIO()
    Image.new("RGB", (width, height), "white").save(output, kind)
    return output.getvalue()


def test_pdf_metadata_and_navigation():
    data = sample_pdf()
    meta = inspect_document("..\\secret/IQ.PDF", data)
    assert meta.filename == "IQ.pdf"
    assert meta.page_count == 2
    assert meta.size_bytes == len(data)
    assert meta.sha256 == sha256(data).hexdigest()
    assert meta.id != inspect_document(meta.filename, data).id
    assert render_preview(meta, data, 1) != render_preview(meta, data, 2)
    with pytest.raises(DocumentError, match="out of range"):
        render_preview(meta, data, 3)


@pytest.mark.parametrize(
    ("suffix", "kind"), [("png", "PNG"), ("jpg", "JPEG"), ("jpeg", "JPEG")]
)
def test_image_metadata_and_preview(suffix, kind):
    data = sample_image(kind)
    meta = inspect_document(f"a.{suffix}", data)
    assert (meta.width, meta.height) == (34, 21)
    assert render_preview(meta, data).startswith(b"\x89PNG")


@pytest.mark.parametrize(
    ("name", "data", "message"),
    [
        ("a.txt", b"text", "PDF, PNG"),
        ("a.png", b"", "empty"),
        ("a.pdf", b"wrong content", "extension"),
        ("a.pdf", b"%PDF-1.4\ngarbage", "damaged"),
        ("a.png", b"not an image", "damaged"),
        ("a.png", sample_image("JPEG"), "extension"),
        ("a.png", sample_image()[:-15], "damaged"),
        ("a.png", sample_image(width=8001), "dimensions"),
    ],
)
def test_rejected_files(name, data, message):
    with pytest.raises(DocumentError, match=message):
        inspect_document(name, data)


def test_size_and_pdf_limits(monkeypatch):
    monkeypatch.setattr("invoiceiq.ingestion.documents.MAX_FILE_BYTES", 64)
    with pytest.raises(DocumentError, match="limit"):
        inspect_document("a.png", sample_image())
    monkeypatch.undo()
    with pytest.raises(DocumentError, match="page limit"):
        inspect_document("a.pdf", sample_pdf(MAX_PDF_PAGES + 1))
    with pytest.raises(DocumentError, match="Encrypted"):
        inspect_document("a.pdf", sample_pdf(encrypted=True))


def test_filename_sanitization():
    assert sanitize_filename("C:\\private\\AUX.PDF") == "_AUX.pdf"
    assert sanitize_filename("../dir/a?b.JpG") == "a_b.jpg"
