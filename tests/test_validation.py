"""Exercise Decimal validation, evidence policy, duplicate decisions and session exports."""

import json
from datetime import date
from decimal import Decimal as D
from io import BytesIO
from zipfile import ZipFile

import pymupdf
import pytest

from invoiceiq.extraction.models import Method
from invoiceiq.semantic.models import (
    Evidence,
    FieldStatus,
    InvoiceData,
    InvoiceField,
    InvoiceItem,
)
from invoiceiq.semantic.service import process_invoice
from invoiceiq.validation.duplicates import (
    DuplicateClass,
    DuplicateInput,
    detect_duplicates,
)
from invoiceiq.validation.exports import (
    audit_json,
    corrected_json,
    review_zip,
    reviewed_summary,
    validation_csv,
)
from invoiceiq.validation.models import CheckContext, Outcome, Policy, Severity
from invoiceiq.validation.review import (
    ReviewError,
    ReviewState,
    approve,
    begin,
    create_record,
    decide_duplicate,
    ready,
    refresh_duplicates,
    reject,
    reopen,
    save,
)
from invoiceiq.validation.service import validate, validate_batch


def fields(**values):
    return {
        key: InvoiceField(value=value, status=FieldStatus.EXTRACTED)
        for key, value in values.items()
    }


def invoice(**overrides):
    values = {
        "invoice_number": "V-550",
        "vendor_name": "Honest Parts",
        "customer_name": "Buyer",
        "invoice_date": date(2025, 3, 1),
        "due_date": date(2025, 3, 31),
        "payment_terms": "Net 30",
        "currency": "INR",
        "grand_total": D("118.60"),
        "subtotal": D(90),
        "cgst": D("8.10"),
        "sgst": D("8.10"),
        "total_tax": D("16.20"),
        "discount": D("2.60"),
        "shipping": D(10),
        "additional_charges": D(5),
        "amount_paid": D("18.60"),
        "amount_due": D(100),
    }
    return InvoiceData(
        fields=fields(**(values | overrides)),
        items=[
            InvoiceItem(
                page=1,
                fields=fields(
                    description="Original part",
                    quantity=D(2),
                    unit_price=D(50),
                    discount=D(10),
                    tax_rate=D(18),
                    tax_amount=D("16.20"),
                    total=D("106.20"),
                ),
            )
        ],
    )


def _check(report, key):
    return next(issue for issue in report.findings if issue.rule_id == key)


def policy(**kwargs):
    return Policy(
        **(
            {
                "pricing": False,
                "line_totals_include_tax": True,
                "discount_before_tax": False,
            }
            | kwargs
        )
    )


def test_tax_exclusive_shipping_discounts_components_and_balance():
    data = invoice()
    report = validate(CheckContext(invoice=data, policy=policy()))
    assert not report.blocking
    assert all(
        _check(report, key).status == Outcome.PASSED
        for key in (
            "line_tax",
            "line_total",
            "item_subtotal",
            "tax_rollup",
            "tax_components",
            "grand_total",
            "balance",
        )
    )
    assert _check(report, "grand_total").expected == D("118.60")


def test_tax_inclusive_percentage_and_rounded_reference():
    data = invoice(grand_total=D("118.60"))
    data.items[0].fields.update(
        fields(unit_price=D(59), discount_rate=D(10), discount=D("11.80"))
    )
    report = validate(CheckContext(invoice=data, policy=policy(pricing=True)))
    assert _check(report, "discount_amount").expected == D("11.80")
    assert _check(report, "line_tax").expected == D("16.20")
    assert _check(report, "line_total").status == Outcome.PASSED


def test_incorrect_subtotal_grand_total_and_tolerance_keep_observed_distinct():
    data = invoice(subtotal=D(95), grand_total=D(119))
    report = validate(CheckContext(invoice=data, policy=policy()))
    assert _check(report, "item_subtotal").difference == D(5)
    outcome = _check(report, "grand_total")
    assert outcome.status == Outcome.FAILED and outcome.severity == Severity.CRITICAL
    assert data.fields["grand_total"].value == D(119)
    rounded = validate(
        CheckContext(invoice=invoice(grand_total=D("118.61")), policy=policy())
    )
    assert _check(rounded, "grand_total").status == Outcome.PASSED
    strict = validate(
        CheckContext(
            invoice=invoice(grand_total=D("118.61")), policy=policy(rounding=D(0))
        )
    )
    assert _check(strict, "grand_total").status == Outcome.FAILED


def test_unknown_amounts_exempt_zero_and_credit_note():
    data = invoice(additional_charges=None)
    assert (
        _check(
            validate(CheckContext(invoice=data, policy=policy())), "grand_total"
        ).status
        == Outcome.UNABLE
    )
    assert _check(
        validate(
            CheckContext(
                invoice=data,
                policy=policy(absent_zero=frozenset({"additional_charges"})),
            )
        ),
        "grand_total",
    ).expected == D("113.60")
    exempt = invoice(
        invoice_type="Tax-Exempt Invoice", total_tax=D(0), cgst=None, sgst=None
    )
    assert (
        _check(
            validate(CheckContext(invoice=exempt, policy=policy())), "tax_exemption"
        ).status
        == Outcome.PASSED
    )
    credit = invoice(
        invoice_type="Credit Note",
        subtotal=D(-10),
        total_tax=D(0),
        discount=D(0),
        shipping=D(0),
        additional_charges=D(0),
        grand_total=D(-10),
        cgst=None,
        sgst=None,
        amount_due=None,
        amount_paid=None,
    )
    credit.items[0].fields = fields(
        description="Credit",
        quantity=D(1),
        unit_price=D(-10),
        discount=D(0),
        tax_rate=D(0),
        tax_amount=D(0),
        total=D(-10),
    )
    outcome = validate(CheckContext(invoice=credit, policy=policy()))
    assert (
        not outcome.blocking and _check(outcome, "grand_total").status == Outcome.PASSED
    )


def test_required_causes_dates_tax_structure_and_mixed_currency():
    data = invoice(
        invoice_number=None,
        customer_name=None,
        due_date="2025-02-31",
        currency="INR",
        vendor_tax_id="INVALID",
        invoice_date=date(2025, 3, 1),
    )
    data.fields["invoice_date"] = InvoiceField(status=FieldStatus.AMBIGUOUS)
    data.items[0].fields.update(fields(currency="USD"))
    report = validate(
        CheckContext(
            invoice=data,
            policy=policy(require_customer=True, require_vendor_tax_id=True),
            absent_confirmed=frozenset({"invoice_number"}),
            extraction_missing=frozenset({"customer_name"}),
        )
    )
    assert _check(report, "required_invoice_number").cause == "missing_from_document"
    assert _check(report, "required_customer_name").cause == "missing_from_extraction"
    assert _check(report, "invoice_date_format").status == Outcome.UNABLE
    assert _check(report, "due_date_format").status == Outcome.FAILED
    assert _check(report, "mixed_currency").severity == Severity.CRITICAL
    assert _check(report, "currency_reconciliation").status == Outcome.UNABLE
    data.items[0].fields.pop("currency")
    report = validate(
        CheckContext(invoice=data, policy=policy(require_vendor_tax_id=True))
    )
    assert _check(report, "gstin_structure").status == Outcome.FAILED
    data.fields["vendor_tax_id"] = InvoiceField(value="29AADFV7589C1ZX")
    assert (
        _check(
            validate(
                CheckContext(invoice=data, policy=policy(require_vendor_tax_id=True))
            ),
            "gstin_structure",
        ).status
        == Outcome.PASSED
    )
    unsupported = invoice(currency="AAA", due_date=date(2025, 1, 1))
    outcomes = list(
        validate_batch([CheckContext(invoice=unsupported, policy=policy())])
    )
    assert _check(outcomes[0], "currency").status == Outcome.FAILED
    assert _check(outcomes[0], "date_order").status == Outcome.FAILED


def test_partial_and_normalization_quality_are_reported():
    data = invoice()
    data.fields["subtotal"] = InvoiceField(
        value=D(90),
        status=FieldStatus.REQUIRES_REVIEW,
        source=Evidence(
            raw="9O.00", page=1, method=Method.OCR, score=78, ocr_confidence=0.4
        ),
        warnings=["Verify OCR normalization."],
    )
    report = validate(CheckContext(invoice=data, policy=policy(), partial=True))
    issue = _check(report, "extraction_evidence")
    assert issue.source.ocr_confidence == 0.4 and issue.status == Outcome.WARNING
    assert _check(report, "partial_processing").status == Outcome.UNABLE


def test_exact_vendor_identifier_near_and_distinct_pairs():
    primary = DuplicateInput("a", "same", invoice(), "sample document")
    duplicate = DuplicateInput("b", "same", invoice(vendor_name="Different"), "")
    strong = DuplicateInput("c", "another", invoice(), "sample document")
    near = DuplicateInput(
        "d", "near", invoice(grand_total=D("120.60")), "sample document"
    )
    other = DuplicateInput(
        "e", "different", invoice(vendor_name="Bright Tools"), "sample document"
    )
    consecutive = DuplicateInput(
        "f",
        "next",
        invoice(invoice_number="V-551", invoice_date=date(2025, 3, 2)),
        "sample document",
    )
    report = detect_duplicates(primary, [duplicate, strong, near, other, consecutive])
    assert [item.classification for item in report.candidates] == [
        DuplicateClass.EXACT,
        DuplicateClass.STRONG,
        DuplicateClass.POSSIBLE,
    ]
    assert report.candidates[-1].conflicts == ["Grand totals differ"]
    blank = DuplicateInput("blank", "", InvoiceData(fields={}))
    assert (
        detect_duplicates(blank, [primary]).classification
        == DuplicateClass.INSUFFICIENT
    )


def _record(key="record", data=None):
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((30, 50), "Invoice No: V-550")
        result = process_invoice("test.pdf", pdf.tobytes())
    result.invoice = data or invoice()
    return create_record(key, result, policy())


def test_states_corrections_atomic_original_audit_and_override():
    record = _record(data=invoice(grand_total=D(900)))
    assert record.state == ReviewState.NEEDS
    with pytest.raises(ReviewError):
        approve(record, confirmed=True)
    begin(record)
    with pytest.raises(ReviewError):
        save(record, {"grand_total": "bad currency"})
    assert record.current.fields["grand_total"].value == D(900)
    save(
        record,
        {"grand_total": "118.60"},
        [(0, {"description": "Corrected item"}), (None, {"description": "Added"})],
    )
    assert record.current.items[1].page is None
    assert record.original.items[0].fields["description"].value == "Original part"
    assert record.original.fields["grand_total"].value == D(900)
    assert (
        record.history[-1].validation_before.blocking
        and record.history[-1].validation_after
    )
    assert record.history[-1].timestamp.tzinfo is not None
    assert record.history[-1].changes["grand_total"]["after"] == D("118.60")
    save(
        record,
        {},
        resets=("grand_total",),
        item_rows=[(0, {"description": "Corrected item"})],
    )
    ready(record)
    with pytest.raises(ReviewError, match="override"):
        approve(record, confirmed=True)
    approve(record, confirmed=True, reason="Checked approved exception in source.")
    assert record.state == ReviewState.APPROVED and record.history[-1].reason
    reopen(record)
    reject(record, confirmed=True, reason="Document superseded.")
    assert record.state == ReviewState.REJECTED


def test_duplicate_review_and_safe_origin_exports():
    first, second = _record("first"), _record("second")
    first.sha256 = second.sha256 = "same"
    records = {first.id: first, second.id: second}
    refresh_duplicates(records)
    assert first.state == ReviewState.NEEDS
    begin(first)
    with pytest.raises(ReviewError, match="duplicate"):
        ready(first)
    decide_duplicate(
        first, "second", confirm=False, reason="Reviewed as distinct correction."
    )
    ready(first)
    begin(second)
    decide_duplicate(
        second, "first", confirm=True, reason="Matches the original upload."
    )
    assert second.state == ReviewState.DUPLICATE
    reopen(second)
    assert second.open_candidates
    original = second.original_json
    save(second, {"vendor_name": "=HYPERLINK(1)"})
    assert second.original_json == original
    assert "'=HYPERLINK(1)" in reviewed_summary([second])
    assert "observed,expected,difference" in validation_csv(second)
    assert "original_extraction" in json.loads(corrected_json(second))
    assert json.loads(audit_json(second))[-1]["action"] == "corrections_saved"
    second.filename = "../../safe.pdf"
    with ZipFile(BytesIO(review_zip([second]))) as archive:
        assert "001-safe/audit.json" in archive.namelist()
        assert len(archive.namelist()) == 7
