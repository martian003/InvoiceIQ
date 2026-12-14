"""Evaluate validation alone or actual document extraction followed by validation."""

import argparse
import csv
import json
from collections import Counter
from hashlib import sha256
from itertools import combinations
from pathlib import Path
from time import perf_counter

from invoiceiq.core.config import DEMO_DIR
from invoiceiq.core.models import Invoice
from invoiceiq.extraction.models import Settings
from invoiceiq.semantic.models import (
    FieldStatus,
    InvoiceData,
    InvoiceField,
    InvoiceItem,
)
from invoiceiq.semantic.service import process_invoice
from invoiceiq.validation.duplicates import DuplicateClass, DuplicateInput, compare_pair
from invoiceiq.validation.models import CheckContext, Outcome, Policy, Severity
from invoiceiq.validation.review import ReviewState, create_record, refresh_duplicates
from invoiceiq.validation.service import validate

_POLICY = Policy(
    require_customer=True,
    require_subtotal=True,
    require_tax=True,
    require_items=True,
    line_totals_include_tax=True,
    discount_before_tax=False,
    absent_zero=frozenset({"additional_charges"}),
)
_MISSING = {
    "metadata.number": "invoice_number",
    "metadata.invoice_date": "invoice_date",
    "vendor": "vendor_name",
    "taxes": "total_tax",
    "total_tax": "total_tax",
}


def _field(value) -> InvoiceField:
    return InvoiceField(
        value=value,
        status=FieldStatus.EXTRACTED if value is not None else FieldStatus.MISSING,
    )


def prepared_invoice(displayed: dict) -> tuple[InvoiceData, bool | None]:
    """Convert independently annotated displayed values to the runtime invoice shape."""
    source = Invoice.model_validate(displayed)
    fields = {
        "invoice_number": source.metadata.number,
        "invoice_date": source.metadata.invoice_date,
        "due_date": source.metadata.due_date,
        "payment_terms": source.payment.terms if source.payment else None,
        "vendor_name": source.vendor.name if source.vendor else None,
        "vendor_tax_id": source.vendor.tax_id if source.vendor else None,
        "customer_name": source.customer.name if source.customer else None,
        "currency": source.currency.code if source.currency else None,
        "subtotal": source.subtotal,
        "grand_total": source.grand_total,
        "total_tax": source.total_tax,
        "shipping": source.shipping,
        "discount": source.discount.amount if source.discount else None,
    }
    for tax in source.taxes or []:
        if tax.name:
            fields[tax.name.casefold()] = tax.amount
    items = [
        InvoiceItem(
            page=1,
            fields={
                key: _field(value)
                for key, value in {
                    "description": item.description,
                    "sku": item.sku,
                    "quantity": item.quantity,
                    "unit_price": item.unit_price,
                    "discount": item.discount.amount if item.discount else None,
                    "tax_amount": item.tax_amount,
                    "tax_rate": item.tax_rate,
                    "total": item.total,
                }.items()
            },
        )
        for item in source.line_items
    ]
    return InvoiceData(
        fields={key: _field(value) for key, value in fields.items()}, items=items
    ), source.tax_inclusive


def _select(
    entries: list[tuple[dict, dict]], limit: int | None
) -> list[tuple[dict, dict]]:
    if limit is None:
        return entries
    chosen = {}
    by_id = {row["document_id"]: (row, label) for row, label in entries}
    for kind in ("exact", "near"):
        match = next(
            (
                (row, label)
                for row, label in entries
                if row["duplicate"]["relationship"] == kind
                and row["format"] == "digital_pdf"
                and row["duplicate"]["source_id"] in by_id
            ),
            None,
        )
        if match and len(chosen) + 2 <= limit:
            source = match[0]["duplicate"]["source_id"]
            chosen[source] = by_id[source]
            chosen[match[0]["document_id"]] = match
    tests = (
        lambda row, label: (
            row["format"] == "digital_pdf"
            and any(x["field"] == "subtotal" for x in label["corruptions"])
        ),
        lambda row, label: (
            row["format"] == "digital_pdf" and bool(label["missing_fields"])
        ),
        lambda row, label: (
            row["format"] == "digital_pdf"
            and "metadata.number" in label["missing_fields"]
        ),
        lambda row, label: row["format"] == "scanned_pdf" and not row["challenging"],
        lambda row, label: (
            row["format"] in {"jpeg", "png"} and bool(label["corruptions"])
        ),
        lambda row, label: (
            row["format"] == "digital_pdf"
            and not row["challenging"]
            and not row["duplicate"]["relationship"]
        ),
    )
    for predicate in tests:
        if len(chosen) >= limit:
            break
        match = next(
            (
                (row, label)
                for row, label in entries
                if row["document_id"] not in chosen and predicate(row, label)
            ),
            None,
        )
        if match:
            chosen[match[0]["document_id"]] = match
    for row, label in entries:
        if len(chosen) >= limit:
            break
        chosen.setdefault(row["document_id"], (row, label))
    return list(chosen.values())


def _ratio(a: int, b: int) -> float | None:
    return a / b if b else None


def metrics(expected: set, actual: set, universe: set) -> dict:
    """Return counts and rates with unobserved denominators left null."""
    tp, fp, fn = len(expected & actual), len(actual - expected), len(expected - actual)
    tn = len(universe - (expected | actual))
    return {
        "true_positive": tp,
        "false_positive": fp,
        "false_negative": fn,
        "true_negative": tn,
        "precision": _ratio(tp, tp + fp),
        "recall": _ratio(tp, tp + fn),
        "false_positive_rate": _ratio(fp, fp + tn),
    }


def evaluate(
    root: Path, output: Path, *, split: str, mode: str, limit: int | None
) -> dict:
    """Measure one split and one mode with duplicate families grouped."""
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    entries = []
    for row in manifest["documents"]:
        if row["split"] != split:
            continue
        annotation = (root / row["annotation_path"]).resolve()
        if annotation.parent != (root / "annotations").resolve():
            raise ValueError("Invalid annotation path.")
        entries.append((row, json.loads(annotation.read_text(encoding="utf-8"))))
    selected = _select(entries, limit)
    if not selected:
        raise ValueError("The selected benchmark split is empty.")
    inputs, details, records = {}, {}, {}
    for row, label in selected:
        path = (root / row["document_path"]).resolve()
        if path.parent != (root / "documents").resolve():
            raise ValueError("Invalid document path.")
        key = row["document_id"]
        data = path.read_bytes()
        started = perf_counter()
        if mode == "validation":
            invoice, pricing = prepared_invoice(label["displayed"])
            report = validate(
                CheckContext(
                    invoice=invoice,
                    policy=_POLICY.model_copy(update={"pricing": pricing}),
                )
            )
            source_text = "\n".join(label["reference_text"]["pages"])
        else:
            result = process_invoice(path.name, data, Settings(deskew=True))
            review = create_record(key, result, _POLICY)
            records[key] = review
            invoice, report, source_text = (
                review.current,
                review.report,
                review.raw_text,
            )
        inputs[key] = DuplicateInput(
            key, sha256(data).hexdigest(), invoice, source_text
        )
        missing = {
            _MISSING[field] for field in label["missing_fields"] if field in _MISSING
        }
        financial = [
            issue.rule_id
            for issue in report.findings
            if issue.status == Outcome.FAILED
            and issue.category in {"financial", "tax", "item"}
        ]
        clean_pass = (
            not report.blocking
            and not financial
            and any(
                issue.rule_id == "grand_total" and issue.status == Outcome.PASSED
                for issue in report.findings
            )
        )
        details[key] = {
            "format": row["format"],
            "expected_financial": bool(label["corruptions"]),
            "financial_findings": financial,
            "expected_missing": sorted(missing),
            "predicted_missing": sorted(
                {
                    issue.field
                    for issue in report.findings
                    if issue.category == "required"
                    and issue.status == Outcome.FAILED
                    and issue.field
                }
            ),
            "clean_pass": clean_pass,
            "seconds": perf_counter() - started,
            "family": row["duplicate"]["family_id"],
            "duplicate_type": row["duplicate"]["relationship"],
            "expected_review": any(
                issue["outcome"] in {"error", "warning"}
                for issue in label["expected_validation"]
            ),
            "routed_review": any(
                issue.unresolved and issue.severity != Severity.INFORMATION
                for issue in report.findings
            ),
        }
        if mode == "end-to-end":
            print(key, row["format"], f"{details[key]['seconds']:.2f}s", flush=True)
    if records:
        refresh_duplicates(records)
    universe = set(combinations(details, 2))
    (
        expected,
        predicted,
        exact_expected,
        exact_predicted,
        near_expected,
        near_predicted,
    ) = set(), set(), set(), set(), set(), set()
    for pair in universe:
        a, b = pair
        left, right = details[a], details[b]
        if left["family"] == right["family"]:
            expected.add(pair)
            left["expected_review"] = right["expected_review"] = True
            if "exact" in {left["duplicate_type"], right["duplicate_type"]}:
                exact_expected.add(pair)
            if "near" in {left["duplicate_type"], right["duplicate_type"]}:
                near_expected.add(pair)
        candidate = compare_pair(inputs[a], inputs[b])
        if candidate:
            predicted.add(pair)
            left["routed_review"] = right["routed_review"] = True
            if candidate.classification == DuplicateClass.EXACT:
                exact_predicted.add(pair)
            else:
                near_predicted.add(pair)
    if records:
        for key, record in records.items():
            details[key]["routed_review"] = record.state in {
                ReviewState.NEEDS,
                ReviewState.FAILED,
            }
    expected_missing = {
        (key, field)
        for key, row in details.items()
        for field in row["expected_missing"]
    }
    predicted_missing = {
        (key, field)
        for key, row in details.items()
        for field in row["predicted_missing"]
    }
    required = (
        set(_MISSING.values())
        | set(_POLICY.required)
        | {"customer_name", "subtotal", "items"}
    )
    clean = [row for row in details.values() if not row["expected_review"]]
    summaries = {
        "financial": metrics(
            {key for key, row in details.items() if row["expected_financial"]},
            {key for key, row in details.items() if row["financial_findings"]},
            set(details),
        ),
        "missing_fields": metrics(
            expected_missing,
            predicted_missing,
            {(key, field) for key in details for field in required},
        ),
        "duplicate_pairs": metrics(expected, predicted, universe),
        "exact_pairs": metrics(exact_expected, exact_predicted, universe),
        "near_pairs": metrics(near_expected, near_predicted, universe - exact_expected),
        "review_routing": metrics(
            {key for key, row in details.items() if row["expected_review"]},
            {key for key, row in details.items() if row["routed_review"]},
            set(details),
        ),
        "clean_pass": {
            "documents": len(clean),
            "passing": sum(row["clean_pass"] for row in clean),
            "rate": _ratio(sum(row["clean_pass"] for row in clean), len(clean)),
        },
    }
    report = {
        "mode": mode,
        "split": split,
        "documents": len(details),
        "formats": dict(Counter(row["format"] for row in details.values())),
        "metrics": summaries,
        "records": details,
    }
    output.mkdir(parents=True, exist_ok=True)
    (output / "validation.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    with (output / "metrics.csv").open("w", encoding="utf-8", newline="") as file:
        columns = list(
            dict.fromkeys(key for value in summaries.values() for key in value)
        )
        writer = csv.DictWriter(file, fieldnames=["metric", *columns])
        writer.writeheader()
        writer.writerows({"metric": key, **value} for key, value in summaries.items())
    return report


def main() -> None:
    """Run an independent validation benchmark or a real extraction benchmark."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=DEMO_DIR)
    parser.add_argument(
        "--mode", choices=["validation", "end-to-end"], default="validation"
    )
    parser.add_argument(
        "--split", choices=["development", "evaluation"], default="development"
    )
    parser.add_argument("--limit", type=int)
    parser.add_argument(
        "--output", type=Path, default=Path("benchmark-output/validation")
    )
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive")
    try:
        result = evaluate(
            args.dataset,
            args.output,
            split=args.split,
            mode=args.mode,
            limit=args.limit,
        )
    except (OSError, ValueError) as exc:
        parser.exit(2, f"Benchmark failed: {exc}\n")
    print(
        json.dumps(
            {key: value for key, value in result.items() if key != "records"}, indent=2
        )
    )
