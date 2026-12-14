"""Generate source-preserving JSON and safe local invoice exports."""

import csv
from io import BytesIO, StringIO
from zipfile import ZIP_DEFLATED, ZipFile

from invoiceiq.core.spreadsheet import safe_csv_value
from invoiceiq.extraction.exports import export_stem
from invoiceiq.semantic.models import InvoiceResult


def _csv(rows: list[dict]) -> str:
    if not rows:
        return ""
    output = StringIO(newline="")
    columns = list(dict.fromkeys(key for row in rows for key in row))
    writer = csv.DictWriter(output, columns)
    csv.writer(output).writerow(map(safe_csv_value, writer.fieldnames))
    for row in rows:
        writer.writerow({key: safe_csv_value(value) for key, value in row.items()})
    return output.getvalue()


def summary_csv(result: InvoiceResult) -> str:
    """Serialize normalized summary fields and their extraction status."""
    return _csv(
        [
            {
                "field": key,
                "value": field.value,
                "status": field.status.value,
                "source_page": field.source.page if field.source else None,
            }
            for key, field in result.invoice.fields.items()
        ]
    )


def items_csv(result: InvoiceResult) -> str:
    """Serialize line-item rows with source page and invoice currency."""
    currency = result.invoice.fields["currency"].value
    return _csv(
        [
            {
                "page": item.page,
                "currency": currency,
                **{key: field.value for key, field in item.fields.items()},
            }
            for item in result.invoice.items
        ]
    )


def batch_json(results: list[InvoiceResult]) -> bytes:
    """Serialize a batch with Decimal values represented as precision-preserving strings."""
    output = BytesIO()
    output.write(b"[")
    for index, result in enumerate(results):
        if index:
            output.write(b",\n")
        payload = result.model_dump_json().encode("utf-8")
        if output.tell() + len(payload) > 50 * 1024**2:
            raise ValueError("Choose fewer invoices for the 50 MiB JSON limit.")
        output.write(payload)
    output.write(b"]\n")
    return output.getvalue()


def invoice_zip(results: list[tuple[str, InvoiceResult]]) -> bytes:
    """Package structured outputs with sanitized unique archive paths."""
    output = BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        for index, (name, result) in enumerate(results, 1):
            stem = f"{index:03d}-{export_stem(name)}"
            archive.writestr(
                f"{stem}/invoice.json", result.invoice.model_dump_json(indent=2)
            )
            archive.writestr(f"{stem}/summary.csv", summary_csv(result))
            archive.writestr(f"{stem}/line-items.csv", items_csv(result))
            if output.tell() > 50 * 1024**2:
                raise ValueError("Choose fewer invoices for the 50 MiB ZIP limit.")
    return output.getvalue()
