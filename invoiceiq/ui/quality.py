"""Session validation metrics and searchable findings."""

from collections import Counter

import streamlit as st

from invoiceiq.ui.charts import report_chart
from invoiceiq.ui.design import metrics, page_header, remember, status_label
from invoiceiq.ui.review import value_text
from invoiceiq.ui.review_session import review_records
from invoiceiq.validation.models import Outcome, Severity
from invoiceiq.validation.review import ReviewState


def _chart(title: str, counts: Counter) -> None:
    rows = [
        {
            "Finding": key if title == "Issues by severity" else status_label(key),
            "Count": value,
        }
        for key, value in counts.most_common()
    ]
    report_chart(
        rows,
        "Finding",
        "Count",
        title,
        horizontal=True,
        severity=title == "Issues by severity",
    )


def quality_page() -> None:
    """Expose observed quality and review status without inventing metrics."""
    page_header(
        "Data Quality",
        "Validation operations",
        "Inspect rule outcomes, missing evidence and duplicate review activity.",
    )
    records = [row for row in review_records().values() if row.report]
    if not records:
        st.info("Process invoices to populate validation results.")
        return
    findings = [(row, issue) for row in records for issue in row.report.findings]
    active = [
        (row, issue)
        for row, issue in findings
        if issue.unresolved and issue.severity != Severity.INFORMATION
    ]
    missing = [
        (row, issue)
        for row, issue in active
        if issue.category == "required" and issue.status == Outcome.FAILED
    ]
    finance = {
        row.id
        for row, issue in active
        if issue.status == Outcome.FAILED
        and issue.category in {"financial", "tax", "item"}
    }
    pass_count = sum(
        any(
            issue.rule_id == "grand_total" and issue.status == Outcome.PASSED
            for issue in row.report.findings
        )
        and not row.report.blocking
        for row in records
    )
    metrics(
        {
            "Validated": len(records),
            "Passing": pass_count,
            "Needs review": sum(
                row.state in {ReviewState.NEEDS, ReviewState.UNDER, ReviewState.FAILED}
                for row in records
            ),
            "Critical": len(
                {row.id for row, issue in active if issue.severity == Severity.CRITICAL}
            ),
        }
    )
    metrics(
        {
            "Missing required": len(missing),
            "Financial issues": len(finance),
            "Open duplicates": sum(bool(row.open_candidates) for row in records),
            "Confirmed duplicates": sum(
                row.state == ReviewState.DUPLICATE for row in records
            ),
            "Reviewed": sum(
                row.state
                in {ReviewState.APPROVED, ReviewState.REJECTED, ReviewState.DUPLICATE}
                for row in records
            ),
        }
    )
    st.subheader("Validation issue table")
    documents = {row.id: row.filename for row in records}
    vendors = sorted(
        {
            vendor
            for row in records
            if (vendor := value_text(row.current.fields.get("vendor_name")))
        }
    )
    a, b, c = st.columns([2, 1, 1])
    query = (
        a.text_input(
            "Search validation issues",
            placeholder="Document, rule, field or explanation",
            **remember("quality_search"),
        )
        .strip()
        .casefold()
    )
    severity_options = ["All", *(item.value for item in Severity)]
    severity = b.selectbox(
        "Severity",
        severity_options,
        format_func=status_label,
        **remember("quality_severity", severity_options),
    )
    outcomes = ["All", *(item.value for item in Outcome)]
    outcome = c.selectbox(
        "Validation status",
        outcomes,
        format_func=status_label,
        **remember("quality_outcome", outcomes),
    )
    with st.expander("More issue filters"):
        a, b, c, d = st.columns(4)
        document_options = ["All", *documents]
        document = a.selectbox(
            "Document",
            document_options,
            format_func=lambda key: documents.get(key, key),
            **remember("quality_document", document_options),
        )
        vendor_options = ["All", *vendors]
        vendor = b.selectbox(
            "Vendor", vendor_options, **remember("quality_vendor", vendor_options)
        )
        categories = ["All", *sorted({issue.category for _, issue in findings})]
        category = c.selectbox(
            "Rule category",
            categories,
            format_func=status_label,
            **remember("quality_category", categories),
        )
        states = ["All", *(item.value for item in ReviewState)]
        state = d.selectbox(
            "Review status",
            states,
            format_func=status_label,
            **remember("quality_review", states),
        )
    source = active if outcome == "All" else findings
    rows = []
    severity_order = {"critical": 0, "error": 1, "warning": 2, "information": 3}
    for row, issue in sorted(
        source, key=lambda item: severity_order.get(item[1].severity.value, 4)
    ):
        name = value_text(row.current.fields.get("vendor_name"))
        if (
            document != "All"
            and document != row.id
            or vendor != "All"
            and vendor != name
            or category != "All"
            and category != issue.category
            or severity != "All"
            and severity != issue.severity
            or outcome != "All"
            and outcome != issue.status
            or state != "All"
            and state != row.state
            or query
            and query
            not in f"{row.filename} {issue.name} {issue.field} {issue.explanation}".casefold()
        ):
            continue
        rows.append(
            {
                "Document": row.filename,
                "Vendor": name,
                "Rule": issue.name,
                "Field": issue.field,
                "Category": status_label(issue.category),
                "Status": status_label(issue.status),
                "Severity": status_label(issue.severity),
                "Review": status_label(row.state),
                "Observed": str(issue.observed) if issue.observed is not None else None,
                "Expected": str(issue.expected) if issue.expected is not None else None,
                "Explanation": issue.explanation,
            }
        )
    if rows:
        st.caption(f"{len(rows)} matching findings")
        st.dataframe(
            rows,
            hide_index=True,
            width="stretch",
            height=300,
            column_order=[
                "Document",
                "Severity",
                "Rule",
                "Status",
                "Explanation",
                "Vendor",
                "Field",
                "Category",
                "Review",
                "Observed",
                "Expected",
            ],
        )
    else:
        st.info("No validation findings match the filters.")
    with st.expander(
        "Validation distributions", key="quality_distributions", on_change="rerun"
    ) as distributions:
        if not distributions.open:
            return
        charts = (
            ("Issues by category", Counter(issue.category for _, issue in active)),
            (
                "Issues by severity",
                Counter(issue.severity.value for _, issue in active),
            ),
            (
                "Most frequently missing fields",
                Counter(issue.field for _, issue in missing),
            ),
            (
                "Actionable findings by document type",
                Counter(row.document_type for row, _ in active),
            ),
            (
                "Duplicate classifications",
                Counter(
                    row.duplicates.classification.value
                    for row in records
                    if row.duplicates
                ),
            ),
            ("Review status", Counter(row.state.value for row in records)),
        )
        for index in range(0, len(charts), 2):
            left, right = st.columns(2)
            with left:
                _chart(*charts[index])
            with right:
                _chart(*charts[index + 1])
