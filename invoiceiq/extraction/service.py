"""Validated document orchestration, partial recovery and session-cache helpers."""

from collections import OrderedDict
from collections.abc import Callable, Iterable, Iterator
from contextlib import ExitStack
from hashlib import sha256
from io import BytesIO
from time import perf_counter

import pdfplumber
import pymupdf

from invoiceiq.core.exceptions import DocumentError
from invoiceiq.core.models import DocumentMetadata
from invoiceiq.extraction.classify import classify_image, classify_open_pdf
from invoiceiq.extraction.digital import pdf_lines, pdf_tables
from invoiceiq.extraction.layout import (
    build_blocks,
    native_reading_frame,
    ocr_table_candidates,
)
from invoiceiq.extraction.models import (
    DEFAULT_SETTINGS,
    Box,
    Classification,
    DocumentResult,
    DocumentType,
    Issue,
    Method,
    PageClassification,
    PageResult,
    Settings,
    Statistics,
    Status,
    normalize_text,
)
from invoiceiq.extraction.ocr import DEFAULT_BACKEND, OCRBackend, OCRError
from invoiceiq.extraction.preprocess import (
    Raster,
    RasterError,
    load_image,
    prepare_raster,
    render_pdf_raster,
)
from invoiceiq.ingestion.documents import inspect_document

Progress = Callable[[int, int], None]


def prepare_page(
    content: bytes,
    page: PageClassification,
    settings: Settings,
    pdf_page: pymupdf.Page | None = None,
) -> Raster:
    """Build the same bounded raster used by OCR, optionally reusing a PDF handle."""
    if page.unit == "px":
        return prepare_raster(Raster(load_image(content)), settings)
    if pdf_page is not None:
        return prepare_raster(render_pdf_raster(pdf_page, settings), settings)
    with pymupdf.open(stream=content, filetype="pdf") as pdf:
        return prepare_raster(
            render_pdf_raster(pdf[page.number - 1], settings), settings
        )


def _page_result(
    classification: PageClassification,
    settings: Settings,
    content: bytes,
    pdf_page: pymupdf.Page | None,
    table_document: pdfplumber.PDF | None,
    backend: OCRBackend,
    setup_error: Issue | None,
) -> PageResult:
    started = perf_counter()
    page = PageResult(
        classification=classification,
        status=Status.PROCESSING,
        warnings=list(classification.warnings),
    )
    number = classification.number
    method = classification.strategy
    lines = []
    native_ok = False
    ocr_ok = False
    position_height = classification.height

    if method in {Method.DIGITAL, Method.HYBRID}:
        try:
            lines = pdf_lines(pdf_page)
            native_ok = bool(lines)
            if not native_ok:
                page.errors.append(
                    Issue(
                        code="no_digital_text",
                        page=number,
                        message="The selectable layer returned no usable text.",
                    )
                )
        except (RuntimeError, ValueError, OverflowError):
            page.errors.append(
                Issue(
                    code="digital_text",
                    page=number,
                    message="The page text layer could not be extracted.",
                )
            )
        try:
            if table_document is not None:
                table_page = table_document.pages[number - 1]
                try:
                    page.tables = pdf_tables(table_page, number)
                finally:
                    table_page.close()
            else:
                page.warnings.append(
                    Issue(
                        code="pdf_tables",
                        page=number,
                        message="The PDF table reader could not open this document.",
                    )
                )
        except Exception:  # noqa: BLE001
            # pdfminer parsing failures can originate in any decoded PDF resource.
            page.warnings.append(
                Issue(
                    code="pdf_tables",
                    page=number,
                    message="The page table reader could not extract candidates.",
                )
            )

    positions = {}
    if method in {Method.OCR, Method.HYBRID}:
        try:
            if not settings.ocr_enabled:
                raise OCRError("ocr_disabled", "OCR is disabled for this run.")
            if setup_error:
                raise OCRError(setup_error.code, setup_error.message)
            raster = prepare_page(content, classification, settings, pdf_page)
            recognized = backend.recognize(
                raster, classification, auto_orient=settings.auto_orient
            )
            page.ocr_seconds = recognized.seconds
            page.transforms = recognized.steps
            page.source_to_ocr = recognized.transform.tolist()
            ocr_lines = recognized.lines
            ocr_ok = bool(ocr_lines)
            if not ocr_ok:
                page.errors.append(
                    Issue(
                        code="empty_ocr", page=number, message="OCR returned no text."
                    )
                )
            matrix = recognized.transform
            for line in ocr_lines:
                if line.polygon:
                    points = [matrix @ [x, y, 1] for x, y in line.polygon]
                    positions[id(line)] = Box(
                        left=min(point[0] for point in points),
                        top=min(point[1] for point in points),
                        right=max(point[0] for point in points),
                        bottom=max(point[1] for point in points),
                    )
            if positions and not native_ok:
                # Account for the mapped entire page, even when text ends well above the footer.
                corners = [
                    matrix @ [x, y, 1]
                    for x in (0, classification.width)
                    for y in (0, classification.height)
                ]
                position_height = max(point[1] for point in corners)

            def ocr_position(line):
                return positions.get(id(line), line.box)

            unique = [
                line
                for line in ocr_lines
                if line.box is None
                or not any(
                    native.box is not None
                    and native.box.intersection(line.box) >= 0.65 * line.box.area
                    for native in lines
                    if line.box.area
                )
            ]
            candidates = ocr_table_candidates(unique, ocr_position)
            page.tables.extend(
                table
                for table in candidates
                if not any(
                    other.method == Method.DIGITAL
                    and table.box.intersection(other.box) >= 0.5 * table.box.area
                    for other in page.tables
                )
            )
            lines.extend(unique)
        except OCRError as exc:
            page.errors.append(Issue(code=exc.code, page=number, message=str(exc)))
        except RasterError as exc:
            page.errors.append(Issue(code="ocr_raster", page=number, message=str(exc)))
        except (ValueError, RuntimeError, OSError, OverflowError):
            page.errors.append(
                Issue(
                    code="ocr_raster",
                    page=number,
                    message="Raster preparation or OCR geometry failed on this page.",
                )
            )

    def position(line):
        return positions.get(id(line), line.box)

    if native_ok:
        reading_position, position_height = native_reading_frame(
            lines, classification.width, classification.height
        )
    else:
        reading_position = position
    page.blocks, page.raw_text = build_blocks(lines, position_height, reading_position)
    page.normalized_text = normalize_text(page.raw_text)
    if method == Method.NONE or ((native_ok or ocr_ok) and not page.errors):
        page.status = Status.COMPLETED
    elif lines:
        page.status = Status.PARTIAL
    else:
        page.status = Status.FAILED
    page.duration_seconds = perf_counter() - started
    return page


def process_document(
    filename: str,
    content: bytes,
    settings: Settings = DEFAULT_SETTINGS,
    *,
    backend: OCRBackend = DEFAULT_BACKEND,
    progress: Progress | None = None,
) -> DocumentResult:
    """Validate, classify and extract a single document one page at a time."""
    started = perf_counter()
    metadata = None
    pages = []
    errors = []
    classification = Classification(type=DocumentType.INVALID)
    try:
        metadata = inspect_document(filename, content)
        with ExitStack() as stack:
            pdf = None
            table_document = None
            if metadata.format == "pdf":
                pdf = stack.enter_context(pymupdf.open(stream=content, filetype="pdf"))
                classification = classify_open_pdf(pdf)
                if any(
                    page.strategy in {Method.DIGITAL, Method.HYBRID}
                    for page in classification.pages
                ):
                    try:
                        table_document = stack.enter_context(
                            pdfplumber.open(BytesIO(content))
                        )
                    except Exception:  # noqa: BLE001
                        # Native PDF text remains available if the independent table reader fails.
                        table_document = None
            else:
                classification = classify_image(content, metadata.format)
            total = min(settings.max_pages, len(classification.pages))
            if total < len(classification.pages):
                errors.append(
                    Issue(
                        code="page_limit",
                        message=f"Processed the first {total} pages under the current limit.",
                    )
                )
            setup_error = None
            for page in classification.pages[:total]:
                try:
                    pages.append(
                        _page_result(
                            page,
                            settings,
                            content,
                            pdf[page.number - 1] if pdf is not None else None,
                            table_document,
                            backend,
                            setup_error,
                        )
                    )
                except (RuntimeError, ValueError, OverflowError, OSError):
                    pages.append(
                        PageResult(
                            classification=page,
                            status=Status.FAILED,
                            errors=[
                                Issue(
                                    code="page_processing",
                                    page=page.number,
                                    message="This page could not be processed.",
                                ),
                            ],
                        )
                    )
                if setup_error is None:
                    setup_error = next(
                        (
                            issue
                            for issue in pages[-1].errors
                            if issue.code
                            in {
                                "ocr_dependencies",
                                "ocr_models",
                                "ocr_initialization",
                            }
                        ),
                        None,
                    )
                if progress:
                    progress(len(pages), total)
    except (DocumentError, RuntimeError, ValueError, OSError) as exc:
        message = (
            str(exc)
            if isinstance(exc, DocumentError)
            else "The document could not be opened."
        )
        errors.append(Issue(code="invalid_document", message=message))
        if metadata is None:
            classification.errors = errors

    accepted = sum(page.status in {Status.COMPLETED, Status.PARTIAL} for page in pages)
    if accepted == 0:
        status = Status.FAILED
    elif errors or any(page.status != Status.COMPLETED for page in pages):
        status = Status.PARTIAL
    else:
        status = Status.COMPLETED
    return DocumentResult(
        metadata=metadata,
        classification=classification,
        settings=settings,
        status=status,
        pages=pages,
        statistics=Statistics(
            duration_seconds=perf_counter() - started,
            pages_processed=accepted,
            pages_requiring_ocr=sum(
                page.strategy in {Method.HYBRID, Method.OCR}
                for page in classification.pages
            ),
        ),
        errors=errors,
    )


def process_batch(
    documents: Iterable[tuple[str, bytes]],
    settings: Settings = DEFAULT_SETTINGS,
    *,
    backend: OCRBackend = DEFAULT_BACKEND,
    max_documents: int = 100,
) -> Iterator[DocumentResult]:
    """Process a bounded batch sequentially, yielding each full or partial result."""
    for index, (filename, content) in enumerate(documents):
        if index >= max_documents:
            raise ValueError(f"A batch may contain at most {max_documents} documents.")
        yield process_document(filename, content, settings, backend=backend)


class ExtractionCache:
    """Bounded, user-owned cache of successful results keyed by hash and settings."""

    def __init__(self, max_entries: int = 12):
        self._entries: OrderedDict[tuple[str, Settings], DocumentResult] = OrderedDict()
        self._max_entries = max_entries

    def forget(self, sha256: str) -> None:
        """Clear extraction data when the corresponding upload is removed."""
        for key in [key for key in self._entries if key[0] == sha256]:
            del self._entries[key]

    def process(
        self,
        metadata: DocumentMetadata,
        content: bytes,
        settings: Settings,
        *,
        progress: Progress | None = None,
        backend: OCRBackend = DEFAULT_BACKEND,
        retry: bool = False,
    ) -> DocumentResult:
        """Reuse successful settings-compatible outputs and retry failures independently."""
        digest = sha256(content).hexdigest()
        key = digest, settings
        matches_upload = metadata.sha256 == digest
        cached = self._entries.get(key)
        if (
            not retry
            and matches_upload
            and cached is not None
            and cached.metadata.format == metadata.format
        ):
            self._entries.move_to_end(key)
            return cached.model_copy(update={"metadata": metadata})
        result = process_document(
            metadata.filename, content, settings, backend=backend, progress=progress
        )
        if (
            matches_upload
            and result.metadata
            and result.metadata.format == metadata.format
        ):
            result = result.model_copy(update={"metadata": metadata})
        if (
            result.status == Status.COMPLETED
            and result.metadata
            and result.metadata.sha256 == digest
        ):
            self._entries[key] = result
            self._entries.move_to_end(key)
            if len(self._entries) > self._max_entries:
                self._entries.popitem(last=False)
        return result
