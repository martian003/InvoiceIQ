"""Explicit, idempotent synthetic registry seeding from the Phase 1 corpus."""

import json
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

from invoiceiq.core.config import DEMO_DIR
from invoiceiq.demo.evaluate_validation import prepared_invoice
from invoiceiq.extraction.models import Status
from invoiceiq.semantic.models import InvoiceField
from invoiceiq.validation.models import Policy
from invoiceiq.validation.review import ReviewRecord, approve, begin, ready, revalidate

from . import models as m
from .payments import _insert
from .repository import Intake, Registry, _save, add_event


def seed_demo(registry: Registry, root: Path = DEMO_DIR) -> int:
    """Insert a bounded synthetic subset without reading invoice image bytes or running OCR."""
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    selected = []
    for code in ("INR", "USD", "EUR", "GBP"):
        selected.extend(
            [
                row
                for row in manifest["documents"]
                if row["currency"] == code
                and not row["challenging"]
                and not row["duplicate"]["relationship"]
            ][:3]
        )
    near = next(
        (
            row
            for row in manifest["documents"]
            if row["duplicate"]["relationship"] == "near"
        ),
        None,
    )
    if near:
        selected.extend(
            row
            for row in manifest["documents"]
            if row["document_id"]
            in {near["document_id"], near["duplicate"]["source_id"]}
        )
    count = 0
    with registry.database.session(write=True) as session:
        for position, row in enumerate(selected):
            key = f"synthetic-{row['document_id']}"
            if session.get(m.Invoice, key):
                continue
            annotation = (root / row["annotation_path"]).resolve()
            if annotation.parent != (root / "annotations").resolve():
                raise ValueError("The synthetic annotation path is invalid.")
            label = json.loads(annotation.read_text(encoding="utf-8"))["displayed"]
            data, pricing = prepared_invoice(label)
            data.fields["invoice_type"] = InvoiceField(
                value=row["category"].replace("_", " ").title()
            )
            if label.get("vendor", {}):
                address = label["vendor"].get("address") or {}
                data.fields["vendor_address"] = InvoiceField(
                    value="\n".join(value for value in address.values() if value)
                )
            data.fields["amount_paid"] = InvoiceField(value=Decimal(0))
            policy = Policy(
                pricing=pricing,
                line_totals_include_tax=True,
                discount_before_tax=False,
                absent_zero=frozenset({"additional_charges"}),
            )
            record = ReviewRecord(
                id=key,
                filename=f"{key}.{row['document_path'].rsplit('.', 1)[-1]}",
                sha256="",
                document_type=row["format"],
                processing_status=Status.PENDING,
                original_json=data.model_dump_json(),
                current=data,
                explicit_policy=policy,
            )
            revalidate(record)
            if (
                not row["challenging"]
                and not row["duplicate"]["relationship"]
                and not record.report.blocking
            ):
                begin(record)
                ready(record)
                approve(record, confirmed=True)
            for event in record.history:
                event.reviewer = "Synthetic demo"
            _save(session, record, Intake(source="synthetic"), None)
            add_event(
                session,
                key,
                "demo_seeded",
                {"origin": "synthetic structured corpus"},
                reviewer="Synthetic demo",
            )
            invoice = session.get(m.Invoice, key)
            if (
                record.state.value == "approved"
                and position % 3 in {1, 2}
                and invoice.invoice_date
                and invoice.grand_total is not None
                and invoice.grand_total > 0
            ):
                amount = (
                    invoice.grand_total
                    if position % 3 == 2
                    else (invoice.grand_total / 2).quantize(Decimal("0.01"))
                )
                if amount:
                    _insert(
                        session,
                        invoice,
                        amount,
                        invoice.invoice_date + timedelta(days=12),
                        method="Synthetic example",
                        reference=f"DEMO-{position + 1}",
                        entry_id=f"{key}-payment",
                    )
            count += 1
    return count
