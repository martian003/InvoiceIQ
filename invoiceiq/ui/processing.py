"""Streamlit processing queue and source-aligned extraction inspection."""

from functools import partial
from io import BytesIO

import streamlit as st
from PIL import Image, ImageDraw

from invoiceiq.core.config import MAX_BATCH_DOCUMENTS, hosted_demo
from invoiceiq.extraction.classify import classify_document
from invoiceiq.extraction.exports import export_stem, extraction_zip, table_csv
from invoiceiq.extraction.models import (
    DocumentResult,
    Method,
    PageResult,
    Settings,
    Status,
)
from invoiceiq.extraction.service import ExtractionCache, prepare_page
from invoiceiq.semantic.exports import batch_json, invoice_zip
from invoiceiq.semantic.models import InvoiceData, InvoiceResult
from invoiceiq.semantic.service import extract_invoice
from invoiceiq.ui.design import (
    empty_state,
    format_badge,
    metrics,
    page_header,
    prepared_download,
    remember,
    section_header,
    status_badge,
    status_label,
    surface,
)
from invoiceiq.ui.invoice_inspection import draw_field, invoice_tab
from invoiceiq.ui.preview import session_preview
from invoiceiq.ui.review_session import register_reviews, remove_review

_PROFILES = {
    "original": "Original",
    "standard": "Standard enhancement",
    "low_resolution": "Low-resolution enhancement",
    "low_contrast": "Low-contrast enhancement",
    "noisy": "Noisy scan enhancement",
}


def clear_processing() -> None:
    """Drop private extraction state with the upload session."""
    for key in (
        "extraction_cache",
        "extraction_results",
        "classifications",
        "semantic_results",
        "reviews",
        "review_drafts",
        "review_editor_bases",
    ):
        st.session_state.pop(key, None)


def forget_processing(key: str, sha256: str) -> None:
    """Remove extraction and classification data for a removed upload."""
    state = st.session_state
    state.get("extraction_results", {}).pop(key, None)
    state.get("semantic_results", {}).pop(key, None)
    remove_review(key)
    if all(metadata.sha256 != sha256 for metadata, _ in state.documents.values()):
        if state.get("extraction_cache") is not None:
            state.extraction_cache.forget(sha256)
        state.get("classifications", {}).pop(sha256, None)


def _settings() -> Settings:
    with st.expander("Advanced extraction settings", icon=":material/tune:"):
        columns = st.columns(3)
        with columns[0]:
            profile = st.selectbox(
                "Preprocessing profile",
                list(_PROFILES),
                index=1,
                format_func=_PROFILES.__getitem__,
                **remember("ocr_profile", list(_PROFILES)),
            )
            dpi = st.slider(
                "PDF raster DPI", 100, 300, 220, step=10, **remember("ocr_dpi")
            )
        with columns[1]:
            rotate = st.selectbox(
                "Manual counterclockwise rotation",
                [0, 90, 180, 270],
                **remember("ocr_rotate"),
            )
            limit = st.number_input(
                "Page limit per document",
                min_value=1,
                max_value=50,
                value=50,
                **remember("ocr_page_limit"),
            )
        with columns[2]:
            ocr = st.checkbox(
                "Enable OCR", not hosted_demo(), **remember("ocr_enabled")
            )
            orient = st.checkbox(
                "Auto OCR orientation", True, disabled=not ocr, **remember("ocr_orient")
            )
            deskew = st.checkbox(
                "Correct slight scan skew",
                False,
                disabled=not ocr,
                **remember("ocr_deskew"),
            )
    return Settings(
        profile=profile,
        dpi=dpi,
        rotation=rotate,
        max_pages=limit,
        auto_orient=orient,
        deskew=deskew,
        ocr_enabled=ocr,
    )


def _metrics(uploaded: int, results: list[DocumentResult]) -> None:
    partial = sum(result.status == Status.PARTIAL for result in results)
    failed = sum(result.status == Status.FAILED for result in results)
    seconds = sum(result.statistics.duration_seconds for result in results)
    pages = sum(result.statistics.pages_processed for result in results)
    ocr_pages = sum(result.statistics.pages_requiring_ocr for result in results)
    metrics(
        {
            "Uploaded": uploaded,
            "Processed": len(results),
            "Successful": sum(result.status == Status.COMPLETED for result in results),
            "Needs attention": partial + failed,
        }
    )
    st.caption(
        f"{partial} partial · {failed} failed · {pages} pages processed · {ocr_pages} requiring OCR · {seconds:.2f} s"
    )


def _draw_boxes(original: bytes, page: PageResult, threshold: float | None) -> bytes:
    with Image.open(BytesIO(original)) as source:
        image = source.convert("RGB")
    draw = ImageDraw.Draw(image)
    sx = image.width / page.classification.width
    sy = image.height / page.classification.height
    for block in page.blocks:
        for line in block.lines:
            if line.box is None:
                continue
            color = "#059669" if line.method == Method.OCR else "#2563EB"
            if (
                threshold is not None
                and line.confidence
                and line.confidence.recognition is not None
                and line.confidence.recognition < threshold
            ):
                color = "#EF4444"
            box = line.box
            polygon = line.polygon or [
                (box.left, box.top),
                (box.right, box.top),
                (box.right, box.bottom),
                (box.left, box.bottom),
            ]
            points = [(x * sx, y * sy) for x, y in polygon]
            draw.line([*points, points[0]], fill=color, width=2)
    buffer = BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue()


def _issues(result: DocumentResult, page: PageResult) -> None:
    for issue in result.errors + page.errors:
        st.error(issue.message)
    for issue in page.warnings:
        st.warning(issue.message)


def _inspect(document_key: str, result: DocumentResult, invoice: InvoiceData) -> None:
    metadata, content = st.session_state.documents[document_key]
    stem = export_stem(metadata.filename)
    with st.expander("Document downloads"):
        prepared_download(
            "Download raw text", result.raw_text, f"{stem}.txt", "text/plain"
        )
        prepared_download(
            "Download extraction JSON",
            partial(result.model_dump_json, indent=2),
            f"{stem}.json",
            "application/json",
        )
    if not result.pages:
        for issue in result.errors:
            st.error(issue.message)
        return
    sources = {
        key.replace("_", " ").title(): field.source
        for key, field in invoice.fields.items()
        if field.source is not None and field.source.box is not None
    }
    for index, item in enumerate(invoice.items, 1):
        sources.update(
            {
                f"Item {index} · {key.replace('_', ' ').title()}": field.source
                for key, field in item.fields.items()
                if field.source is not None and field.source.box is not None
            }
        )
    field_widget = f"field_target_{document_key}"
    page_widget = f"inspect_page_{document_key}"

    def jump_to_source() -> None:
        target = sources.get(st.session_state[field_widget])
        if target:
            st.session_state[page_widget] = target.page

    with surface("viewer-toolbar"):
        field_col, page_col = st.columns([2, 1])
        target_name = field_col.selectbox(
            "Highlight a field",
            list(sources),
            index=None,
            key=field_widget,
            on_change=jump_to_source,
            placeholder="Choose a source field",
        )
        selected = page_col.selectbox(
            "Page", range(1, len(result.pages) + 1), key=page_widget
        )
        target = sources.get(target_name)
    page = result.pages[selected - 1]
    st.caption(
        f"Page {selected} of {len(result.pages)} · {page.classification.strategy.value.upper()} · {page.status.value.title()} · "
        f"{page.duration_seconds:.2f} s"
    )
    st.caption(page.classification.reason)
    if page.ocr_seconds is not None:
        st.caption(f"OCR including initialization if needed · {page.ocr_seconds:.2f} s")
    _issues(result, page)
    left, right = st.columns([0.47, 0.53], gap="medium")
    with left, surface("inspection-preview"):
        section_header("Original document")
        overlay = st.checkbox(
            "Show text regions", True, **remember("inspection_overlay")
        )
        with st.expander("Preview tools"):
            highlight = st.checkbox(
                "Highlight low-confidence OCR",
                disabled=not overlay,
                **remember("inspection_low"),
            )
            threshold = (
                st.slider(
                    "Low-confidence threshold",
                    0.0,
                    1.0,
                    0.8,
                    0.05,
                    **remember("inspection_threshold"),
                )
                if overlay and highlight
                else None
            )
            fit = st.checkbox("Fit to panel", True, **remember("inspection_fit"))
            zoom = st.slider(
                "Preview width",
                300,
                1050,
                550,
                50,
                disabled=fit,
                **remember("inspection_zoom"),
            )
        try:
            original = session_preview(metadata, content, selected)
            image = _draw_boxes(original, page, threshold) if overlay else original
            if target is not None and target.page == selected:
                image = draw_field(image, target, page.classification)
            st.image(image, width="stretch" if fit else zoom)
            if overlay or target is not None:
                st.caption(
                    "Blue · PDF text   |   Green · OCR   |   Violet · selected field   |   Red · low OCR confidence"
                )
                st.download_button(
                    "Download annotated page",
                    image,
                    f"{stem}-page-{selected}.png",
                    "image/png",
                    on_click="ignore",
                )
        except ValueError as exc:
            st.error(str(exc))
        if page.classification.strategy in {Method.OCR, Method.HYBRID}:
            if page.transforms:
                st.caption(" · ".join(page.transforms))
            if st.checkbox(
                "Show prepared OCR input", key=f"prepare_{document_key}_{selected}"
            ):
                try:
                    raster = prepare_page(content, page.classification, result.settings)
                    raster.image.thumbnail((1000, 1000))
                    st.image(
                        raster.image,
                        width="stretch",
                        caption="Prepared input before Paddle orientation",
                    )
                except (ValueError, RuntimeError, OSError):
                    st.warning("The prepared image could not be recreated.")
    with right:
        structured, raw, normalized, blocks, tables = st.tabs(
            [
                "Invoice fields",
                "Raw text",
                "Normalized",
                "Text blocks",
                "Detected tables",
            ]
        )
        with structured:
            invoice_tab(InvoiceResult(document=result, invoice=invoice), stem)
        with raw:
            st.code(page.raw_text or "No text available.", language=None)
        with normalized:
            st.code(page.normalized_text or "No text available.", language=None)
        with blocks:
            if not page.blocks:
                st.caption("No text blocks were detected.")
            for block in page.blocks:
                with st.expander(
                    f"{block.order + 1}. {block.kind.replace('_', ' ').title()} · {block.method.value}"
                ):
                    st.dataframe(
                        [
                            {
                                "Text": line.raw_text,
                                "Method": line.method.value,
                                "Recognition": line.confidence.recognition
                                if line.confidence
                                else None,
                                "Detection": line.confidence.detection
                                if line.confidence
                                else None,
                            }
                            for line in block.lines
                        ],
                        hide_index=True,
                    )
        with tables:
            if not page.tables:
                st.caption("No candidate tables were detected.")
            for index, table in enumerate(page.tables, 1):
                st.caption(f"Table {index} · {table.strategy.replace('_', ' ')}")
                width = max(len(row.cells) for row in table.rows)
                st.dataframe(
                    [
                        {
                            str(i + 1): (
                                row.cells[i].raw_text
                                if i < len(row.cells) and row.cells[i]
                                else ""
                            )
                            for i in range(width)
                        }
                        for row in table.rows
                    ],
                    hide_index=True,
                )
                st.download_button(
                    f"Download table {index} as CSV",
                    table_csv(table),
                    f"{stem}-page-{selected}-table-{index}.csv",
                    "text/csv",
                    key=f"table_csv_{document_key}_{selected}_{index}",
                    on_click="ignore",
                )


def _queue_action(action: str) -> None:
    st.session_state.processing_action = action


def _retriable(options, results):
    return [
        key
        for key in options
        if key in results and results[key].status in {Status.FAILED, Status.PARTIAL}
    ]


def processing_center() -> None:
    """Show current uploads, process requested entries and inspect the results."""
    page_header(
        "Processing Center",
        "Extraction and inspection",
        "Run invoice extraction, review the queue and trace values to their source.",
    )
    state = st.session_state
    documents = state.documents
    if not documents:
        empty_state(
            "Queue is empty",
            "Add documents in Document Upload to run Phase 2 extraction and invoice verification.",
        )
        return
    if "extraction_cache" not in state:
        state.extraction_cache = ExtractionCache()
    for name in ("extraction_results", "classifications", "semantic_results"):
        state.setdefault(name, {})
    results = state.extraction_results
    invoices = state.semantic_results
    classifications = state.classifications
    options = list(documents)
    metrics_placeholder = st.container()
    settings = _settings()

    def label(key):
        return f"{documents[key][0].filename} · {key[:8]}"

    for metadata, content in documents.values():
        if metadata.sha256 not in classifications:
            classifications[metadata.sha256] = classify_document(
                metadata.filename, content
            )

    section_header("Document queue")
    with surface("processing-filters"):
        query, status = st.columns([2, 1], gap="small")
        search = (
            query.text_input(
                "Search documents",
                placeholder="Filename or document ID",
                **remember("queue_query"),
            )
            .strip()
            .casefold()
        )
        states = ["All", "Pending", "Completed", "Partial", "Failed", "Needs review"]
        status_filter = status.selectbox(
            "Queue status", states, **remember("queue_status", states)
        )

    def matching_keys():
        reviews = state.get("reviews", {})
        return [
            key
            for key in options
            if (
                not search
                or search in label(key).casefold()
                or search in key.casefold()
            )
            and (
                status_filter == "All"
                or (
                    status_filter == "Needs review"
                    and key in reviews
                    and reviews[key].state.value == "needs_review"
                )
                or (results[key].status.value if key in results else "pending")
                == status_filter.lower()
            )
        ]

    visible = matching_keys()
    choices = st.multiselect(
        "Documents to process",
        visible,
        format_func=label,
        **remember("queue_selected", visible),
    )
    actions = st.container()
    action = state.pop("processing_action", None)
    failed = _retriable(options, results)
    queue = {"selected": choices, "all": options, "retry": failed}.get(action, ())
    if queue:
        limit = 8 if hosted_demo() else MAX_BATCH_DOCUMENTS
        pages = sum(
            min(settings.max_pages, documents[key][0].page_count or 1) for key in queue
        )
        if len(queue) > limit:
            st.error(f"Select at most {limit} documents per batch.")
        elif hosted_demo() and pages > 24:
            st.error(
                "Select at most 24 pages per hosted demo batch or lower the page limit."
            )
        else:
            run_status = st.status("Processing batch", expanded=False)
            bar = st.progress(0, text="Preparing documents")
            for index, key in enumerate(queue):
                metadata, content = documents[key]
                bar.progress(index / len(queue), text=f"Processing {metadata.filename}")

                def report(done, total, index=index, filename=metadata.filename):
                    bar.progress(
                        (index + done / total) / len(queue),
                        text=f"{filename} · page {done} of {total}",
                    )

                results[key] = state.extraction_cache.process(
                    metadata,
                    content,
                    settings,
                    progress=report,
                    retry=action == "retry",
                )
                invoices[key] = extract_invoice(results[key])
            bar.progress(1.0, text="Batch finished")
            run_status.update(
                label=f"Batch finished · {len(queue)} documents", state="complete"
            )

    with actions:
        left, center, right = st.columns(3)
        left.button(
            "Process selected",
            disabled=not choices,
            on_click=_queue_action,
            args=("selected",),
        )
        center.button(
            "Process all", type="primary", on_click=_queue_action, args=("all",)
        )
        right.button(
            "Retry failed or partial",
            disabled=not _retriable(options, results),
            on_click=_queue_action,
            args=("retry",),
        )
    for key, result in results.items():
        if key not in invoices:
            invoices[key] = extract_invoice(result)
    if results:
        register_reviews(results, invoices)
    visible = matching_keys()
    with metrics_placeholder:
        _metrics(len(documents), list(results.values()))
    rows = []
    for key in visible:
        metadata, _ = documents[key]
        classification = classifications[metadata.sha256]
        result = results.get(key)
        rows.append(
            {
                "Document": label(key),
                "Type": format_badge(metadata.format),
                "Pages": metadata.page_count or 1,
                "Classification": status_label(classification.type.value),
                "Methods": ", ".join(
                    sorted(
                        {
                            status_label(page.strategy.value)
                            for page in classification.pages
                        }
                    )
                ),
                "Status": status_badge(
                    result.status.value if result else Status.PENDING.value
                ),
                "Verification": status_badge(state.reviews[key].state.value)
                if key in state.get("reviews", {})
                else "—",
                "Duration": f"{result.statistics.duration_seconds:.2f} s"
                if result
                else "—",
                "Settings": "Changed"
                if result and result.settings != settings
                else "Current"
                if result
                else "—",
            }
        )
    if rows:
        st.table(rows)
    else:
        st.info("No documents match the queue filters.")
    if not results:
        return
    with st.expander("Processing batch downloads"):
        if st.button("Prepare batch ZIP"):
            try:
                archive = extraction_zip(
                    [
                        (documents[key][0].filename, result)
                        for key, result in results.items()
                    ]
                )
                st.download_button(
                    "Download batch ZIP",
                    archive,
                    "invoiceiq-extraction.zip",
                    "application/zip",
                    on_click="ignore",
                )
            except ValueError as exc:
                st.error(str(exc))
        if st.button("Prepare invoice batch exports"):
            batch = [
                (
                    documents[key][0].filename,
                    InvoiceResult(document=result, invoice=invoices[key]),
                )
                for key, result in results.items()
            ]
            try:
                st.download_button(
                    "Batch invoice JSON",
                    batch_json([result for _, result in batch]),
                    "invoiceiq-invoices.json",
                    "application/json",
                    on_click="ignore",
                )
                st.download_button(
                    "Invoice batch ZIP",
                    invoice_zip(batch),
                    "invoiceiq-invoices.zip",
                    "application/zip",
                    on_click="ignore",
                )
            except ValueError as exc:
                st.error(str(exc))
    section_header("Inspect extraction")
    key = st.selectbox(
        "Processed document",
        list(results),
        format_func=label,
        **remember("processed_document", list(results)),
    )
    _inspect(key, results[key], invoices[key])
