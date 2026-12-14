"""Append-only manual payment operations and dated invoice balances."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from invoiceiq.validation.review import ReviewState

from . import models as m
from .db import RegistryError
from .repository import Registry, add_event, get_invoice

ZERO = Decimal(0)


class PaymentStatus(StrEnum):
    """Balance-based payment states with an explicit unknown state."""

    UNKNOWN = "unknown"
    UNPAID = "unpaid"
    PARTIAL = "partially_paid"
    PAID = "paid"
    OVERDUE = "overdue"
    CREDIT = "credit_balance"


@dataclass(frozen=True)
class Balance:
    """Invoice-date opening amount and later recorded cash movement."""

    opening_paid: Decimal | None
    manual_paid: Decimal
    paid: Decimal | None
    outstanding: Decimal | None
    status: PaymentStatus
    overdue: bool


def balance(
    invoice: m.Invoice, payments: tuple[m.Payment, ...], as_of: date
) -> Balance:
    """Calculate balances from a dated opening amount and ledger events through the cutoff."""
    manual = sum((event.amount for event in payments if event.paid_on <= as_of), ZERO)
    if invoice.invoice_date and invoice.invoice_date > as_of:
        return Balance(None, ZERO, None, None, PaymentStatus.UNKNOWN, False)
    opening = invoice.opening_override
    if opening is None:
        stated = invoice.extracted_paid
        billed, due = invoice.grand_total, invoice.extracted_due
        inferred = billed - due if billed is not None and due is not None else None
        if stated is not None and inferred is not None and stated != inferred:
            opening = None
        else:
            opening = stated if stated is not None else inferred
        if opening is not None and opening < ZERO:
            opening = None
    # An undated opening figure has no defensible historical anchor.
    if opening is None or (opening != ZERO and invoice.invoice_date is None):
        return Balance(None, manual, None, None, PaymentStatus.UNKNOWN, False)
    paid = opening + manual
    outstanding = (
        invoice.grand_total - paid if invoice.grand_total is not None else None
    )
    overdue = bool(
        outstanding is not None
        and outstanding > ZERO
        and invoice.due_date
        and invoice.due_date < as_of
    )
    if outstanding is None:
        status = PaymentStatus.UNKNOWN
    elif outstanding < ZERO:
        status = PaymentStatus.CREDIT
    elif outstanding == ZERO:
        status = PaymentStatus.PAID
    elif overdue:
        status = PaymentStatus.OVERDUE
    else:
        status = PaymentStatus.PARTIAL if paid > ZERO else PaymentStatus.UNPAID
    return Balance(opening, manual, paid, outstanding, status, overdue)


def _modifiable(session: Session, key: str) -> m.Invoice:
    invoice = get_invoice(session, key)
    if invoice.archived_at or invoice.review_status in {
        ReviewState.DUPLICATE,
        ReviewState.REJECTED,
    }:
        raise RegistryError(
            "Restore or reopen this invoice before recording payment activity."
        )
    if not invoice.currency:
        raise RegistryError(
            "Save a verified invoice currency before recording payments."
        )
    return invoice


def _positive(amount: Decimal, *, allow_zero: bool = False) -> None:
    if (
        not isinstance(amount, Decimal)
        or not amount.is_finite()
        or amount < ZERO
        or (not allow_zero and not amount)
    ):
        raise RegistryError(
            "Enter a finite positive Decimal amount."
            if not allow_zero
            else "Enter a finite, non-negative Decimal amount."
        )
    if amount.adjusted() >= 18 or (amount.as_tuple().exponent < -12):
        raise RegistryError(
            "Payment amounts support 18 integer and 12 fractional digits."
        )


def set_opening_balance(
    registry: Registry, key: str, paid: Decimal, reason: str
) -> None:
    """Record an explicit historical paid baseline and audit any correction."""
    _positive(paid, allow_zero=True)
    if not reason.strip() or len(reason) > 1500:
        raise RegistryError(
            "Give a reason of up to 1,500 characters for changing opening paid."
        )
    with registry.database.session(write=True) as session:
        invoice = _modifiable(session, key)
        if paid == invoice.opening_override:
            return
        invoice.updated_at = m.now()
        add_event(
            session,
            key,
            "opening_paid_set",
            {
                "before": str(invoice.opening_override)
                if invoice.opening_override is not None
                else None,
                "after": str(paid),
                "reason": reason.strip(),
            },
        )
        invoice.opening_override = paid


def _insert(
    session: Session,
    invoice: m.Invoice,
    amount: Decimal,
    paid_on: date,
    *,
    method: str = "",
    reference: str = "",
    notes: str = "",
    entry_id: str | None = None,
) -> str:
    _positive(amount)
    if invoice.invoice_date and paid_on < invoice.invoice_date:
        raise RegistryError(
            "Use opening paid for money received before the invoice issue date."
        )
    if any(
        len(value) > bound
        for value, bound in ((method, 120), (reference, 240), (notes, 1500))
    ):
        raise RegistryError("The payment method, reference or notes are too long.")
    key = entry_id or uuid4().hex
    values = (
        invoice.id,
        paid_on,
        amount,
        invoice.currency,
        method.strip() or None,
        reference.strip() or None,
        notes.strip() or None,
    )
    existing = session.get(m.Payment, key)
    if existing:
        old = (
            existing.invoice_id,
            existing.paid_on,
            existing.amount,
            existing.currency,
            existing.method,
            existing.reference,
            existing.notes,
        )
        if old == values and existing.reverses_id is None:
            return key
        raise RegistryError(
            "The payment request identifier already belongs to another event."
        )
    session.add(
        m.Payment(
            id=key,
            invoice_id=values[0],
            paid_on=values[1],
            amount=values[2],
            currency=values[3],
            method=values[4],
            reference=values[5],
            notes=values[6],
        )
    )
    invoice.updated_at = m.now()
    add_event(
        session,
        invoice.id,
        "payment_recorded",
        {
            "payment": key,
            "amount": str(amount),
            "currency": invoice.currency,
            "paid_on": paid_on.isoformat(),
        },
    )
    return key


def record_payment(
    registry: Registry,
    key: str,
    amount: Decimal,
    paid_on: date,
    *,
    method: str = "",
    reference: str = "",
    notes: str = "",
    entry_id: str | None = None,
) -> str:
    """Append a dated manual payment in the invoice currency."""
    with registry.database.session(write=True) as session:
        invoice = _modifiable(session, key)
        return _insert(
            session,
            invoice,
            amount,
            paid_on,
            method=method,
            reference=reference,
            notes=notes,
            entry_id=entry_id,
        )


def _reverse(
    session: Session, invoice: m.Invoice, payment_id: str, paid_on: date, reason: str
) -> str:
    old = session.get(m.Payment, payment_id)
    if not old or old.invoice_id != invoice.id or old.reverses_id is not None:
        raise RegistryError("Choose a matching original payment to reverse.")
    if paid_on < old.paid_on or not reason.strip() or len(reason) > 1500:
        raise RegistryError(
            "Use a reversal date on or after the original payment and give a reason."
        )
    if session.scalar(select(m.Payment.id).where(m.Payment.reverses_id == payment_id)):
        raise RegistryError("This payment was already reversed.")
    key = uuid4().hex
    session.add(
        m.Payment(
            id=key,
            invoice_id=invoice.id,
            paid_on=paid_on,
            amount=-old.amount,
            currency=old.currency,
            notes=reason.strip(),
            reverses_id=payment_id,
        )
    )
    invoice.updated_at = m.now()
    add_event(
        session,
        invoice.id,
        "payment_reversed",
        {
            "payment": payment_id,
            "reversal": key,
            "amount": str(-old.amount),
            "paid_on": paid_on.isoformat(),
            "reason": reason.strip(),
        },
    )
    return key


def reverse_payment(
    registry: Registry, key: str, payment_id: str, paid_on: date, reason: str
) -> str:
    """Append a reversal and keep the historical original entry."""
    with registry.database.session(write=True) as session:
        return _reverse(session, _modifiable(session, key), payment_id, paid_on, reason)


def correct_payment(
    registry: Registry,
    key: str,
    payment_id: str,
    paid_on: date,
    amount: Decimal,
    reason: str,
) -> str:
    """Reverse and replace a payment in one transaction, effective on the selected date."""
    with registry.database.session(write=True) as session:
        invoice = _modifiable(session, key)
        _reverse(session, invoice, payment_id, paid_on, reason)
        old = session.get(m.Payment, payment_id)
        return _insert(
            session,
            invoice,
            amount,
            paid_on,
            method=old.method or "",
            reference=old.reference or "",
            notes=reason,
        )
