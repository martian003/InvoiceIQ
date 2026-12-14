"""Build bounded, in-memory report deliverables from a single report snapshot."""

import csv
import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from io import BytesIO, StringIO
from time import perf_counter
from zipfile import ZIP_DEFLATED, ZipFile

from . import config as c
from .security import csv_text, json_value, safe_name
from .workbook import render_workbook

EXCEL = "Excel workbook"
CSV = "CSV package"
JSON = "JSON report"
ZIP = "Complete ZIP package"
FORMATS = (EXCEL, CSV, JSON, ZIP)
MIME = {
    EXCEL: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    CSV: "application/zip",
    JSON: "application/json",
    ZIP: "application/zip",
}


@dataclass(frozen=True)
class Artifact:
    """Ready-to-download file with measured generation time."""

    filename: str
    data: bytes
    seconds: float


@dataclass(frozen=True)
class Delivery:
    """Files generated for the selected outputs during one request."""

    files: dict[str, Artifact]
    chart_count: int
    seconds: float


class _BoundedBuffer(BytesIO):
    def __init__(self, maximum):
        super().__init__()
        self.maximum = maximum

    def write(self, data):
        if self.tell() + len(data) > self.maximum:
            raise c.ReportError(
                "The export exceeds the configured size limit. Narrow the report or select fewer files."
            )
        return super().write(data)


def _zip(files, maximum):
    if sum(map(len, files.values())) > maximum * 8:
        raise c.ReportError("The uncompressed report exceeds the export safety limit.")
    output = _BoundedBuffer(maximum)
    with ZipFile(output, "w", ZIP_DEFLATED, compresslevel=6) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return output.getvalue()


def _json(data):
    return json.dumps(
        data, ensure_ascii=False, indent=2, default=json_value, allow_nan=False
    ).encode("utf-8")


def _csv(table):
    stream = StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(table.columns)
    writer.writerows(
        [csv_text(value) if isinstance(value, str) else value for value in row]
        for row in table.rows
    )
    return stream.getvalue().encode("utf-8-sig")


def _csv_files(report):
    return {
        f"csv/{safe_name(table.heading.lower())}.csv": _csv(table)
        for name, tables in report.sheets.items()
        if name not in {c.EXEC, c.METHOD}
        for table in tables
    }


def _json_file(report):
    if report.records is None:
        raise c.ReportError(
            "The report must collect structured invoice records for JSON output."
        )
    return _json(
        {
            "metadata": report.metadata,
            "invoice_records": report.records,
            "tables": {
                sheet: [
                    {
                        "heading": table.heading,
                        "columns": table.columns,
                        "rows": table.rows,
                    }
                    for table in tables
                ]
                for sheet, tables in report.sheets.items()
            },
        }
    )


def _methodology(report):
    from .tables import methodology

    rows = methodology(report.scope, report.metadata)
    return (
        "InvoiceIQ report methodology\n\n"
        + "\n".join(f"{label}: {value}" for label, value in rows)
        + "\n"
    ).encode("utf-8")


def generate(
    report,
    formats=FORMATS,
    *,
    original: Callable[[str], tuple[str, bytes] | None] | None = None,
    extracted_text: Callable[[str], str | None] | None = None,
) -> Delivery:
    """Generate selected outputs without writing invoice data to disk."""
    started = perf_counter()
    config = report.scope.config
    requested = set(formats)
    if not requested or requested - set(FORMATS):
        raise c.ReportError("Select one or more supported output formats.")
    cell_count = sum(
        len(table.columns) * len(table.rows)
        for tables in report.sheets.values()
        for table in tables
    )
    if cell_count > 800_000:
        raise c.ReportError(
            "The report exceeds 800,000 data cells. Narrow the reporting scope."
        )
    maximum = config.max_bytes
    base = safe_name(config.title.lower(), "invoiceiq-report")
    zip_selected = ZIP in requested
    assets = {}
    files = {}
    chart_count = 0

    def keep(kind, filename, data, begin):
        if len(data) > maximum:
            raise c.ReportError(f"{kind} exceeds the configured size limit.")
        if kind in requested:
            files[kind] = Artifact(filename, data, perf_counter() - begin)
        if zip_selected:
            assets[filename] = data

    if EXCEL in requested or zip_selected:
        mark = perf_counter()
        excel, chart_count = render_workbook(report)
        keep(EXCEL, f"{base}.xlsx", excel, mark)
    if CSV in requested or zip_selected:
        mark = perf_counter()
        csv_files = _csv_files(report)
        if CSV in requested:
            output = _zip(
                csv_files or {"README.txt": b"No CSV worksheets were selected.\n"},
                maximum,
            )
            files[CSV] = Artifact(f"{base}-csv.zip", output, perf_counter() - mark)
        if zip_selected:
            assets.update(csv_files)
    if JSON in requested or zip_selected:
        mark = perf_counter()
        keep(JSON, f"{base}.json", _json_file(report), mark)
    if zip_selected:
        mark = perf_counter()
        text_count = original_count = original_bytes = 0
        assets["methodology.txt"] = _methodology(report)
        for index, (source, _) in enumerate(report.scope.rows, 1):
            text = None
            if config.include_text:
                text = source.review.raw_text or (
                    extracted_text(source.review.id) if extracted_text else None
                )
            if text:
                raw = text.encode("utf-8", errors="replace")
                assets[
                    f"extracted-text/{index:05d}-{safe_name(source.review.id)}.txt"
                ] = raw
                text_count += 1
            if (
                config.include_originals
                and original
                and (found := original(source.review.id))
            ):
                filename, data = found
                original_bytes += len(data)
                if original_bytes > maximum:
                    raise c.ReportError(
                        "Requested original files exceed the configured size limit."
                    )
                assets[
                    f"originals/{index:05d}-{safe_name(filename, 'source-file')}"
                ] = data
                original_count += 1
        assets["manifest.json"] = _json(
            {
                "report": report.metadata,
                "excel_charts": chart_count,
                "extracted_text_files": text_count,
                "original_files": original_count,
                "files": [
                    {
                        "path": key,
                        "bytes": len(data),
                        "sha256": hashlib.sha256(data).hexdigest(),
                    }
                    for key, data in assets.items()
                ],
            }
        )
        output = _zip(assets, maximum)
        files[ZIP] = Artifact(f"{base}-complete.zip", output, perf_counter() - mark)
    if sum(len(file.data) for file in files.values()) > maximum:
        raise c.ReportError(
            "The combined downloads exceed the configured size limit. Select fewer output formats."
        )
    return Delivery(files, chart_count, perf_counter() - started)
