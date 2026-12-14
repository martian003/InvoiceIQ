"""Streamlit navigation, overview and document upload workflow."""

import json
from datetime import UTC, date, datetime

import streamlit as st

from invoiceiq.core.config import DEMO_DIR, MAX_FILE_BYTES, session_limits
from invoiceiq.core.exceptions import DocumentError
from invoiceiq.core.models import DocumentMetadata
from invoiceiq.ingestion.documents import inspect_document, sanitize_filename
from invoiceiq.registry.analytics import as_of_entries, by_currency, totals
from invoiceiq.registry.db import RegistryError
from invoiceiq.registry.repository import Filters
from invoiceiq.registry.seed import seed_demo
from invoiceiq.ui.analytics import analytics_page
from invoiceiq.ui.design import (
    apply_theme,
    empty_state,
    format_amount,
    format_badge,
    format_time,
    metrics,
    page_header,
    remember,
    section_header,
    section_label,
    status_badge,
    surface,
)
from invoiceiq.ui.outputs import reports_page
from invoiceiq.ui.preview import evict_preview, session_preview
from invoiceiq.ui.processing import (
    clear_processing,
    forget_processing,
    processing_center,
)
from invoiceiq.ui.quality import quality_page
from invoiceiq.ui.registry import registry_page
from invoiceiq.ui.registry_session import registry, storage_mode
from invoiceiq.ui.review import review_page

PRIMARY = (
    "Overview",
    "Document Upload",
    "Processing Center",
    "Review and Correction",
    "Data Quality",
    "Invoice Registry",
    "Expense Analytics",
)
_ICONS = {
    "Overview": "space_dashboard",
    "Document Upload": "upload_file",
    "Processing Center": "manufacturing",
    "Review and Correction": "fact_check",
    "Data Quality": "rule",
    "Invoice Registry": "folder_open",
    "Expense Analytics": "bar_chart",
    "Reports and Exports": "download",
}


def _nav_label(page: str) -> str:
    return f":material/{_ICONS[page]}: {page}"


def _manifest() -> dict:
    try:
        return json.loads((DEMO_DIR / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _accept(name: str, content: bytes) -> None:
    state = st.session_state
    max_bytes, max_documents = session_limits()
    try:
        if len(state.documents) >= max_documents:
            raise DocumentError(f"The session accepts up to {max_documents} documents.")
        if (
            sum(item.size_bytes for item, _ in state.documents.values()) + len(content)
            > max_bytes
        ):
            raise DocumentError(
                f"The session has reached its {max_bytes // 1024**2} MiB document limit."
            )
        metadata = inspect_document(name, content)
    except DocumentError as exc:
        state.feedback.append((False, f"{sanitize_filename(name)}: {exc}"))
        return
    state.documents[str(metadata.id)] = (metadata, content)
    state.setdefault("intake_originals", {})[str(metadata.id)] = (
        name,
        datetime.now(UTC),
    )
    state.feedback.append((True, f"{metadata.filename} passed file validation."))


def _accept_uploads() -> None:
    state = st.session_state
    state.feedback = []
    for upload in state[f"upload_{state.upload_epoch}"]:
        if upload.size > MAX_FILE_BYTES:
            state.feedback.append(
                (
                    False,
                    f"{sanitize_filename(upload.name)}: The file exceeds the 20 MiB upload limit.",
                )
            )
            continue
        _accept(upload.name, upload.getvalue())
    state.upload_epoch += 1


def _clear() -> None:
    st.session_state.documents.clear()
    evict_preview()
    st.session_state.pop("report_builder_result", None)
    st.session_state.pop("ui_preferences", None)
    st.session_state.pop("intake_originals", None)
    st.session_state.pop("registry_revisions", None)
    clear_processing()
    st.session_state.feedback.clear()
    st.session_state.upload_epoch += 1


def _open(page: str) -> None:
    st.session_state.workspace_page = page
    st.session_state.downstream_page = None


def _load_demo(records: dict, keys: list[str], *, deduplicate: bool = False) -> None:
    state = st.session_state
    state.feedback = []
    names = (
        {metadata.filename for metadata, _ in state.documents.values()}
        if deduplicate
        else set()
    )
    for key in keys:
        try:
            path = (DEMO_DIR / records[key]["document_path"]).resolve()
            if path.parent != (DEMO_DIR / "documents").resolve():
                raise OSError("Invalid demo document path.")
            if path.name in names:
                continue
            with path.open("rb") as file:
                _accept(path.name, file.read(MAX_FILE_BYTES + 1))
        except OSError:
            state.feedback.append((False, f"{key} is unavailable."))


def _demo_packet(records: dict) -> None:
    keys = [item for item in ("doc-0142", "doc-0012", "doc-0005") if item in records]
    if not keys:
        keys = list(records)[:3]
    _load_demo(records, keys, deduplicate=True)
    _open("Document Upload")


def overview(manifest: dict) -> None:
    """Show live intake, verification and saved operational work by scope."""
    documents = st.session_state.documents
    results = st.session_state.get("extraction_results", {})
    reviews = list(st.session_state.get("reviews", {}).values())
    pending = len(documents) - len(results)
    review_count = sum(
        row.state.value in {"needs_review", "under_review", "ready_for_approval"}
        for row in reviews
    )
    review_issues = [
        issue
        for row in reviews
        if row.report
        for issue in row.report.findings
        if issue.unresolved and issue.severity.value != "information"
    ]
    page_header(
        "InvoiceIQ",
        "Document operations",
        "Upload, verify and manage invoices in one operations workspace.",
    )
    with surface("workflow-banner"):
        context, upload, process = st.columns(
            [2.2, 1, 1], gap="small", vertical_alignment="center"
        )
        context.markdown(
            "**"
            + (
                "Start with invoice intake"
                if not documents
                else "Continue invoice processing"
                if pending
                else "Review your processed invoices"
            )
            + "**"
        )
        if not documents:
            context.caption(
                "Add a PDF or image to begin, or try the synthetic walkthrough below."
            )
        elif pending:
            context.caption(
                f"{pending} accepted document{'s' if pending != 1 else ''} in the processing queue."
            )
        else:
            context.caption(
                f"{review_count} invoice{'s' if review_count != 1 else ''} in verification."
            )
        upload.button(
            "Upload invoices",
            type="primary",
            icon=":material/upload_file:",
            on_click=_open,
            args=("Document Upload",),
            width="stretch",
        )
        process.button(
            "Processing queue",
            on_click=_open,
            args=("Processing Center",),
            width="stretch",
        )
    section_label("Current session")
    metrics(
        {
            "Uploaded": len(documents),
            "Processed": len(results),
            "Awaiting review": review_count,
            "Approved": sum(row.state.value == "approved" for row in reviews),
        }
    )
    left, right = st.columns([1.65, 1], gap="medium")
    with left, surface("recent-intake"):
        section_header("Recent documents")
        if documents:
            st.table(
                [
                    {
                        "Document": metadata.filename,
                        "Type": format_badge(metadata.format),
                        "Stage": status_badge(
                            results[key].status.value if key in results else "pending"
                        ),
                    }
                    for key, (metadata, _) in reversed(list(documents.items())[-5:])
                ]
            )
        else:
            st.caption("Accepted documents will appear here.")
    with right, surface("format-snapshot"):
        section_header("Queue and validation")
        current = {
            "Awaiting extraction": pending,
            "Partial or failed": sum(
                result.status.value in {"partial", "failed"}
                for result in results.values()
            ),
            "Open validation issues": len(review_issues),
            "With duplicate candidates": sum(
                bool(row.open_candidates) for row in reviews
            ),
        }
        st.table([{"Work item": key, "Count": value} for key, value in current.items()])
    actions = st.columns(3, gap="small")
    for panel, label, route in zip(
        actions,
        ("Review invoices", "Open registry", "View expense analytics"),
        ("Review and Correction", "Invoice Registry", "Expense Analytics"),
        strict=True,
    ):
        panel.button(label, on_click=_open, args=(route,), width="stretch")
    if not documents:
        records = {row["document_id"]: row for row in manifest.get("documents", [])}
        with surface("workflow-steps"):
            section_header(
                "Try a synthetic walkthrough",
                "Sample files exercise real extraction. Registry examples are seeded structured data.",
            )
            a, b, c = st.columns(3, gap="small")
            a.button(
                "Load synthetic demo documents",
                on_click=_demo_packet,
                args=(records,),
                disabled=not records,
                width="stretch",
            )
            if b.button("Initialize synthetic registry demonstration", width="stretch"):
                try:
                    count = seed_demo(registry(), DEMO_DIR)
                    st.session_state.registry_feedback = (
                        f"Added {count} synthetic records."
                    )
                    st.session_state.registry_route = "Invoice Registry"
                    st.rerun()
                except (RegistryError, OSError, ValueError) as exc:
                    st.error(str(exc))
            c.button(
                "Start with empty workspace",
                on_click=_open,
                args=("Document Upload",),
                width="stretch",
            )
            with st.expander("How the workflow works"):
                st.markdown(
                    "1. Upload invoices.\n2. Process the documents.\n3. Inspect extracted fields.\n4. Review validation issues.\n5. Correct and approve invoice data.\n6. Save invoices to the registry.\n7. Analyze expenses or export reports."
                )
    saved = None
    try:
        saved = registry(initialize=storage_mode() == "local")
        if saved:
            section_header(
                "Saved registry",
                "Persistent records"
                if storage_mode() == "local"
                else "Session registry records",
            )
            all_rows = saved.entries(Filters(archived="all"))
            current = as_of_entries(all_rows, date.today())
            metrics(
                {
                    "Saved invoices": len(all_rows),
                    "Outstanding": sum(
                        row.balance.outstanding is not None
                        and row.balance.outstanding > 0
                        for row in current
                    ),
                    "Overdue": sum(row.balance.overdue for row in current),
                }
            )
            balances = []
            for code, rows in by_currency(current).items():
                if code and (amount := totals(rows)["outstanding"]) is not None:
                    balances.append(
                        {
                            "Currency": code,
                            "Outstanding balance": format_amount(
                                amount, code, display_precision=True
                            ),
                        }
                    )
            with st.expander(
                "Saved activity and outstanding balances", expanded=bool(documents)
            ):
                if balances:
                    st.table(balances)
                if recent := saved.recent_activity():
                    st.table(recent)
                if not balances and not recent:
                    st.caption(
                        "Saved activity will appear once an invoice is added to the registry."
                    )
    except (RegistryError, OSError) as exc:
        st.warning(str(exc))
    events = sorted(
        (
            (event.timestamp, row.filename, event.action)
            for row in reviews
            for event in row.history
        ),
        reverse=True,
    )[:5]
    if events:
        with st.expander("Recent session review actions"):
            st.table(
                [
                    {
                        "Document": name,
                        "Action": action.replace("_", " ").title(),
                        "When": format_time(stamp),
                    }
                    for stamp, name, action in events
                ]
            )


def _show_preview(metadata: DocumentMetadata, content: bytes) -> None:
    left, right = st.columns([1, 2])
    with left, st.container(border=True):
        st.markdown("#### File details")
        st.success("File validation passed")
        st.write(f"**Format** {metadata.format.upper()}")
        st.write(f"**Size** {metadata.size_bytes:,} bytes")
        if metadata.page_count:
            st.write(f"**Pages** {metadata.page_count}")
        if metadata.width:
            st.write(f"**Dimensions** {metadata.width} × {metadata.height} px")
        with st.expander("Identifiers"):
            st.caption("Document ID")
            st.code(str(metadata.id), language=None)
            st.caption("SHA-256")
            st.code(metadata.sha256, language=None)
    with right, st.container(border=True):
        st.markdown("#### Preview")
        page = 1
        if metadata.page_count and metadata.page_count > 1:
            page = st.number_input(
                "PDF page", 1, metadata.page_count, 1, key=f"page_{metadata.id}"
            )
        try:
            st.image(session_preview(metadata, content, page), width="stretch")
        except DocumentError as exc:
            st.error(str(exc))


def upload_page(manifest: dict) -> None:
    """Accept local or synthetic files, and manage the current session."""
    page_header(
        "Document Upload",
        "Intake workspace",
        "Add invoices to this session and verify their previews before extraction.",
    )
    drop, requirements = st.columns([2, 1], gap="medium")
    with drop, st.container(border=True, key="intake-drop"):
        st.subheader("Add documents")
        st.file_uploader(
            "Drop invoice documents here",
            type=["pdf", "png", "jpg", "jpeg"],
            accept_multiple_files=True,
            key=f"upload_{st.session_state.upload_epoch}",
            on_change=_accept_uploads,
            max_upload_size=20,
        )
    with requirements, st.container(border=True, key="intake-requirements"):
        st.subheader("Intake requirements")
        st.markdown("**PDF, PNG, JPG and JPEG**")
        max_bytes, max_documents = session_limits()
        st.caption(
            f"20 MiB per file · {max_bytes // 1024**2} MiB and {max_documents} documents per session · up to 50 PDF pages per file"
        )
        st.caption("Documents stay in this session. Encrypted PDFs are rejected.")
    records = {entry["document_id"]: entry for entry in manifest.get("documents", [])}
    if records:
        with st.expander("Synthetic sample library"):
            options = st.multiselect(
                "Demo documents",
                list(records),
                placeholder="Choose synthetic invoices",
                format_func=lambda key: (
                    f"{key} · {records[key]['format'].replace('_', ' ')}"
                ),
                **remember("intake_examples", list(records)),
            )
            if st.button("Add demo documents", disabled=not options):
                _load_demo(records, options)
    successes = [message for accepted, message in st.session_state.feedback if accepted]
    if len(successes) == 1:
        st.success(successes[0])
    elif successes:
        st.success(f"{len(successes)} documents passed file validation.")
    for accepted, message in st.session_state.feedback:
        if not accepted:
            st.error(message)

    section_header("Accepted documents")
    documents = st.session_state.documents
    if not documents:
        empty_state(
            "No accepted documents",
            "Drop a file above or open the synthetic sample library.",
        )
        return
    action, note = st.columns([1, 2], vertical_alignment="center")
    action.button(
        "Proceed to Processing Center",
        type="primary",
        on_click=_open,
        args=("Processing Center",),
    )
    note.caption("Choose files and run extraction from the processing queue.")
    st.table(
        [
            {
                "File": item.filename,
                "Type": format_badge(item.format),
                "Size": f"{item.size_bytes / 1024:,.1f} KiB",
                "Pages": item.page_count or (1 if item.format != "pdf" else "—"),
                "Validation": status_badge("passed"),
            }
            for item, _ in documents.values()
        ]
    )
    selected = st.selectbox(
        "Document to preview",
        list(documents),
        format_func=lambda key: f"{documents[key][0].filename} · {key[:8]}",
        **remember("intake_preview", list(documents)),
    )
    remove, clear, _ = st.columns([1, 1, 2])
    if remove.button("Remove selected"):
        metadata, _ = documents.pop(selected)
        st.session_state.pop("report_builder_result", None)
        st.session_state.get("intake_originals", {}).pop(selected, None)
        st.session_state.get("registry_revisions", {}).pop(selected, None)
        evict_preview(metadata.sha256)
        forget_processing(selected, metadata.sha256)
        st.session_state.feedback.clear()
        st.rerun()
    has_draft = any(
        draft.get("fields") or draft.get("resets") or draft.get("rows") is not None
        for draft in st.session_state.get("review_drafts", {}).values()
    )
    confirm = not has_draft or clear.checkbox("Discard unsaved review edits")
    clear.button(
        "Clear session",
        on_click=_clear,
        disabled=not confirm,
        help="Clear working documents and drafts. Saved registry entries remain.",
    )
    _show_preview(*documents[selected])


def run() -> None:
    """Initialize session state and serve the light workspace."""
    st.set_page_config(page_title="InvoiceIQ", page_icon="▤", layout="wide")
    apply_theme()
    for key, default in {"documents": {}, "feedback": [], "upload_epoch": 0}.items():
        st.session_state.setdefault(key, default)
    if route := st.session_state.pop("registry_route", None):
        _open(route)
    with st.sidebar:
        with st.container(key="navigation-brand"):
            st.markdown(
                '<div class="iq-brand"><span class="iq-mark">▤</span><span class="iq-name">InvoiceIQ</span></div>',
                unsafe_allow_html=True,
            )
            st.caption("Invoice operations")
        section_label("Workspace")
        main = st.radio(
            "Workspace",
            PRIMARY,
            key="workspace_page",
            label_visibility="collapsed",
            format_func=_nav_label,
            on_change=lambda: st.session_state.update(downstream_page=None),
        )
        section_label("Output")
        downstream = st.radio(
            "Output",
            ("Reports and Exports",),
            format_func=_nav_label,
            index=None,
            key="downstream_page",
            label_visibility="collapsed",
            on_change=lambda: st.session_state.update(workspace_page=None),
        )
        st.divider()
        st.caption(
            "Local persistent storage"
            if storage_mode() == "local"
            else "Isolated demo session"
        )
        st.caption(f"{len(st.session_state.documents)} accepted files")
    page = downstream or main or "Overview"
    if page == "Overview":
        overview(_manifest())
    elif page == "Document Upload":
        upload_page(_manifest())
    elif page == "Processing Center":
        processing_center()
    elif page == "Review and Correction":
        review_page()
    elif page == "Data Quality":
        quality_page()
    elif page == "Invoice Registry":
        registry_page()
    elif page == "Expense Analytics":
        analytics_page()
    else:
        reports_page()
