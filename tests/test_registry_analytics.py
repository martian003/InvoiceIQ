"""Verify dated cash postings, currency partitioning and approved-only analytics."""

from datetime import date
from decimal import Decimal

import pytest
from test_registry import reviewed

from invoiceiq.registry.analytics import (
    aging,
    as_of_entries,
    by_currency,
    obligations,
    product_totals,
    time_series,
    totals,
    vendor_totals,
)
from invoiceiq.registry.db import Database, RegistryError
from invoiceiq.registry.payments import (
    PaymentStatus,
    balance,
    correct_payment,
    record_payment,
    reverse_payment,
    set_opening_balance,
)
from invoiceiq.registry.repository import Registry

D = Decimal


def test_payment_partial_full_credit_correction_and_history():
    db = Database()
    registry = Registry(db)
    record, intake, _ = reviewed("euro", amount="100.00", approved=True)
    registry.save(record, intake)
    key = record.id

    def statement(day):
        view = registry.details(key)
        return balance(view.entry.invoice, view.entry.payments, day)

    jan1, jan10, jan20, jan25 = (date(2025, 1, day) for day in (1, 10, 20, 25))
    assert statement(jan1).status == PaymentStatus.UNPAID
    first = record_payment(registry, key, D("40"), jan10, entry_id="client-request")
    assert (
        record_payment(registry, key, D("40"), jan10, entry_id="client-request")
        == first
    )
    assert statement(jan10).status == PaymentStatus.PARTIAL
    record_payment(registry, key, D("60"), jan20)
    assert statement(jan20).status == PaymentStatus.PAID
    assert statement(jan10).paid == D(40)
    third = record_payment(registry, key, D("5"), jan25)
    assert statement(jan25).status == PaymentStatus.CREDIT
    assert statement(jan25).outstanding == D(-5)
    reverse_payment(registry, key, third, jan25, "Duplicate posting")
    assert statement(jan25).outstanding == 0
    with pytest.raises(RegistryError, match="already reversed"):
        reverse_payment(registry, key, third, jan25, "Try again")
    with pytest.raises(RegistryError):
        correct_payment(registry, key, first, jan25, D(-1), "Invalid replacement")
    assert statement(jan25).paid == 100
    correct_payment(registry, key, first, jan25, D(30), "Fixed amount")
    assert statement(jan25).paid == D(90)
    assert statement(date(2025, 2, 2)).status == PaymentStatus.OVERDUE
    assert any(row.action == "payment_reversed" for row in registry.details(key).events)
    db.close()


def test_unknown_opening_and_printed_history_are_separate():
    db = Database()
    registry = Registry(db)
    record, intake, _ = reviewed("balance", amount="100.00")
    from invoiceiq.semantic.models import InvoiceField

    record.current.fields["amount_paid"] = InvoiceField()
    registry.save(record, intake)
    start = date(2025, 1, 15)
    record_payment(registry, record.id, D(10), start)
    view = registry.details(record.id)
    current = balance(view.entry.invoice, view.entry.payments, start)
    assert current.status == PaymentStatus.UNKNOWN and current.manual_paid == D(10)
    set_opening_balance(registry, record.id, D(20), "Verified printed prior payments")
    view = registry.details(record.id)
    assert balance(view.entry.invoice, view.entry.payments, start).paid == D(30)
    assert balance(
        view.entry.invoice, view.entry.payments, date(2025, 1, 10)
    ).paid == D(20)
    db.close()


def test_aging_monthly_vendor_totals_currency_and_approval_boundaries():
    db = Database()
    registry = Registry(db)
    rows = []
    for key, code, amount, approved in [
        ("first", "EUR", "100.00", True),
        ("other", "USD", "900.00", True),
        ("draft", "EUR", "33.00", False),
        ("archived", "EUR", "40.00", True),
    ]:
        record, intake, _ = reviewed(key, code=code, amount=amount, approved=approved)
        rows.append((record, intake))
    registry.save_batch(rows)
    registry.archive("archived", archived=True)
    date_paid = date(2025, 2, 10)
    record_payment(registry, "first", D(35), date_paid)
    cutoff = date(2025, 2, 28)
    entries = as_of_entries(registry.entries(), cutoff, approved_only=True)
    partitions = by_currency(entries)
    assert set(partitions) == {"EUR", "USD"}
    with pytest.raises(ValueError, match="currency"):
        totals(entries)
    eur = partitions["EUR"]
    assert totals(eur)["invoiced"] == D(100) and totals(eur)["outstanding"] == D(65)
    assert totals(eur)["average"] == D(100) and totals(eur)["paid"] == D(35)
    assert time_series(eur)[0]["period"] == "2025-01"
    assert vendor_totals(entries)[0]["concentration_percent"] == D(100)
    assert aging(eur, cutoff)[0] == {
        "currency": "EUR",
        "bucket": "1–30 days overdue",
        "invoices": 1,
        "balance": D(65),
    }
    earlier = date(2025, 1, 15)
    obs = obligations(
        as_of_entries(registry.entries(), earlier, approved_only=True), earlier
    )
    assert {row["outstanding"] for row in obs} == {D(100), D(900)}
    assert product_totals(registry, eur)[0]["quantity"] == D("1.25")
    assert totals([])["invoiced"] is None
    db.close()
