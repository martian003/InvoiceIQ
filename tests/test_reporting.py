"""Verify client deliverables and report reconciliation against synthetic controls."""

import csv
import hashlib
import json
from dataclasses import replace
from datetime import date
from decimal import Decimal
from io import BytesIO, StringIO
from zipfile import ZipFile

import pytest
from openpyxl import load_workbook

from invoiceiq.extraction.models import Status
from invoiceiq.registry.db import Database
from invoiceiq.registry.payments import correct_payment, record_payment
from invoiceiq.registry.repository import Intake, Registry
from invoiceiq.registry.seed import seed_demo
from invoiceiq.reporting import config as c
from invoiceiq.reporting.collect import collect
from invoiceiq.reporting.export import CSV, EXCEL, JSON, ZIP, generate
from invoiceiq.reporting.security import csv_text, safe_name
from invoiceiq.reporting.tables import build_report
from invoiceiq.semantic.models import InvoiceData, InvoiceField, InvoiceItem
from invoiceiq.validation.models import Policy
from invoiceiq.validation.review import ReviewRecord, ReviewState, revalidate

CUTOFF = date(2025, 3, 15)


def _record(
    key, *, currency="USD", total="100.25", day=date(2025, 1, 1), due=date(2025, 2, 1)
):
    values = {
        "invoice_number": '=HYPERLINK("https://example.invalid")',
        "vendor_name": "Vendor A",
        "vendor_email": "private@example.invalid",
        "customer_name": "Private customer",
        "invoice_date": day,
        "due_date": due,
        "currency": currency,
        "invoice_type": "Standard",
        "amount_paid": Decimal(0),
        "subtotal": Decimal("80.25"),
        "total_tax": Decimal(20),
        "gst": Decimal(20),
        "cgst": Decimal(10),
        "sgst": Decimal(10),
        "grand_total": Decimal(total),
    }
    data = InvoiceData(
        fields={key: InvoiceField(value=value) for key, value in values.items()},
        items=[
            InvoiceItem(
                page=1,
                fields={
                    "description": InvoiceField(value="Private description"),
                    "total": InvoiceField(value=Decimal("-2.15")),
                },
            )
        ],
    )
    record = ReviewRecord(
        id=key,
        filename="private-invoice.pdf",
        sha256=hashlib.sha256(key.encode()).hexdigest(),
        document_type="digital_pdf",
        processing_status=Status.COMPLETED,
        current=data,
        original_json=data.model_dump_json(),
        explicit_policy=Policy(),
        raw_text="Private OCR text",
    )
    revalidate(record)
    return record


@pytest.fixture
def saved():
    db = Database(None)
    try:
        yield Registry(db)
    finally:
        db.close()


def _sheet(report, name, section=0):
    table = report.sheets[name][section]
    return [dict(zip(table.columns, row, strict=True)) for row in table.rows]


def test_workbook_structure_native_charts_and_reconciliation(saved):
    assert seed_demo(saved) == 14
    config = c.ReportConfig(as_of=date(2026, 12, 1), include_unreviewed=True)
    report = build_report(collect(config, saved))
    delivery = generate(report, (EXCEL,))
    workbook = delivery.files[EXCEL].data
    book = load_workbook(BytesIO(workbook))
    assert book.sheetnames == list(c.SHEETS)
    assert sum(len(ws._charts) for ws in book) == delivery.chart_count >= 12
    register = book[c.REGISTER]
    assert tuple(cell.value for cell in register[5]) == c.COLUMNS[c.REGISTER]
    assert register.freeze_panes == "A6" and register.print_title_rows == "$1:$5"
    assert (
        register.tables["IQTable5"].autoFilter.ref
        if "IQTable5" in register.tables
        else any(
            table.autoFilter and table.autoFilter.ref.startswith("A5:")
            for table in register.tables.values()
        )
    )
    assert register["D6"].number_format == "dd mmm yyyy"
    assert "#,##0" in register["O6"].number_format
    assert len(book[c.VALIDATION].conditional_formatting) > 1
    assert len(book[c.REGISTER].conditional_formatting) >= 3
    for ws in book:
        for chart in ws._charts:
            series = chart.series[0]
            assert (
                series.val.numRef.numCache.ptCount == series.cat.strRef.strCache.ptCount
            )
            assert series.cat.strRef.f.startswith(f"'{ws.title}'!$A$")
            assert series.val.numRef.f.startswith(f"'{ws.title}'!$B$")
    assert book[c.EXEC]["B6"].value.startswith("=COUNTA(")
    cached = load_workbook(BytesIO(workbook), data_only=True)
    assert cached[c.EXEC]["B6"].value == 14
    amounts = {}
    for row in register.iter_rows(min_row=6, values_only=True):
        if row[8]:
            amounts[row[8]] = amounts.get(row[8], Decimal(0)) + (
                Decimal(str(row[14])) if row[14] is not None else 0
            )
    summary = _sheet(report, c.EXEC, 1)
    assert {row["Currency"]: row["Total invoiced amount"] for row in summary} == amounts
    assert all(
        row["Outstanding balance"] is None or row["Outstanding balance"] >= 0
        for row in summary
    )
    assert report.metadata["synthetic_records"] == 14


def test_presets_empty_filtering_and_default_approval(saved):
    seed_demo(saved)
    config = c.ReportConfig(as_of=date(2026, 12, 1))
    scope = collect(config, saved)
    assert len(scope.rows) == 12
    selected = scope.rows[0][0]
    inv = selected.entry.invoice
    saved.archive(inv.id, archived=True)
    assert all(row.entry.invoice.id != inv.id for row, _ in collect(config, saved).rows)
    basic_sheets, basic_charts = c.PRESETS["Basic Invoice Extraction"]
    filtered = replace(
        config,
        include_archived=True,
        vendors=(selected.entry.vendor,),
        currencies=(inv.currency,),
        start=inv.invoice_date,
        end=inv.invoice_date,
        sheets=basic_sheets,
        charts=basic_charts,
        register_columns=("Invoice ID", "Invoice date"),
    )
    report = build_report(collect(filtered, saved))
    assert inv.id in {row["Invoice ID"] for row in _sheet(report, c.REGISTER)}
    book = load_workbook(BytesIO(generate(report, (EXCEL,)).files[EXCEL].data))
    assert book.sheetnames == list(basic_sheets)
    assert book[c.REGISTER]["B5"].value == "Invoice date"
    empty = build_report(collect(replace(filtered, currencies=("JPY",)), saved))
    book = load_workbook(BytesIO(generate(empty, (EXCEL,)).files[EXCEL].data))
    assert book[c.REGISTER]["A6"].value == "No matching records"
    assert book[c.REGISTER].auto_filter.ref == "A5:B5"
    assert not any(ws._charts for ws in book)


def test_balances_aging_and_tax_reconciliation_with_cutoff(saved):
    usd = _record("usd")
    eur = _record("eur", currency="EUR", total="30.50", due=None)
    future = _record("future", day=date(2026, 1, 1))
    duplicate = _record("duplicate")
    duplicate.state = ReviewState.DUPLICATE
    for record in (usd, eur, future, duplicate):
        saved.save(record, Intake())
    # Payment service permits non-rejected reviews and records a signed reversal.
    usd_payment = record_payment(saved, usd.id, Decimal(30), date(2025, 2, 15))
    correct_payment(
        saved,
        usd.id,
        usd_payment,
        date(2025, 3, 1),
        Decimal(20),
        "Synthetic correction",
    )
    record_payment(saved, usd.id, Decimal(40), date(2025, 3, 25))
    cfg = c.ReportConfig(as_of=CUTOFF, include_unreviewed=True)
    report = build_report(collect(cfg, saved))
    summary = {row["Currency"]: row for row in _sheet(report, c.EXEC, 1)}
    assert summary["USD"]["Total invoiced amount"] == Decimal("100.25")
    assert summary["USD"]["Total paid amount"] == Decimal(20)
    assert (
        summary["USD"]["Outstanding balance"]
        == summary["USD"]["Overdue balance"]
        == Decimal("80.25")
    )
    assert summary["EUR"]["Outstanding balance"] == Decimal("30.50")
    aging = {row["Currency"]: row for row in _sheet(report, c.AGING)}
    assert aging["USD"]["Aging bucket"] == "31–60 days overdue"
    assert aging["EUR"]["Aging bucket"] == "Unknown due date"
    assert aging["USD"]["Percentage of outstanding balance"] == Decimal(1)
    ledger = _sheet(report, c.PAYMENTS)
    assert [row["Payment amount"] for row in ledger] == [
        Decimal(30),
        Decimal(-30),
        Decimal(20),
    ]
    assert {row["Payment record status"] for row in ledger} == {
        "Reversed",
        "Reversal",
        "Recorded",
    }
    assert {row["Tax type"] for row in _sheet(report, c.TAX)} == {"CGST", "SGST"}
    assert len(collect(replace(cfg, include_duplicates=True), saved).rows) == 3
    overdue_only = collect(
        replace(
            cfg,
            payment_statuses=("overdue",),
            validation_statuses=("attention", "blocked"),
        ),
        saved,
    )
    assert {entry.invoice.id for _, entry in overdue_only.rows} <= {"usd"}


def test_exports_safety_precision_and_session_overlap(saved):
    controlled = _record("r1", total="1234567890123456.01")
    saved.save(controlled, Intake())
    another = _record("r2")
    same_file = controlled.model_copy(update={"id": "changed-session-id"})
    config = c.ReportConfig(as_of=CUTOFF, source=c.Source.BOTH, include_unreviewed=True)
    scope = collect(config, saved, {same_file.id: same_file, another.id: another})
    assert scope.overlaps == 1
    assert {row.entry.invoice.id for row, _ in scope.rows} == {"r1", "r2"}
    report = build_report(scope)
    delivery = generate(report)
    book = load_workbook(BytesIO(delivery.files[EXCEL].data))
    ws = book[c.REGISTER]
    assert ws["C6"].data_type == "s" and ws["C6"].value.startswith("=HYPERLINK")
    assert ws["O6"].value == "1234567890123456.01"
    assert book[c.LINES]["O6"].value == -2.15 and book[c.LINES]["O6"].data_type == "n"
    exported = delivery.files[JSON].data
    for private in (
        b"Private OCR",
        b"Private description",
        b"private-invoice.pdf",
        b"private@example",
        b"Private customer",
    ):
        assert private not in exported
    rows = json.loads(exported)["invoice_records"]
    assert (
        rows[0]["original_extraction"]["fields"]["grand_total"]["value"]
        == "1234567890123456.01"
    )
    with ZipFile(BytesIO(delivery.files[CSV].data)) as archive:
        register_rows = list(
            csv.DictReader(
                StringIO(archive.read("csv/invoice-register.csv").decode("utf-8-sig"))
            )
        )
        assert register_rows[0]["Invoice number"].startswith("'=")
        assert not register_rows[0]["Source filename"]
        assert b",-2.15," in archive.read("csv/line-items.csv")
    with ZipFile(BytesIO(delivery.files[ZIP].data)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        for entry in manifest["files"]:
            assert (
                hashlib.sha256(archive.read(entry["path"])).hexdigest()
                == entry["sha256"]
            )
        assert not any(
            name.startswith(("originals/", "extracted-text/"))
            for name in archive.namelist()
        )
    assert safe_name(r"..\..\CON") == "invoiceiq"
    assert csv_text(" \t＝5") == "' \t＝5"
    with pytest.raises(c.ReportError, match="size limit"):
        generate(
            build_report(collect(replace(config, max_bytes=10), saved, {})), (ZIP,)
        )


def test_opt_in_archive_uses_safe_paths_and_manifests():
    record = _record("record")
    config = c.ReportConfig(
        as_of=CUTOFF,
        source=c.Source.SESSION,
        include_unreviewed=True,
        include_sensitive=True,
        include_originals=True,
        include_text=True,
    )
    report = build_report(collect(config, reviews={record.id: record}))
    delivery = generate(
        report,
        (ZIP,),
        original=lambda _: (r"../outside\unsafe.pdf", b"synthetic PDF bytes"),
    )
    with ZipFile(BytesIO(delivery.files[ZIP].data)) as archive:
        assert archive.read("originals/00001-unsafe.pdf") == b"synthetic PDF bytes"
        assert archive.read("extracted-text/00001-record.txt") == b"Private OCR text"
        assert json.loads(archive.read("manifest.json"))["original_files"] == 1
    assert not collect(config).rows


def test_values_with_missing_financial_inputs_do_not_become_zero():
    record = _record("missing")
    record.current.fields.pop("amount_paid")
    record.current.fields.pop("total_tax")
    record.current.fields.pop("grand_total")
    cfg = c.ReportConfig(as_of=CUTOFF, source=c.Source.SESSION, include_unreviewed=True)
    report = build_report(collect(cfg, reviews={record.id: record}))
    row = _sheet(report, c.REGISTER)[0]
    assert row["Grand total"] is None and row["Amount paid"] is None
    assert _sheet(report, c.AGING) == []
    assert report.metadata["warnings"]
