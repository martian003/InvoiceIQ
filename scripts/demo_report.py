"""Generate InvoiceIQ's example workbook from a disposable synthetic registry."""

import argparse
from datetime import timedelta
from pathlib import Path
from time import perf_counter

from invoiceiq.registry.db import Database
from invoiceiq.registry.repository import Registry
from invoiceiq.registry.seed import seed_demo
from invoiceiq.reporting.collect import collect
from invoiceiq.reporting.config import ReportConfig
from invoiceiq.reporting.export import EXCEL, generate
from invoiceiq.reporting.tables import build_report


def main() -> None:
    """Seed a fresh in-memory registry and write the synthetic workbook."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("outputs/demo/invoiceiq-synthetic-report.xlsx"),
    )
    args = parser.parse_args()
    started = perf_counter()
    with_database = Database(None)
    try:
        registry = Registry(with_database)
        added = seed_demo(registry)
        cutoff = max(
            row.invoice.invoice_date
            for row in registry.entries()
            if row.invoice.invoice_date
        ) + timedelta(days=45)
        config = ReportConfig(
            title="InvoiceIQ Synthetic Demonstration",
            organization="Fictional Accounts Payable Workspace",
            as_of=cutoff,
            include_unreviewed=True,
            include_sensitive=True,
        )
        report = build_report(collect(config, registry), include_records=False)
        delivery = generate(report, (EXCEL,))
        artifact = delivery.files[EXCEL]
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_bytes(artifact.data)
        print(
            f"{args.output}: {added} seeded invoices, {len(report.sheets)} sheets, "
            f"{delivery.chart_count} charts, {len(artifact.data):,} bytes, "
            f"{delivery.seconds:.2f} s export, {perf_counter() - started:.2f} s end-to-end."
        )
    finally:
        with_database.close()


if __name__ == "__main__":
    main()
