"""Safe local extraction downloads."""

import csv
from io import BytesIO, StringIO
from pathlib import PurePosixPath
from zipfile import ZIP_DEFLATED, ZipFile

from invoiceiq.core.spreadsheet import safe_csv_text
from invoiceiq.extraction.models import DocumentResult, Table
from invoiceiq.ingestion.documents import sanitize_filename


def export_stem(filename: str) -> str:
    """Return a sanitized archive member prefix."""
    return PurePosixPath(sanitize_filename(filename)).stem


def safe_cell(text: str) -> str:
    """Neutralize values a spreadsheet could interpret as formulas."""
    return safe_csv_text(text)


def table_csv(table: Table) -> str:
    """Serialize a table while neutralizing spreadsheet formula prefixes."""
    output = StringIO(newline="")
    writer = csv.writer(output)
    for row in table.rows:
        writer.writerow(
            [safe_cell(cell.raw_text) if cell else "" for cell in row.cells]
        )
    return output.getvalue()


def extraction_zip(results: list[tuple[str, DocumentResult]]) -> bytes:
    """Create a bounded ZIP of TXT, JSON and CSV extraction artifacts."""
    buffer = BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED) as archive:
        for order, (filename, result) in enumerate(results, 1):
            stem = f"{order:03d}-{export_stem(filename)}"
            archive.writestr(f"{stem}/text.txt", result.raw_text)
            archive.writestr(
                f"{stem}/extraction.json", result.model_dump_json(indent=2)
            )
            for page in result.pages:
                for index, table in enumerate(page.tables, 1):
                    archive.writestr(
                        f"{stem}/page-{page.classification.number}-table-{index}.csv",
                        table_csv(table),
                    )
            if buffer.tell() > 50 * 1024**2:
                raise ValueError("Choose fewer documents for the 50 MiB ZIP limit.")
    return buffer.getvalue()
