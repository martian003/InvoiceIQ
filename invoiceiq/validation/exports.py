"""Export session validation, corrections, duplicate evidence and audit history."""

import csv
import json
from io import BytesIO, StringIO
from zipfile import ZIP_DEFLATED, ZipFile

from pydantic import TypeAdapter

from invoiceiq.core.spreadsheet import safe_csv_value
from invoiceiq.extraction.exports import export_stem
from invoiceiq.validation.review import AuditEvent, ReviewRecord


def _csv(rows: list[dict], columns: list[str] | None = None) -> str:
    output = StringIO(newline="")
    writer = csv.DictWriter(
        output,
        fieldnames=columns or list(dict.fromkeys(key for row in rows for key in row)),
    )
    csv.writer(output).writerow(map(safe_csv_value, writer.fieldnames))
    for row in rows:
        writer.writerow({key: safe_csv_value(value) for key, value in row.items()})
    return output.getvalue()


def validation_csv(record: ReviewRecord) -> str:
    """Serialize findings and their displayed and calculated values."""
    return _csv(
        [
            {
                "rule": finding.rule_id,
                "name": finding.name,
                "category": finding.category,
                "severity": finding.severity,
                "status": finding.status,
                "field": finding.field,
                "observed": finding.observed,
                "expected": finding.expected,
                "difference": finding.difference,
                "source_page": finding.source.page if finding.source else None,
                "cause": finding.cause,
                "explanation": finding.explanation,
                "action": finding.action,
            }
            for finding in record.report.findings
        ]
        if record.report
        else []
    )


def validation_json(record: ReviewRecord) -> str:
    """Serialize validation evidence with review and version metadata."""
    return json.dumps(
        {
            "review_status": record.state,
            "invoice_version": record.version,
            "validation": record.report.model_dump(mode="json")
            if record.report
            else None,
        },
        indent=2,
    )


def corrected_json(record: ReviewRecord) -> str:
    """Export distinct extracted and current versions with the current disposition."""
    return json.dumps(
        {
            "document_id": record.id,
            "review_status": record.state,
            "invoice_version": record.version,
            "original_extraction": json.loads(record.original_json),
            "corrected_invoice": record.current.model_dump(mode="json"),
            "reviewer_confirmed_fields": sorted(record.confirmed_fields),
            "approval_basis": "reviewed_data"
            if record.state.value == "approved"
            else None,
            "validation": record.report.model_dump(mode="json")
            if record.report
            else None,
        },
        indent=2,
    )


def reviewed_summary(records: list[ReviewRecord]) -> str:
    """Serialize reviewed invoice summaries without aggregating currencies."""
    return _csv(
        [
            {
                "document": record.filename,
                "document_id": record.id,
                "review_status": record.state,
                "version": record.version,
                "unresolved_issues": record.pending_count,
                **{
                    key: field.value
                    for key, field in record.current.fields.items()
                    if key
                    in {
                        "invoice_number",
                        "invoice_date",
                        "vendor_name",
                        "currency",
                        "grand_total",
                        "amount_due",
                    }
                },
            }
            for record in records
        ]
    )


def corrected_items(record: ReviewRecord) -> str:
    """Serialize current item rows as precision-preserving, spreadsheet-safe strings."""
    currency = record.current.fields.get("currency")
    return _csv(
        [
            {
                "review_status": record.state,
                "invoice_version": record.version,
                "source_page": item.page,
                "invoice_currency": currency.value if currency else None,
                **{key: field.value for key, field in item.fields.items()},
            }
            for item in record.current.items
        ]
    )


def duplicate_json(record: ReviewRecord) -> str:
    """Export both current duplicate evidence and reviewer decisions."""
    return json.dumps(
        {
            "review_status": record.state,
            "decisions": record.decisions,
            "detection": record.duplicates.model_dump(mode="json")
            if record.duplicates
            else None,
        },
        indent=2,
    )


def audit_json(record: ReviewRecord) -> bytes:
    """Export ordered, timestamped session events."""
    return TypeAdapter(list[AuditEvent]).dump_json(record.history, indent=2)


def review_zip(records: list[ReviewRecord]) -> bytes:
    """Bundle review artifacts using safe paths and a bounded archive."""
    output = BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        for index, record in enumerate(records, 1):
            stem = f"{index:03d}-{export_stem(record.filename)}"
            artifacts = (
                ("validation.json", validation_json),
                ("validation.csv", validation_csv),
                ("invoice.json", corrected_json),
                ("items.csv", corrected_items),
                ("duplicates.json", duplicate_json),
                ("audit.json", audit_json),
            )
            for filename, function in artifacts:
                archive.writestr(f"{stem}/{filename}", function(record))
                if output.tell() > 50 * 1024**2:
                    raise ValueError(
                        "Choose fewer invoices for the 50 MiB report limit."
                    )
        archive.writestr("review-summary.csv", reviewed_summary(records))
        if output.tell() > 50 * 1024**2:
            raise ValueError("Choose fewer invoices for the 50 MiB report limit.")
    return output.getvalue()
