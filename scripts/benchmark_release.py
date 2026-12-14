"""Measure synthetic digital-pipeline and reporting workloads in isolated SQLite."""

import argparse
import json
import os
from collections import defaultdict
from datetime import date
from importlib.metadata import version
from pathlib import Path
from platform import platform, python_version
from time import perf_counter

from sqlalchemy import event

from invoiceiq.core.config import DEMO_DIR
from invoiceiq.extraction.models import Settings
from invoiceiq.extraction.service import process_document
from invoiceiq.registry.analytics import (
    as_of_entries,
    by_currency,
    time_series,
    vendor_totals,
)
from invoiceiq.registry.db import Database
from invoiceiq.registry.repository import Registry
from invoiceiq.registry.seed import seed_demo
from invoiceiq.reporting.collect import collect
from invoiceiq.reporting.config import ReportConfig
from invoiceiq.reporting.export import EXCEL, generate
from invoiceiq.reporting.tables import build_report
from invoiceiq.semantic.models import InvoiceResult
from invoiceiq.semantic.service import extract_invoice
from invoiceiq.validation.review import create_record, refresh_duplicates


def measure(run, timings, name):
    """Measure elapsed wall time for a stage."""
    started = perf_counter()
    result = run()
    timings[name] += perf_counter() - started
    return result


def digital(size, rows):
    """Process and save unique synthetic PDFs, with per-stage timings."""
    timings = defaultdict(float)
    database = Database()
    records = {}
    pages = 0
    try:
        registry = Registry(database)
        for row in rows[:size]:
            path = DEMO_DIR / row["document_path"]
            result = measure(
                lambda path=path: process_document(
                    path.name, path.read_bytes(), Settings(ocr_enabled=False)
                ),
                timings,
                "digital_seconds",
            )
            invoice = measure(
                lambda result=result: extract_invoice(result),
                timings,
                "semantic_seconds",
            )
            key = row["document_id"]
            records[key] = measure(
                lambda key=key, result=result, invoice=invoice: create_record(
                    key, InvoiceResult(document=result, invoice=invoice)
                ),
                timings,
                "validation_seconds",
            )
            pages += len(result.pages)
        measure(lambda: refresh_duplicates(records), timings, "duplicate_seconds")
        for record in records.values():
            measure(
                lambda record=record: registry.save(record), timings, "save_seconds"
            )
        entries = measure(registry.entries, timings, "query_seconds")

        def analytics():
            scoped = as_of_entries(entries, date(2026, 12, 31))
            vendor_totals(scoped)
            for group in by_currency(scoped).values():
                time_series(group)

        measure(analytics, timings, "analytics_seconds")
        return {"invoices": size, "pages": pages, **timings}
    finally:
        database.close()


def reporting():
    """Benchmark cold and warm reporting on the same seeded in-memory data."""
    database = Database()
    try:
        registry = Registry(database)
        seed_demo(registry)
        statements = []
        event.listen(
            database.engine, "before_cursor_execute", lambda *args: statements.append(1)
        )
        cfg = ReportConfig(as_of=date(2026, 12, 31), include_unreviewed=True)
        runs = []
        for state in ("first", "repeat"):
            timings = defaultdict(float)
            statements.clear()
            scope = measure(lambda: collect(cfg, registry), timings, "collect_seconds")
            queries = len(statements)
            report = measure(
                lambda scope=scope: build_report(scope, include_records=False),
                timings,
                "build_seconds",
            )
            delivery = measure(
                lambda report=report: generate(report, (EXCEL,)),
                timings,
                "excel_seconds",
            )
            runs.append(
                {
                    "state": state,
                    "invoices": len(scope.rows),
                    "sql_statements": queries,
                    "xlsx_bytes": len(delivery.files[EXCEL].data),
                    **timings,
                }
            )
        return runs
    finally:
        database.close()


def peak_memory_mib():
    """Read operating-system peak resident memory for the current process."""
    if os.name != "nt":
        import resource
        import sys

        value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return value / (1024**2 if sys.platform == "darwin" else 1024)
    import ctypes
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [
            ("size", wintypes.DWORD),
            ("faults", wintypes.DWORD),
            *[
                (key, ctypes.c_size_t)
                for key in (
                    "peak",
                    "working",
                    "paged_peak",
                    "paged",
                    "nonpaged_peak",
                    "nonpaged",
                    "pagefile",
                    "pagefile_peak",
                )
            ],
        ]

    counters = Counters()
    counters.size = ctypes.sizeof(counters)
    process = ctypes.windll.kernel32.GetCurrentProcess
    process.restype = wintypes.HANDLE
    measure_memory = ctypes.windll.psapi.GetProcessMemoryInfo
    measure_memory.argtypes = (
        wintypes.HANDLE,
        ctypes.POINTER(Counters),
        wintypes.DWORD,
    )
    if measure_memory(process(), ctypes.byref(counters), counters.size):
        return counters.peak / 1024**2
    return None


def ocr_workload():
    """Profile a cold model initialization and one warm scan using cached weights."""
    from invoiceiq.extraction.ocr import PaddleBackend

    timing = defaultdict(float)

    class ProfiledBackend(PaddleBackend):
        def _initialize(self, auto_orient):
            parent = super()
            return measure(
                lambda: parent._initialize(auto_orient),
                timing,
                "initialization_seconds",
            )

    backend = ProfiledBackend()
    source = DEMO_DIR / "documents" / "doc-0005.pdf"
    data = source.read_bytes()
    runs = []
    for label in ("cold", "warm"):
        result = measure(
            lambda: process_document(source.name, data, backend=backend), timing, label
        )
        runs.append(
            {
                "state": label,
                "processing_seconds": timing[label],
                "status": result.status,
                "pages": len(result.pages),
                "ocr_seconds": sum(page.ocr_seconds for page in result.pages),
                "strategy": [page.classification.strategy for page in result.pages],
                "errors": [
                    issue.code for page in result.pages for issue in page.errors
                ],
            }
        )
    return {
        "model_initialization_seconds": timing["initialization_seconds"],
        "runs": runs,
        "paddleocr": version("paddleocr"),
        "paddlepaddle": version("paddlepaddle"),
    }


def main():
    """Write a machine-readable local benchmark without private invoices."""
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--report-only", action="store_true")
    group.add_argument("--ocr-only", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    results = {
        "platform": platform(),
        "python": python_version(),
        "dependencies": {
            name: version(name)
            for name in ("pymupdf", "streamlit", "sqlalchemy", "openpyxl")
        },
        "cpu_count": os.cpu_count(),
    }
    if args.ocr_only:
        results["ocr"] = ocr_workload()
    else:
        results["reporting"] = reporting()
    if not args.report_only and not args.ocr_only:
        manifest = json.loads((DEMO_DIR / "manifest.json").read_text(encoding="utf-8"))
        rows = [
            row
            for row in manifest["documents"]
            if row["format"] == "digital_pdf" and not row["duplicate"]["relationship"]
        ]
        results["digital"] = [
            digital(size, rows) for size in (1, 10, 25, 50, 100) if size <= len(rows)
        ]
        results["available_unique_digital"] = len(rows)
    results["peak_process_mib"] = peak_memory_mib()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    print(args.output)


if __name__ == "__main__":
    main()
