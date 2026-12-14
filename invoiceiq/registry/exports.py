"""Lossless JSON and formula-safe CSV for selected registry data."""

import csv
import json
from datetime import date
from io import StringIO

from invoiceiq.core.spreadsheet import safe_csv_value

from .payments import balance
from .repository import Details, Entry


def export_csv(rows: list[dict]) -> str:
    """Serialize displayed fields while escaping formula-like cells."""
    if not rows:
        return ""
    columns = list(dict.fromkeys(key for row in rows for key in row))
    buffer = StringIO(newline="")
    writer = csv.DictWriter(buffer, columns)
    csv.writer(buffer).writerow(map(safe_csv_value, columns))
    for row in rows:
        writer.writerow({key: safe_csv_value(value) for key, value in row.items()})
    return buffer.getvalue()


def registry_row(entry: Entry, as_of: date) -> dict:
    """Return a flat invoice projection without merging currencies."""
    invoice = entry.invoice
    statement = balance(invoice, entry.payments, as_of)
    return {
        "ID": invoice.id,
        "Invoice": invoice.number,
        "Vendor": entry.vendor,
        "Invoice date": invoice.invoice_date,
        "Due date": invoice.due_date,
        "Currency": invoice.currency,
        "Grand total": invoice.grand_total,
        "Paid": statement.paid,
        "Balance": statement.outstanding,
        "Payment status": statement.status.value,
        "Review": invoice.review_status,
        "Validation": invoice.validation_status,
        "Origin": entry.source,
        "Archived": bool(invoice.archived_at),
    }


def invoice_json(details: list[Details]) -> str:
    """Export structured snapshots and payment entries without original file bytes."""
    return json.dumps(
        [
            {
                "invoice_id": view.entry.invoice.id,
                "origin": view.document.source,
                "revision": view.entry.invoice.revision,
                "archived": bool(view.entry.invoice.archived_at),
                "original_extraction": view.versions[0].snapshot,
                "review": view.versions[-1].snapshot,
                "payments": payment_rows(view),
                "audit": audit_rows(view),
            }
            for view in details
        ],
        default=str,
        ensure_ascii=False,
        indent=2,
    )


def payment_rows(view: Details) -> list[dict]:
    """Export both signed ledger events and reversal references."""
    return [
        {
            "payment": p.id,
            "invoice": p.invoice_id,
            "date": p.paid_on,
            "amount": p.amount,
            "currency": p.currency,
            "method": p.method,
            "reference": p.reference,
            "notes": p.notes,
            "reverses": p.reverses_id,
        }
        for p in view.entry.payments
    ]


def audit_rows(view: Details) -> list[dict]:
    """Export review and registry actions in chronological order."""
    return [
        {
            "event": row.id,
            "action": row.action,
            "reviewer": row.reviewer,
            "timestamp_utc": row.created_at,
            "details": row.details,
        }
        for row in view.events
    ]
