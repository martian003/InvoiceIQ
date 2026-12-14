"""Human review workspace using session drafts and explicit approval actions."""

from collections.abc import Callable
from decimal import Decimal

import pandas as pd
import streamlit as st

from invoiceiq.core.exceptions import DocumentError
from invoiceiq.ingestion.documents import inspect_document
from invoiceiq.registry.db import RegistryError
from invoiceiq.semantic.models import InvoiceField
from invoiceiq.ui.design import (
    empty_state,
    format_amount,
    format_date,
    format_time,
    metrics,
    page_header,
    remember,
    section_header,
    status_badge,
    surface,
)
from invoiceiq.ui.invoice_inspection import SECTIONS, draw_field
from invoiceiq.ui.preview import session_preview
from invoiceiq.ui.processing import _draw_boxes
from invoiceiq.ui.registry import save_review
from invoiceiq.ui.registry_session import registry
from invoiceiq.ui.review_session import refresh_workspace_duplicates, review_records
from invoiceiq.validation.exports import (
    audit_json,
    corrected_items,
    corrected_json,
    duplicate_json,
    review_zip,
    reviewed_summary,
    validation_csv,
    validation_json,
)
from invoiceiq.validation.models import Severity
from invoiceiq.validation.review import (
    ReviewError,
    ReviewRecord,
    ReviewState,
    approve,
    begin,
    decide_duplicate,
    note_review,
    ready,
    reject,
    reopen,
    revalidate,
    save,
)

_GROUPS = {
    **SECTIONS,
    "Financial summary": (
        *SECTIONS["Financial summary"],
        "taxable_amount",
        "discount_rate",
        "sum_line_amounts",
    ),
    "Tax breakdown": (
        *SECTIONS["Tax breakdown"],
        *(
            f"{key}_{suffix}"
            for key in ("gst", "cgst", "sgst", "igst", "vat", "total_tax")
            for suffix in ("rate", "base")
        ),
    ),
}
_ITEM_KEYS = (
    "description",
    "sku",
    "quantity",
    "unit",
    "currency",
    "unit_price",
    "extended_price",
    "discount",
    "discount_rate",
    "tax_rate",
    "tax_amount",
    "total",
)


def value_text(field: InvoiceField | None) -> str:
    """Represent a nullable field without precision loss."""
    return str(field.value) if field and field.value is not None else ""


def _name(key: str) -> str:
    return key.replace("_", " ").title()


def _act(function: Callable, *args, **kwargs) -> None:
    try:
        function(*args, **kwargs)
        refresh_workspace_duplicates(review_records())
    except ReviewError as exc:
        st.error(str(exc))
    else:
        st.rerun()


def _draft(record: ReviewRecord) -> dict:
    drafts = st.session_state.setdefault("review_drafts", {})
    if record.id not in drafts or drafts[record.id]["version"] != record.version:
        revision = drafts.get(record.id, {}).get("revision", 0) + 1
        drafts[record.id] = {
            "version": record.version,
            "revision": revision,
            "fields": {},
            "resets": set(),
            "rows": None,
            "policy": record.explicit_policy,
            "absent": record.absent_confirmed,
        }
    return drafts[record.id]


def _clear_draft(record: ReviewRecord) -> None:
    draft = _draft(record)
    draft["version"] = -1
    bases = st.session_state.get("review_editor_bases", {})
    for marker in [
        key for key in bases if key.startswith(f"review_items_{record.id}_")
    ]:
        del bases[marker]


def _save(record: ReviewRecord, draft: dict) -> None:
    save(
        record,
        draft["fields"],
        draft["rows"],
        resets=tuple(draft["resets"]),
        policy=draft["policy"],
        absent=draft["absent"],
    )
    _clear_draft(record)


def _filters(records: list[ReviewRecord]) -> list[ReviewRecord]:
    vendors = sorted(
        {
            name
            for record in records
            if (name := value_text(record.current.fields.get("vendor_name")))
        }
    )
    documents = sorted({record.document_type for record in records})
    a, b, c = st.columns(3)
    search = (
        a.text_input(
            "Search review queue", placeholder="Filename, invoice number, vendor"
        )
        .casefold()
        .strip()
    )
    vendor = b.selectbox("Vendor", ["All", *vendors])
    kind = c.selectbox(
        "Document type",
        ["All", *documents],
        format_func=lambda value: value.replace("_", " ").title(),
    )
    a, b, c, d = st.columns(4)
    state = a.selectbox(
        "Review status",
        ["All", *(state.value for state in ReviewState)],
        format_func=_name,
    )
    severity = b.selectbox(
        "Severity",
        ["All", *(severity.value for severity in Severity)],
        format_func=_name,
    )
    duplicate = c.selectbox(
        "Duplicates", ["All", "Open candidates", "Confirmed", "No open candidates"]
    )
    order = d.selectbox("Sort by", ["Most recent", "Most unresolved", "Vendor"])
    visible = []
    for record in records:
        name = value_text(record.current.fields.get("vendor_name"))
        tokens = (
            record.filename,
            record.id,
            name,
            value_text(record.current.fields.get("invoice_number")),
        )
        active = (
            {
                issue.severity.value
                for issue in record.report.findings
                if issue.unresolved
            }
            if record.report
            else set()
        )
        if (
            search
            and not any(search in token.casefold() for token in tokens)
            or vendor != "All"
            and name != vendor
            or kind != "All"
            and record.document_type != kind
            or state != "All"
            and record.state != state
            or severity != "All"
            and severity not in active
            or duplicate == "Open candidates"
            and not record.open_candidates
            or duplicate == "Confirmed"
            and record.state != ReviewState.DUPLICATE
            or duplicate == "No open candidates"
            and record.open_candidates
        ):
            continue
        visible.append(record)
    if order == "Vendor":
        return sorted(
            visible,
            key=lambda record: value_text(
                record.current.fields.get("vendor_name")
            ).casefold(),
        )
    return sorted(
        visible,
        key=lambda record: (
            record.pending_count if order == "Most unresolved" else record.processed_at
        ),
        reverse=True,
    )


def _preview(record: ReviewRecord) -> None:
    accepted = st.session_state.documents.get(record.id)
    if accepted is None:
        try:
            current = registry(initialize=False)
            source = current.original_file(record.id) if current else None
            if source:
                filename, content = source
                accepted = (inspect_document(filename, content), content)
        except (RegistryError, DocumentError) as exc:
            st.warning(str(exc))
    if accepted is None:
        st.info(
            "Original document unavailable. Saved field provenance remains in the review."
        )
        return
    metadata, content = accepted
    result = st.session_state.get("extraction_results", {}).get(record.id)
    sources = {
        key: field.source
        for key, field in record.current.fields.items()
        if field.source
    }
    sources.update(
        {
            f"items.{index}.{key}": field.source
            for index, item in enumerate(record.current.items)
            for key, field in item.fields.items()
            if field.source
        }
    )
    selector = f"review_source_{record.id}"
    page_key = f"review_page_{record.id}"
    pages = metadata.page_count or 1

    def jump():
        source = sources.get(st.session_state[selector])
        if source and 1 <= source.page <= pages:
            st.session_state[page_key] = source.page

    field = st.selectbox(
        "Source field",
        list(sources),
        index=None,
        key=selector,
        on_change=jump,
        format_func=_name,
    )
    section_header("Original document")
    page = st.number_input("Source page", 1, pages, key=page_key)
    with st.expander("Preview tools"):
        zoom = st.slider(
            "Preview width", 300, 950, 550, 50, key=f"review_zoom_{record.id}"
        )
        overlay = st.checkbox(
            "Show text regions", False, key=f"review_overlay_{record.id}"
        )
        low = st.checkbox(
            "Mark low OCR confidence",
            True,
            key=f"review_low_{record.id}",
            disabled=not overlay,
        )
    source = sources.get(field)
    try:
        image = session_preview(metadata, content, page)
        current_page = (
            next(
                (item for item in result.pages if item.classification.number == page),
                None,
            )
            if result
            else None
        )
        if current_page and overlay:
            image = _draw_boxes(image, current_page, 0.8 if low else None)
        if current_page and source and source.page == page:
            image = draw_field(image, source, current_page.classification)
        st.image(image, width="stretch" if zoom == 550 else zoom)
    except DocumentError as exc:
        st.error(str(exc))
    if source:
        st.caption(
            f"Page {source.page} · {source.method.value} · {source.label or 'context'}"
        )
        st.text(source.source_text or source.raw)
        st.caption(f"Heuristic ranking {source.score:g}/100")
        if source.ocr_confidence is not None:
            st.caption(f"OCR recognition {source.ocr_confidence:.1%}")


def _fields(record: ReviewRecord, draft: dict, editable: bool) -> None:
    original = record.original
    sections = list(_GROUPS) + ["Billing and shipping"]
    section = st.selectbox(
        "Field section", sections, **remember(f"review_section_{record.id}", sections)
    )
    keys = (
        ("billing_address", "shipping_address")
        if section == "Billing and shipping"
        else tuple(
            key
            for key in _GROUPS[section]
            if key not in {"billing_address", "shipping_address"}
        )
    )
    active = (
        {
            issue.field
            for issue in record.report.findings
            if issue.unresolved and issue.severity != Severity.INFORMATION
        }
        if record.report
        else set()
    )
    for key in keys:
        field = record.current.fields.get(key)
        before = value_text(original.fields.get(key))
        value = draft["fields"].get(
            key, before if key in draft["resets"] else value_text(field)
        )
        widget_key = f"review_field_{record.id}_{draft['revision']}_{key}"

        def persist(key=key, widget_key=widget_key):
            draft["fields"][key] = st.session_state[widget_key]
            draft["resets"].discard(key)

        a, b = st.columns([1, 1.35])
        a.markdown(f"**{_name(key)}**")
        a.caption("Originally extracted")
        original_value = original.fields[key].value if key in original.fields else None
        shown = (
            format_amount(original_value)
            if isinstance(original_value, Decimal)
            else format_date(original_value)
            if key in {"invoice_date", "due_date"}
            else before or "—"
        )
        a.text(shown)
        if field and field.source:
            a.caption(f"Source page {field.source.page}")
            if field.source.ocr_confidence is not None:
                a.caption(
                    f"OCR {field.source.ocr_confidence:.1%} · ranked {field.source.score:g}/100"
                )
        if key in active:
            a.markdown(":orange-badge[Validation issue]")
        elif field is not None and field.status.value in {
            "missing",
            "ambiguous",
            "low_confidence",
            "requires_review",
        }:
            a.markdown(status_badge(field.status.value))
        if key in record.confirmed_fields:
            a.markdown(":blue-badge[Confirmed by reviewer]")
        if field and field.warnings:
            a.caption(" ".join(field.warnings))
        widget = b.text_area if key.endswith("address") else b.text_input
        widget(
            f"Current {_name(key).lower()}",
            value=value,
            key=widget_key,
            disabled=not editable,
            on_change=persist if editable else None,
        )
        if field and field.alternatives:
            with b.expander("Alternative values"):
                for index, alternative in enumerate(field.alternatives):
                    st.text(alternative.raw)
                    st.caption(
                        f"Page {alternative.page} · Ranking {alternative.score:g}/100"
                    )
                    if editable and alternative.value is not None:

                        def use_candidate(
                            value=str(alternative.value), key=key, widget_key=widget_key
                        ):
                            draft["fields"][key] = value
                            draft["resets"].discard(key)
                            st.session_state[widget_key] = value

                        st.button(
                            "Use candidate",
                            key=f"candidate_{record.id}_{key}_{index}",
                            on_click=use_candidate,
                        )
        if editable and value != before:

            def reset(key=key, widget_key=widget_key, before=before):
                draft["resets"].add(key)
                draft["fields"].pop(key, None)
                st.session_state[widget_key] = before

            b.button(
                "Reset field", key=f"review_reset_{record.id}_{key}", on_click=reset
            )
        st.divider()


def _item_rows(record: ReviewRecord, draft: dict, editable: bool) -> None:
    identity = f"review_items_{record.id}_{draft['revision']}"
    defaults = [
        (index, {key: value_text(item.fields.get(key)) for key in _ITEM_KEYS})
        for index, item in enumerate(record.current.items)
    ]
    if not editable:
        st.dataframe([values for _, values in defaults], hide_index=True)
        return
    bases = st.session_state.setdefault("review_editor_bases", {})
    if identity not in st.session_state or identity not in bases:
        bases[identity] = draft["rows"] if draft["rows"] is not None else defaults
    initial = bases[identity]
    frame = pd.DataFrame(
        [
            {"_row": str(index) if index is not None else "", **values}
            for index, values in initial
        ],
        columns=["_row", *_ITEM_KEYS],
        dtype="string",
    )
    editor = st.data_editor(
        frame,
        key=identity,
        num_rows="dynamic",
        hide_index=True,
        disabled=["_row"],
        column_config={
            "_row": None,
            **{key: st.column_config.TextColumn(_name(key)) for key in _ITEM_KEYS},
        },
        width="stretch",
    )
    rows = []
    for values in editor.fillna("").to_dict("records"):
        token = values.pop("_row", "")
        if token or any(values.values()):
            rows.append((int(token) if token else None, values))
    if rows != defaults:
        draft["rows"] = rows
    elif draft["rows"] is not None:
        draft["rows"] = None
    st.caption(
        "Enter amounts as text to preserve Decimal precision. Use the table controls to add or remove rows."
    )


def _policy(record: ReviewRecord, draft: dict, editable: bool) -> None:
    policy = draft["policy"]
    stamp = f"{record.id}_{draft['revision']}"
    conventions = {None: "Unknown", True: "Includes tax", False: "Excludes tax"}
    a, b = st.columns(2)
    pricing = a.selectbox(
        "Unit prices",
        list(conventions),
        index=list(conventions).index(policy.pricing),
        format_func=conventions.get,
        disabled=not editable,
        key=f"pricing_{stamp}",
    )
    gross = b.selectbox(
        "Line totals",
        list(conventions),
        index=list(conventions).index(policy.line_totals_include_tax),
        format_func=conventions.get,
        disabled=not editable,
        key=f"gross_{stamp}",
    )
    options = {
        "discount",
        "shipping",
        "additional_charges",
        "total_tax",
        "amount_paid",
        "line_discount",
        "line_tax_amount",
    }
    zeros = st.multiselect(
        "Treat omitted amounts as zero under the invoice convention",
        sorted(options),
        default=sorted(policy.absent_zero),
        format_func=_name,
        disabled=not editable,
        key=f"zeros_{stamp}",
    )
    order = {None: "Unknown", True: "Before tax", False: "After tax"}
    a, b, c = st.columns(3)
    discount_before = a.selectbox(
        "Invoice discount timing",
        list(order),
        index=list(order).index(policy.discount_before_tax),
        format_func=order.get,
        key=f"discount_timing_{stamp}",
        disabled=not editable,
    )
    discount_basis = b.selectbox(
        "Invoice percentage discount basis",
        ["net", "gross"],
        index=["net", "gross"].index(policy.discount_basis),
        key=f"discount_basis_{stamp}",
        disabled=not editable,
    )
    tolerances = sorted(
        {
            Decimal(0),
            Decimal("0.01"),
            Decimal("0.02"),
            Decimal("0.05"),
            Decimal("0.1"),
            policy.rounding,
        }
    )
    rounding = c.selectbox(
        "Amount tolerance",
        tolerances,
        index=tolerances.index(policy.rounding),
        key=f"rounding_{stamp}",
        disabled=not editable,
    )
    taxable_charges = st.multiselect(
        "Charges included in the taxable base",
        ["shipping", "additional_charges"],
        default=list(policy.taxable_charges),
        format_func=_name,
        key=f"taxable_{stamp}",
        disabled=not editable,
    )
    columns = st.columns(5)
    flags = {
        name: panel.checkbox(
            label,
            value=getattr(policy, name),
            disabled=not editable,
            key=f"{name}_{stamp}",
        )
        for (name, label), panel in zip(
            {
                "require_customer": "Customer",
                "require_subtotal": "Subtotal",
                "require_tax": "Tax",
                "require_vendor_tax_id": "Tax ID",
                "require_items": "Items",
            }.items(),
            columns,
            strict=True,
        )
    }
    verified = st.multiselect(
        "Confirmed absent on the original document",
        sorted(record.current.fields),
        default=sorted(set(record.current.fields) & draft["absent"]),
        format_func=_name,
        disabled=not editable,
        key=f"absent_{stamp}",
    )
    draft["policy"] = policy.model_copy(
        update={
            "pricing": pricing,
            "line_totals_include_tax": gross,
            "absent_zero": frozenset(zeros),
            "discount_before_tax": discount_before,
            "discount_basis": discount_basis,
            "rounding": rounding,
            "taxable_charges": tuple(taxable_charges),
            **flags,
        }
    )
    draft["absent"] = frozenset(verified)


def _issues(record: ReviewRecord, records: dict[str, ReviewRecord]) -> None:
    if record.report:
        unresolved = [
            issue
            for issue in record.report.findings
            if issue.unresolved and issue.severity != Severity.INFORMATION
        ]
        findings = (
            unresolved
            if not st.checkbox("Show all rule outcomes", key=f"all_rules_{record.id}")
            else record.report.findings
        )
        if not findings:
            st.success("No actionable validation issues.")
        rank = {
            Severity.CRITICAL: 0,
            Severity.ERROR: 1,
            Severity.WARNING: 2,
            Severity.INFORMATION: 3,
        }
        for index, issue in enumerate(
            sorted(findings, key=lambda value: rank[value.severity])
        ):
            st.markdown(
                f"**{issue.name}** · {status_badge(issue.status.value)} · {_name(issue.severity.value)}"
            )
            st.write(issue.explanation)
            if issue.observed is not None or issue.expected is not None:
                a, b, c = st.columns(3, gap="small")
                for panel, label, value in (
                    (a, "Observed", issue.observed),
                    (b, "Calculated", issue.expected),
                    (c, "Difference", issue.difference),
                ):
                    panel.caption(label)
                    panel.text(
                        format_amount(value)
                        if isinstance(value, Decimal)
                        else str(value)
                        if value is not None
                        else "—"
                    )
            if issue.field:
                st.caption(
                    f"{_name(issue.field)}"
                    + (f" · Page {issue.source.page}" if issue.source else "")
                )
            if (
                issue.field
                and issue.source
                and record.id in st.session_state.documents
                and (
                    (source_field := record.current.fields.get(issue.field)) is not None
                    and source_field.source is not None
                )
            ):

                def find_source(field=issue.field, page=issue.source.page):
                    st.session_state[f"review_source_{record.id}"] = field
                    st.session_state[f"review_page_{record.id}"] = page

                st.button(
                    "Highlight source",
                    on_click=find_source,
                    key=f"review_issue_{record.id}_{index}_{issue.rule_id}_{issue.field}",
                )
            if issue.unresolved:
                st.caption(issue.action)
    st.subheader("Duplicate candidates")
    if not record.duplicates or not record.duplicates.candidates:
        st.caption(
            "No candidate in the current session."
            if not record.duplicates
            else _name(record.duplicates.classification)
        )
    for candidate in record.duplicates.candidates if record.duplicates else []:
        peer = records.get(candidate.document_id)
        with st.expander(peer.filename if peer else candidate.document_id):
            st.markdown(f"**{_name(candidate.classification)}**")
            st.write(candidate.explanation)
            st.caption(" · ".join(candidate.criteria))
            if candidate.indicators:
                st.caption(
                    " · ".join(
                        f"{_name(key)} {value:g}/100"
                        for key, value in candidate.indicators.items()
                    )
                )
            if peer:
                st.table(
                    [
                        {
                            "Field": _name(name),
                            "Current invoice": value_text(
                                record.current.fields.get(name)
                            ),
                            "Candidate": value_text(peer.current.fields.get(name)),
                        }
                        for name in (
                            "invoice_number",
                            "invoice_date",
                            "vendor_name",
                            "currency",
                            "grand_total",
                        )
                    ]
                )
            for conflict in candidate.conflicts:
                st.warning(conflict)
            peer_state = record.decisions.get(candidate.document_id)
            if peer_state:
                st.caption(f"Decision · {peer_state.title()}")
            elif record.state == ReviewState.UNDER:
                suffix = f"{record.id}_{candidate.document_id}_{len(record.history)}"
                why = st.text_input("Duplicate decision reason", key=f"why_{suffix}")
                confirmed = st.checkbox(
                    "Confirm duplicate decision", key=f"confirm_{suffix}"
                )
                a, b = st.columns(2)
                if a.button(
                    "Confirm duplicate",
                    key=f"duplicate_{suffix}",
                    disabled=not confirmed,
                ):
                    _act(
                        decide_duplicate,
                        record,
                        candidate.document_id,
                        confirm=True,
                        reason=why,
                    )
                if b.button(
                    "Dismiss candidate", key=f"dismiss_{suffix}", disabled=not confirmed
                ):
                    _act(
                        decide_duplicate,
                        record,
                        candidate.document_id,
                        confirm=False,
                        reason=why,
                    )


def _actions(record: ReviewRecord, draft: dict) -> None:
    key = f"{record.id}_{len(record.history)}"
    if record.state in {ReviewState.VALIDATED, ReviewState.NEEDS, ReviewState.FAILED}:
        if st.button("Start review", type="primary", key=f"begin_{key}"):
            _act(begin, record)
    elif record.state in {ReviewState.UNDER, ReviewState.READY}:
        a, b, c = st.columns(3)
        if a.button(
            "Save changes",
            type="primary",
            disabled=record.state != ReviewState.UNDER,
            key=f"save_{key}",
        ):
            _act(_save, record, draft)
        if b.button("Re-run validation", key=f"revalidate_{key}"):
            _act(revalidate, record)
        if c.button(
            "Mark ready", disabled=record.state != ReviewState.UNDER, key=f"ready_{key}"
        ):
            if (
                draft["fields"]
                or draft["resets"]
                or draft["rows"] is not None
                or draft["policy"] != record.explicit_policy
                or draft["absent"] != record.absent_confirmed
            ):
                st.warning(
                    "Save or discard the draft before marking the invoice ready."
                )
            else:
                _act(ready, record)
        with st.expander("Review decisions"):
            reason = st.text_input(
                "Decision or override reason", key=f"reason_{key}", max_chars=1500
            )
            confirmed = st.checkbox("Confirm the selected decision", key=f"agree_{key}")
            if st.button(
                "Approve reviewed data",
                disabled=record.state != ReviewState.READY or not confirmed,
                key=f"approve_{key}",
            ):
                _act(approve, record, confirmed=confirmed, reason=reason)
            if st.button("Reject invoice", disabled=not confirmed, key=f"reject_{key}"):
                _act(reject, record, confirmed=confirmed, reason=reason)
            st.caption("Approval applies to the reviewed invoice data.")
        if record.state == ReviewState.UNDER:
            with st.expander("Discard draft"):
                confirmed = st.checkbox(
                    "Discard unsaved edits", key=f"discard_confirm_{key}"
                )
                if st.button(
                    "Discard changes", disabled=not confirmed, key=f"discard_{key}"
                ):
                    _clear_draft(record)
                    st.rerun()
    if record.state in {
        ReviewState.APPROVED,
        ReviewState.REJECTED,
        ReviewState.DUPLICATE,
        ReviewState.READY,
    } and st.button("Reopen review", key=f"reopen_{key}"):
        _act(reopen, record)
    note = st.text_input("Review note", max_chars=1500, key=f"note_{key}")
    if st.button("Add note", key=f"add_note_{key}", disabled=not note.strip()):
        _act(note_review, record, note)


def _downloads(record: ReviewRecord, visible: list[ReviewRecord]) -> None:
    artifacts = (
        ("Validation CSV", validation_csv(record), "validation.csv", "text/csv"),
        (
            "Validation JSON",
            validation_json(record),
            "validation.json",
            "application/json",
        ),
        (
            "Corrected invoice JSON",
            corrected_json(record),
            "invoice.json",
            "application/json",
        ),
        (
            "Reviewed summary CSV",
            reviewed_summary(visible),
            "review-summary.csv",
            "text/csv",
        ),
        ("Corrected line items CSV", corrected_items(record), "lines.csv", "text/csv"),
        (
            "Duplicate report JSON",
            duplicate_json(record),
            "duplicates.json",
            "application/json",
        ),
        ("Audit JSON", audit_json(record), "audit.json", "application/json"),
    )
    for label, data, name, mime in artifacts:
        st.download_button(label, data, name, mime, on_click="ignore")
    if st.button("Prepare batch review ZIP"):
        try:
            st.download_button(
                "Download batch review ZIP",
                review_zip(visible),
                "invoiceiq-review.zip",
                "application/zip",
                on_click="ignore",
            )
        except ValueError as exc:
            st.error(str(exc))


def review_page() -> None:
    """Render the searchable review queue and selected invoice workspace."""
    page_header(
        "Review and Correction",
        "Invoice verification",
        "Resolve validation issues against the source, record changes and approve reviewed data.",
    )
    records = review_records()
    if not records:
        empty_state(
            "Nothing to review",
            "Process an accepted document to create its validation report.",
        )
        return
    metrics(
        {
            "In workspace": len(records),
            "Needs review": sum(
                row.state == ReviewState.NEEDS for row in records.values()
            ),
            "Under review": sum(
                row.state == ReviewState.UNDER for row in records.values()
            ),
            "Approved": sum(
                row.state == ReviewState.APPROVED for row in records.values()
            ),
        }
    )
    section_header("Review queue")
    with surface("review-filters"):
        visible = _filters(list(records.values()))
    if not visible:
        st.info("No invoices match the review filters.")
        return
    st.table(
        [
            {
                "Document": row.filename,
                "Vendor": value_text(row.current.fields.get("vendor_name")),
                "Amount": format_amount(row.current.fields["grand_total"].value)
                if row.current.fields.get("grand_total")
                and isinstance(row.current.fields["grand_total"].value, Decimal)
                else value_text(row.current.fields.get("grand_total")) or "—",
                "Currency": value_text(row.current.fields.get("currency")),
                "Review": status_badge(row.state.value),
                "Issues": row.pending_count,
                "Processed": format_time(row.processed_at),
            }
            for row in visible
        ]
    )
    ids = [row.id for row in visible]
    wanted = st.session_state.pop("registry_review_selection", None)
    if wanted in ids:
        st.session_state.ui_pref_review_invoice = wanted
    key = st.selectbox(
        "Invoice to review",
        ids,
        **remember("review_invoice", ids),
        format_func=lambda key: f"{records[key].filename} · {key[:8]}",
    )
    record = records[key]
    section_header("Invoice workstation")
    st.markdown(
        f"**{record.filename}** · {status_badge(record.state.value)} · Version {record.version}"
    )
    draft = _draft(record)
    editable = record.state == ReviewState.UNDER
    workflow_actions = st.container()
    left, right = st.columns([0.47, 0.53], gap="medium")
    with left, st.container(border=True, key="inspection-preview"):
        _preview(record)
    with right:
        details, items, issues, policy = st.tabs(
            ["Fields", "Line items", "Validation", "Policy"]
        )
        with details:
            _fields(record, draft, editable)
        with items:
            _item_rows(record, draft, editable)
        with issues:
            _issues(record, records)
        with policy:
            _policy(record, draft, editable)
    with workflow_actions:
        if editable and (
            draft["fields"]
            or draft["resets"]
            or draft["rows"] is not None
            or draft["policy"] != record.explicit_policy
            or draft["absent"] != record.absent_confirmed
        ):
            st.warning(
                "Unsaved changes are in your session draft. Save them before marking this invoice ready."
            )
        _actions(record, draft)
        save_review(record)
    with st.expander("Audit history"):
        if record.history:
            event = st.selectbox(
                "Event",
                range(len(record.history) - 1, -1, -1),
                format_func=lambda index: (
                    f"{record.history[index].timestamp.strftime('%Y-%m-%d %H:%M:%S UTC')} · {_name(record.history[index].action)}"
                ),
                key=f"audit_{record.id}",
            )
            selected = record.history[event]
            st.caption(
                f"{selected.reviewer} · Version {selected.version} · {_name(selected.previous_state)} → {_name(selected.current_state)}"
            )
            for text in (selected.note, selected.reason):
                if text:
                    st.text(text)
            if selected.changes:
                st.dataframe(
                    [
                        {
                            "Field": field,
                            **{
                                key: str(value) if value is not None else ""
                                for key, value in change.items()
                            },
                        }
                        for field, change in selected.changes.items()
                    ],
                    hide_index=True,
                )
            if selected.validation_after:
                old = (
                    len(selected.validation_before.blocking)
                    if selected.validation_before
                    else None
                )
                st.caption(
                    f"Blocking findings · before {old if old is not None else '—'} · after {len(selected.validation_after.blocking)}"
                )
    with st.expander("Review downloads"):
        _downloads(record, visible)
