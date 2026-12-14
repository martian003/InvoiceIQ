"""Exercise shipped migrations, SQLite persistence, captured review evidence and privacy boundaries."""

import json
import sqlite3
from datetime import date
from decimal import Decimal

import pymupdf
import pytest
from sqlalchemy import inspect, select

from invoiceiq.demo.dataset import DatasetConfig, generate_dataset
from invoiceiq.registry import models as m
from invoiceiq.registry.db import Database, RegistryError
from invoiceiq.registry.exports import export_csv, invoice_json, registry_row
from invoiceiq.registry.repository import Filters, Intake, Registry
from invoiceiq.registry.seed import seed_demo
from invoiceiq.semantic.models import InvoiceField, InvoiceItem
from invoiceiq.semantic.service import process_invoice
from invoiceiq.validation.review import (
    approve,
    begin,
    create_record,
    ready,
    reopen,
    save,
)

D = Decimal


def reviewed(
    key: str, *, amount="10.000000000007", code="EUR", number=None, approved=False
):
    """Build a digital invoice and attach an explicit fixture ledger amount."""
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text((30, 30), f"Invoice Number: {number or key.upper()}")
        page.insert_text((30, 55), "Invoice Date: 2025-01-01")
        page.insert_text((30, 75), "Due Date: 2025-02-01")
        page.insert_text((30, 95), "Supplier: Example Paper")
        page.insert_text((30, 120), f"Currency: {code}")
        page.insert_text((30, 145), f"Grand Total: {amount}")
        content = pdf.tobytes()
    result = process_invoice(f"{key}.pdf", content)
    result.invoice.fields.update(
        {
            "grand_total": InvoiceField(value=D(amount)),
            "amount_paid": InvoiceField(value=D(0)),
            "vendor_name": InvoiceField(value="Example Paper"),
            "vendor_email": InvoiceField(value="paper@example.invalid"),
            "customer_name": InvoiceField(value="Test Customer"),
            "subtotal": InvoiceField(value=D(amount)),
        }
    )
    result.invoice.items = [
        InvoiceItem(
            page=1,
            fields={
                "description": InvoiceField(value="Paper"),
                "unit": InvoiceField(value="box"),
                "quantity": InvoiceField(value=D("1.25")),
                "unit_price": InvoiceField(value=D(amount)),
                "total": InvoiceField(value=D(amount)),
            },
        )
    ]
    record = create_record(key, result)
    if approved:
        begin(record)
        ready(record)
        approve(record, confirmed=True)
    return (
        record,
        Intake(metadata=result.document.metadata, method="digital", duration=0.1),
        content,
    )


def test_migration_foreign_keys_and_no_unmanaged_overwrite(tmp_path):
    path = tmp_path / "data.sqlite3"
    db = Database(path)
    with db.engine.connect() as connection:
        assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1
        assert (
            connection.exec_driver_sql(
                "SELECT version_num FROM alembic_version"
            ).scalar()
            == "0001"
        )
    assert len(inspect(db.engine).get_table_names()) == 12
    with (
        pytest.raises(RegistryError, match="rolled back"),
        db.session(write=True) as session,
    ):
        session.add(
            m.Invoice(
                id="orphan", review_status="needs_review", validation_status="pending"
            )
        )
    assert not Registry(db).exists("orphan")
    db.close()
    unrelated = tmp_path / "other.sqlite3"
    with sqlite3.connect(unrelated) as connection:
        connection.execute("CREATE TABLE unrelated (value TEXT)")
    with pytest.raises(RegistryError, match="unmanaged"):
        Database(unrelated)
    with sqlite3.connect(unrelated) as connection:
        assert connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall() == [("unrelated",)]


def test_persistence_exact_precision_and_review_updates_after_restart(tmp_path):
    path = tmp_path / "registry.sqlite3"
    db = Database(path)
    registry = Registry(db)
    record, intake, _ = reviewed("invoice-a", approved=True)
    assert registry.save(record, intake) == 1
    assert registry.save(record, intake) == 1
    db.close()

    db = Database(path)
    registry = Registry(db)
    saved = registry.details(record.id)
    assert saved.entry.invoice.grand_total == D("10.000000000007")
    assert saved.vendor.email == "paper@example.invalid"
    assert saved.customer.name == "Test Customer"
    assert saved.lines[0].quantity == D("1.25")
    assert saved.lines[0].unit_price == D("10.000000000007")
    assert saved.document.original_bytes is None
    assert saved.review.current.fields["invoice_number"].source is not None
    assert saved.review.state.value == "approved"
    assert [item.revision for item in saved.versions] == [0, 1]
    assert any(event.action == "approved" for event in saved.events)
    reopen(saved.review)
    save(saved.review, {"grand_total": "11.000000000008"})
    assert registry.save(saved.review, expected_revision=1) == 2
    with pytest.raises(RegistryError, match="stale"):
        registry.save(record, expected_revision=1)
    edited = registry.details(record.id)
    assert edited.entry.invoice.grand_total == D("11.000000000008")
    assert edited.entry.invoice.review_status == "under_review"
    assert (
        edited.versions[0].snapshot["fields"]["grand_total"]["value"]
        == "10.000000000007"
    )
    assert json.loads(invoice_json([edited]))[0]["revision"] == 2
    registry.archive(record.id, archived=True)
    assert (
        registry.page()[1] == 0 and registry.page(Filters(archived="archived"))[1] == 1
    )
    registry.archive(record.id, archived=False)
    assert registry.page()[1] == 1
    assert registry.original_file(record.id) is None
    db.close()


def test_rollback_idempotency_duplicate_scope_and_safe_file_retention(tmp_path):
    registry = Registry(Database(tmp_path / "safe.sqlite3"))
    first, intake, data = reviewed("first")
    duplicate = first.model_copy(update={"id": "different-upload"})
    with pytest.raises(RegistryError, match="exact file"):
        registry.save_batch([(first, intake), (duplicate, intake)])
    assert registry.page()[1] == 0
    assert registry.vendors() == []
    registry.save(
        first,
        Intake(metadata=intake.metadata, content=data, original_name="../shown.pdf"),
    )
    assert registry.original_file(first.id) == ("first.pdf", data)
    assert registry.details(first.id).document.original_name == "shown.pdf"
    assert registry.save(first, intake) == 1
    assert len(registry.duplicate_inputs()) == 1
    clean = Registry(Database())
    with pytest.raises(RegistryError, match="local persistent"):
        clean.save(first, Intake(metadata=intake.metadata, content=data))
    assert clean.page()[1] == 0
    assert clean.original_file(first.id) is None
    with pytest.raises(RegistryError, match="only"):
        clean.database.backup()
    backup = tmp_path / "backup.sqlite3"
    backup.write_bytes(registry.database.backup())
    with sqlite3.connect(backup) as connection:
        assert connection.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert connection.execute("SELECT count(*) FROM invoices").fetchone() == (1,)
    registry.database.close()
    clean.database.close()


def test_filtering_exact_decimal_pagination_and_formula_escaping():
    db = Database()
    registry = Registry(db)
    first, i, _ = reviewed("first", amount="10.000000000007", number="IL-01")
    second, j, _ = reviewed("second", amount="10.000000000006", number="IL-02")
    registry.save_batch([(first, i), (second, j)])
    rows, count = registry.page(Filters(minimum=D("10.000000000007")), limit=1)
    assert count == 1 and rows[0].invoice.id == "first"
    assert (
        registry.page(Filters(sort="amount"), offset=1, limit=1)[0][0].invoice.id
        == "second"
    )
    assert registry.page(Filters(query="IL-0"))[1] == 2
    assert registry.page(Filters(query="%"))[1] == 0
    assert export_csv([{"value": "=SUM(2)"}]).splitlines()[-1] == "'=SUM(2)"
    assert registry_row(rows[0], date(2025, 1, 1))["Grand total"] == D(
        "10.000000000007"
    )
    db.close()


def test_isolated_demo_seed_repeat_does_not_expose_peer_registry(tmp_path):
    root = tmp_path / "synthetic"
    generate_dataset(
        root, DatasetConfig(count=16, seed=42, scanned=0, images=0, challenging=0.2)
    )
    first, second = Registry(Database()), Registry(Database())
    count = seed_demo(first, root)
    assert count > 0
    assert seed_demo(first, root) == 0
    assert first.page()[1] == count and second.page()[1] == 0
    with first.database.session() as session:
        assert set(session.scalars(select(m.Document.source))) == {"synthetic"}
        assert set(session.scalars(select(m.Document.processed_at))) == {None}
    first.database.close()
    second.database.close()
