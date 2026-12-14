"""Streamlit controls for session-isolated client report generation."""

from datetime import date
from time import perf_counter

import streamlit as st
from sqlalchemy.exc import SQLAlchemyError

from invoiceiq.registry.db import RegistryError
from invoiceiq.registry.payments import PaymentStatus
from invoiceiq.reporting import config as c
from invoiceiq.reporting.collect import collect, value
from invoiceiq.reporting.export import CSV, EXCEL, FORMATS, JSON, MIME, ZIP, generate
from invoiceiq.reporting.tables import build_report
from invoiceiq.validation.review import ReviewState

from .design import metrics, remember, section_header, status_label, surface
from .registry_session import registry


def _preset():
    sheets, charts = c.PRESETS[st.session_state.ui_pref_report_preset]
    for name, options in (("sheets", sheets), ("charts", charts)):
        key = f"report_{name}"
        st.session_state[f"ui_pref_{key}"] = list(options)
        st.session_state.setdefault("ui_preferences", {})[key] = list(options)
    st.session_state.setdefault("ui_preferences", {})["report_preset"] = (
        st.session_state.ui_pref_report_preset
    )


def _choice(owner, label, key, options, *, default=(), formatter=str):
    return owner.multiselect(
        label,
        options,
        default=list(default),
        format_func=formatter,
        **remember(f"report_{key}", options),
    )


def _source_options(current, reviews):
    vendors, currencies, types = set(), set(), set()
    if current:
        options = current.options()
        currencies.update(options[0])
        types.update(options[1])
        vendors.update(profile.name for profile in current.vendors())
    for record in reviews.values():
        for names, key in (
            (vendors, "vendor_name"),
            (currencies, "currency"),
            (types, "invoice_type"),
        ):
            if raw := value(record.current.fields, key):
                names.add(str(raw))
    return tuple(
        sorted(group, key=str.casefold) for group in (vendors, currencies, types)
    )


def _original(key, current, source):
    if (
        current
        and source != c.Source.SESSION
        and current.exists(key)
        and (saved := current.original_file(key))
    ):
        return saved
    document = st.session_state.get("documents", {}).get(key)
    return (document[0].filename, document[1]) if document else None


def report_builder() -> None:
    """Render filters, snapshot preview and enabled artifact downloads."""
    section_header(
        "Report builder", "Prepare a client workbook or a complete delivery package."
    )
    try:
        with surface("report-scope"):
            left, right = st.columns(2)
            source = left.selectbox(
                "Report source",
                list(c.Source),
                **remember("report_source", list(c.Source)),
            )
            preset_state = remember("report_preset", tuple(c.PRESETS))
            preset_state["on_change"] = _preset
            preset = right.selectbox(
                "Report preset", list(c.PRESETS), index=3, **preset_state
            )
            default_sheets, default_charts = c.PRESETS[preset]
            a, b, d = st.columns([2, 2, 1])
            title = a.text_input(
                "Report title",
                value="InvoiceIQ Business Report",
                max_chars=120,
                **remember("report_title"),
            )
            organization = b.text_input(
                "Organization", max_chars=120, **remember("report_organization")
            )
            as_of = d.date_input(
                "Reporting date",
                value=date.today(),
                format="DD/MM/YYYY",
                **remember("report_cutoff"),
            )
        current = registry() if source != c.Source.SESSION else None
        reviews = (
            st.session_state.get("reviews", {}) if source != c.Source.SAVED else {}
        )
        vendor_options, currency_options, type_options = _source_options(
            current, reviews
        )
        with st.expander("Invoice filters and disclosure"):
            a, b = st.columns(2)
            start = a.date_input(
                "Invoice dates from",
                value=None,
                format="DD/MM/YYYY",
                **remember("report_start"),
            )
            end = b.date_input(
                "Invoice dates through",
                value=None,
                format="DD/MM/YYYY",
                **remember("report_end"),
            )
            a, b, d = st.columns(3)
            vendors = _choice(a, "Report vendors", "vendors", vendor_options)
            currencies = _choice(b, "Report currencies", "currencies", currency_options)
            types = _choice(d, "Report invoice types", "types", type_options)
            a, b, d = st.columns(3)
            paid = _choice(
                a,
                "Report payment statuses",
                "payment",
                [str(x) for x in PaymentStatus],
                formatter=status_label,
            )
            review_states = _choice(
                b,
                "Report review statuses",
                "review",
                [str(x) for x in ReviewState],
                formatter=status_label,
            )
            validation = _choice(
                d,
                "Report validation statuses",
                "validation",
                ("pending", "passed", "attention", "blocked"),
                formatter=status_label,
            )
            a, b, d = st.columns(3)
            unreviewed = a.checkbox(
                "Include unreviewed or rejected", **remember("report_unreviewed")
            )
            duplicates = b.checkbox(
                "Include confirmed duplicates", **remember("report_duplicates")
            )
            archived = d.checkbox(
                "Include archived records", **remember("report_archived")
            )
            if unreviewed or duplicates or archived:
                st.warning(
                    "Expanded scope can include invalid, duplicate or archived invoice values. Review the preview before delivery."
                )
            sensitive = st.checkbox(
                "Include sensitive fields", **remember("report_sensitive")
            )
            if sensitive:
                st.warning(
                    "The report can contain contact data, identifiers, extraction evidence and private notes."
                )
                a, b = st.columns(2)
                extracted = a.checkbox(
                    "Include extracted text in complete ZIP", **remember("report_text")
                )
                originals = b.checkbox(
                    "Include available original files in complete ZIP",
                    **remember("report_originals"),
                )
            else:
                extracted = originals = False
        with st.expander("Worksheets, charts and export limits"):
            a, b = st.columns(2)
            sheets = _choice(
                a, "Included worksheets", "sheets", c.SHEETS, default=default_sheets
            )
            charts = _choice(
                b, "Included charts", "charts", c.CHARTS, default=default_charts
            )
            columns = _choice(
                st,
                "Invoice Register columns",
                "columns",
                c.COLUMNS[c.REGISTER],
                default=c.COLUMNS[c.REGISTER],
            )
            limit = st.number_input(
                "Combined download limit (MiB)",
                min_value=1,
                max_value=64,
                value=32,
                **remember("report_limit"),
            )
        selected_formats = _choice(
            st, "Output formats", "formats", FORMATS, default=FORMATS
        )
        cfg = c.ReportConfig(
            title=title,
            organization=organization,
            as_of=as_of,
            start=start,
            end=end,
            source=source,
            vendors=tuple(vendors),
            currencies=tuple(currencies),
            invoice_types=tuple(types),
            payment_statuses=tuple(paid),
            review_statuses=tuple(review_states),
            validation_statuses=tuple(validation),
            sheets=tuple(sheets),
            charts=tuple(charts),
            register_columns=tuple(columns),
            include_sensitive=sensitive,
            include_archived=archived,
            include_duplicates=duplicates,
            include_unreviewed=unreviewed,
            include_text=extracted,
            include_originals=originals,
            max_bytes=int(limit) * 1024 * 1024,
        )
        signature = (cfg, tuple(selected_formats))
        previous = st.session_state.get("report_builder_result")
        if previous and previous[0] != signature:
            st.session_state.pop("report_builder_result", None)
        a, b = st.columns(2, gap="small")
        preview = a.button("Preview report", width="stretch")
        generate_now = b.button(
            "Generate Excel Report"
            if EXCEL in selected_formats
            else "Generate report files",
            type="primary",
            disabled=not selected_formats,
            width="stretch",
        )
        if preview or generate_now:
            st.session_state.pop("report_builder_result", None)
            started = perf_counter()
            with st.spinner("Preparing report data…"):
                report = build_report(
                    collect(cfg, current, reviews),
                    include_records=generate_now
                    and (JSON in selected_formats or ZIP in selected_formats),
                )
                delivery = (
                    generate(
                        report,
                        selected_formats,
                        original=lambda key: _original(key, current, source),
                        extracted_text=lambda key: getattr(
                            st.session_state.get("reviews", {}).get(key),
                            "raw_text",
                            None,
                        ),
                    )
                    if generate_now
                    else None
                )
            st.session_state.report_builder_result = (
                signature,
                report.metadata,
                delivery,
                perf_counter() - started,
            )
    except (c.ReportError, RegistryError, SQLAlchemyError, OSError) as exc:
        st.session_state.pop("report_builder_result", None)
        st.error(
            str(exc)
            if isinstance(exc, c.ReportError)
            else "The report could not be prepared from the current workspace. Check the registry and try again."
        )
        return

    result = st.session_state.get("report_builder_result")
    if not result:
        st.caption(
            "By default, the report includes approved, non-archived invoices and excludes confirmed duplicates."
        )
        return
    _, metadata, delivery, elapsed = result
    counts = metadata["counts"]
    section_header("Report preview")
    metrics(
        {
            key: counts[key]
            for key in (
                "Invoices",
                "Line items",
                "Vendors",
                "Known currencies",
                "Excluded records",
            )
        }
    )
    st.caption(
        f"Invoice dates {cfg.start or 'open'} through {cfg.end or cfg.as_of} · Balances as of {cfg.as_of:%d %b %Y}"
    )
    st.caption("Worksheets · " + ", ".join(cfg.sheets))
    if not counts["Invoices"]:
        st.info(
            "No matching invoices. Generated files contain headers and reporting methodology."
        )
    for warning in metadata["warnings"]:
        st.warning(warning)
    if delivery:
        section_header("Downloads")
        st.caption(
            f"Snapshot generated in {elapsed:.2f} s · {delivery.chart_count} native Excel charts"
        )
        for kind, label in (
            (EXCEL, "Download Excel Workbook"),
            (CSV, "Download CSV Package"),
            (JSON, "Download JSON Report"),
            (ZIP, "Download Complete ZIP Package"),
        ):
            if artifact := delivery.files.get(kind):
                st.download_button(
                    label,
                    artifact.data,
                    artifact.filename,
                    MIME[kind],
                    on_click="ignore",
                )
                st.caption(
                    f"{len(artifact.data):,} bytes · {artifact.seconds:.2f} s to generate"
                )
