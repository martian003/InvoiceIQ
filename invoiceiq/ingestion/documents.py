"""Validate document content without evaluating embedded actions."""

import hashlib
import re
from io import BytesIO
from pathlib import PurePosixPath
from uuid import uuid4

import pymupdf
from PIL import Image, ImageOps

from invoiceiq.core.config import (
    MAX_FILE_BYTES,
    MAX_IMAGE_PIXELS,
    MAX_IMAGE_SIDE,
    MAX_PDF_PAGES,
    PREVIEW_SIDE,
)
from invoiceiq.core.constants import FORMATS
from invoiceiq.core.exceptions import DocumentError
from invoiceiq.core.models import DocumentMetadata


def sanitize_filename(filename: str) -> str:
    """Strip path components and characters unsafe on common filesystems."""
    name = PurePosixPath(filename.replace(chr(92), "/")).name
    path = PurePosixPath(name)
    stem = re.sub(r"[^a-zA-Z0-9._ -]", "_", path.stem).strip(". ")[:100]
    if re.fullmatch(
        r"(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])", stem.split(".")[0], re.IGNORECASE
    ):
        stem = "_" + stem
    return (stem or "document") + re.sub(r"[^a-zA-Z0-9.]", "", path.suffix)[:10].lower()


def _pdf(content: bytes) -> pymupdf.Document:
    if not content.startswith(b"%PDF-"):
        raise DocumentError("File content does not match the PDF extension.")
    doc = pymupdf.open(stream=content, filetype="pdf")
    if doc.needs_pass or doc.is_encrypted or doc.metadata.get("encryption"):
        doc.close()
        raise DocumentError("Encrypted PDFs are unsupported.")
    if doc.is_repaired or not 1 <= doc.page_count <= MAX_PDF_PAGES:
        doc.close()
        raise DocumentError(
            f"PDF is damaged or outside the 1–{MAX_PDF_PAGES} page limit."
        )
    return doc


def inspect_document(filename: str, content: bytes) -> DocumentMetadata:
    """Validate file type and limits, then return measured metadata."""
    if not content:
        raise DocumentError("The file is empty.")
    if len(content) > MAX_FILE_BYTES:
        raise DocumentError("The file exceeds the 20 MiB upload limit.")
    safe_name = sanitize_filename(filename)
    file_format = FORMATS.get(PurePosixPath(safe_name).suffix)
    if file_format is None:
        raise DocumentError("Upload a PDF, PNG, JPG or JPEG file.")
    dimensions = {}
    try:
        if file_format == "pdf":
            with _pdf(content) as pdf:
                for page in pdf:
                    if page.rect.is_empty or page.rect.is_infinite:
                        raise DocumentError("A PDF page has invalid dimensions.")
                dimensions["page_count"] = pdf.page_count
        else:
            with Image.open(BytesIO(content), formats=["PNG", "JPEG"]) as image:
                if image.format.lower() != file_format:
                    raise DocumentError(
                        "Image content does not match the file extension."
                    )
                width, height = image.size
                if (
                    max(width, height) > MAX_IMAGE_SIDE
                    or width * height > MAX_IMAGE_PIXELS
                ):
                    raise DocumentError("Image dimensions exceed the upload limits.")
                if getattr(image, "n_frames", 1) != 1:
                    raise DocumentError("Upload a single-frame image.")
                image.verify()
            with Image.open(BytesIO(content), formats=["PNG", "JPEG"]) as image:
                image.load()
            dimensions.update(width=width, height=height)
    except DocumentError:
        raise
    except (
        RuntimeError,
        ValueError,
        OSError,
        SyntaxError,
        Image.DecompressionBombError,
    ) as exc:
        raise DocumentError("The document is damaged or unsupported.") from exc
    return DocumentMetadata(
        id=uuid4(),
        filename=safe_name,
        format=file_format,
        size_bytes=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
        **dimensions,
    )


def render_preview(metadata: DocumentMetadata, content: bytes, page: int = 1) -> bytes:
    """Render an inspected document page as a bounded PNG preview."""
    if not 1 <= page <= (metadata.page_count or 1):
        raise DocumentError("Preview page is out of range.")
    try:
        if metadata.format == "pdf":
            with _pdf(content) as pdf:
                target = pdf[page - 1]
                scale = min(
                    2, PREVIEW_SIDE / max(target.rect.width, target.rect.height)
                )
                return target.get_pixmap(
                    matrix=pymupdf.Matrix(scale, scale),
                    annots=False,
                ).tobytes("png")
        with Image.open(BytesIO(content)) as image:
            output = BytesIO()
            preview = ImageOps.exif_transpose(image)
            preview.thumbnail((PREVIEW_SIDE, PREVIEW_SIDE))
            preview.convert("RGB").save(output, "PNG")
            return output.getvalue()
    except DocumentError:
        raise
    except (
        RuntimeError,
        ValueError,
        OSError,
        SyntaxError,
        Image.DecompressionBombError,
    ) as exc:
        raise DocumentError("This page could not be rendered.") from exc
