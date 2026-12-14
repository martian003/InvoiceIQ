"""Score structured extraction against the displayed synthetic invoice values."""

import argparse
import csv
import json
from collections import Counter, defaultdict, deque
from decimal import Decimal, InvalidOperation
from pathlib import Path
from random import Random

from rapidfuzz.fuzz import ratio

from invoiceiq.core.config import DEMO_DIR
from invoiceiq.extraction.models import Settings
from invoiceiq.semantic.models import InvoiceData
from invoiceiq.semantic.normalize import clean
from invoiceiq.semantic.service import process_invoice

_KEYS = {
    "invoice_number": ("metadata", "number"),
    "invoice_date": ("metadata", "invoice_date"),
    "due_date": ("metadata", "due_date"),
    "purchase_order": ("metadata", "purchase_order"),
    "vendor_name": ("vendor", "name"),
    "customer_name": ("customer", "name"),
    "vendor_tax_id": ("vendor", "tax_id"),
    "customer_tax_id": ("customer", "tax_id"),
    "currency": ("currency", "code"),
    "subtotal": ("subtotal",),
    "total_tax": ("total_tax",),
    "grand_total": ("grand_total",),
    "discount": ("discount", "amount"),
    "shipping": ("shipping",),
    "payment_terms": ("payment", "terms"),
    "payment_method": ("payment", "method"),
}
_NUMERIC = {
    "subtotal",
    "total_tax",
    "grand_total",
    "discount",
    "shipping",
    "quantity",
    "unit_price",
    "tax_rate",
    "tax_amount",
    "total",
}
_ITEM_KEYS = (
    "description",
    "sku",
    "quantity",
    "unit_price",
    "discount",
    "tax_rate",
    "tax_amount",
    "total",
)


def _get(record: dict, path: tuple[str, ...]):
    value = record
    for key in path:
        if not isinstance(value, dict):
            return None
        value = value.get(key)
    return value


def _equal(key: str, expected, actual) -> bool:
    if expected is None or actual is None:
        return expected is None and actual is None
    if key in _NUMERIC:
        try:
            tolerance = (
                Decimal(0) if key in {"quantity", "tax_rate"} else Decimal("0.01")
            )
            return abs(Decimal(str(expected)) - Decimal(str(actual))) <= tolerance
        except InvalidOperation:
            return False
    if key in {"invoice_number", "purchase_order", "sku", "invoice_date", "due_date"}:
        return clean(str(expected)) == clean(str(actual))
    return clean(str(expected)).casefold() == clean(str(actual)).casefold()


def _row_pairs(reference: list[dict], actual: list[dict]) -> list[tuple[int, int]]:
    edges = []
    for i, wanted in enumerate(reference):
        for j, found in enumerate(actual):
            sku = _equal("sku", wanted.get("sku"), found.get("sku")) and bool(
                wanted.get("sku")
            )
            left = clean(wanted.get("description") or "").casefold()
            right = clean(found.get("description") or "").casefold()
            score = ratio(left, right) if left and right else 0
            quantity_match = _equal(
                "quantity", wanted.get("quantity"), found.get("quantity")
            )
            total_match = _equal("total", wanted.get("total"), found.get("total"))
            if sku or score >= 88:
                edges.append(
                    (
                        int(sku),
                        score,
                        int(quantity_match) + int(total_match),
                        -abs(i - j),
                        i,
                        j,
                    )
                )
    used_reference, used_actual, pairs = set(), set(), []
    for _, _, _, _, i, j in sorted(edges, reverse=True):
        if i not in used_reference and j not in used_actual:
            used_reference.add(i)
            used_actual.add(j)
            pairs.append((i, j))
    return pairs


def score_invoice(expected: dict, actual: InvoiceData) -> dict:
    """Score present and absent header fields and one-to-one aligned line items."""
    fields = {}
    for key, path in _KEYS.items():
        reference = _get(expected, path)
        observed = actual.fields[key].value
        fields[key] = {
            "present": reference is not None,
            "selected": observed is not None,
            "correct": _equal(key, reference, observed),
        }
    reference_items = expected.get("line_items") or []
    actual_items = [
        {key: field.value for key, field in item.fields.items()}
        for item in actual.items
    ]
    pairs = _row_pairs(reference_items, actual_items)
    item_fields = Counter()
    for i, j in pairs:
        for key in _ITEM_KEYS:
            value = (
                _get(reference_items[i], ("discount", "amount"))
                if key == "discount"
                else reference_items[i].get(key)
            )
            if value is not None:
                item_fields["present"] += 1
                item_fields["correct"] += _equal(key, value, actual_items[j].get(key))
    return {
        "fields": fields,
        "item_fields": dict(item_fields),
        "matched_items": len(pairs),
        "reference_items": len(reference_items),
        "predicted_items": len(actual_items),
    }


def _fraction(correct: int, total: int) -> float | None:
    return correct / total if total else None


def summarize(rows: list[dict]) -> dict:
    """Aggregate with explicit denominator counts and no metrics for empty strata."""
    per_field = {}
    for key in _KEYS:
        values = [row["fields"][key] for row in rows]
        reference_present = sum(value["present"] for value in values)
        per_field[key] = {
            "present": reference_present,
            "correct": sum(value["correct"] and value["present"] for value in values),
            "selected_on_present": sum(
                value["selected"] and value["present"] for value in values
            ),
            "missing_reference": len(values) - reference_present,
            "missing_detected": sum(
                not value["selected"] and not value["present"] for value in values
            ),
        }
        per_field[key]["accuracy"] = _fraction(
            per_field[key]["correct"], reference_present
        )
    matched = sum(row["matched_items"] for row in rows)
    predicted = sum(row["predicted_items"] for row in rows)
    expected = sum(row["reference_items"] for row in rows)
    item_fields = sum(row["item_fields"].get("present", 0) for row in rows)
    item_correct = sum(row["item_fields"].get("correct", 0) for row in rows)
    total = lambda key: sum(value[key] for value in per_field.values())
    return {
        "documents": len(rows),
        "fields": per_field,
        "coverage": _fraction(total("selected_on_present"), total("present")),
        "missing_field_detection": _fraction(
            total("missing_detected"), total("missing_reference")
        ),
        "line_precision": _fraction(matched, predicted),
        "line_recall": _fraction(matched, expected),
        "line_field_accuracy": _fraction(item_correct, item_fields),
        "matched_items": matched,
        "predicted_items": predicted,
        "reference_items": expected,
        "matched_field_count": item_fields,
        "mean_processing_seconds": _fraction(
            sum(row["processing_seconds"] for row in rows), len(rows)
        ),
        "mean_semantic_seconds": _fraction(
            sum(row["semantic_seconds"] for row in rows), len(rows)
        ),
    }


def _sample(rows: list[dict], *, seed: int, limit: int | None) -> list[dict]:
    if limit is None or len(rows) <= limit:
        return rows
    rng = Random(seed)
    pool = rows.copy()
    rng.shuffle(pool)
    by_format = defaultdict(deque)
    for row in pool:
        by_format[row["format"]].append(row)
    chosen = []
    order = ("digital_pdf", "scanned_pdf", "png", "jpeg", "digital_pdf")
    while len(chosen) < limit:
        for label in order:
            if by_format[label]:
                chosen.append(by_format[label].popleft())
                if len(chosen) == limit:
                    break
    return chosen


def evaluate(
    dataset: Path,
    output: Path,
    *,
    split: str,
    limit: int | None,
    seed: int,
    formats: list[str],
    settings: Settings,
) -> dict:
    """Run one split and write measured JSON and aggregate CSV reports."""
    manifest = json.loads((dataset / "manifest.json").read_text(encoding="utf-8"))
    pool = [
        row
        for row in manifest["documents"]
        if row["split"] == split and (not formats or row["format"] in formats)
    ]
    records = []
    cache = {}
    for row in _sample(pool, seed=seed, limit=limit):
        document = (dataset / row["document_path"]).resolve()
        annotation = (dataset / row["annotation_path"]).resolve()
        if (
            document.parent != (dataset / "documents").resolve()
            or annotation.parent != (dataset / "annotations").resolve()
        ):
            raise ValueError("Unexpected path in benchmark index.")
        label = json.loads(annotation.read_text(encoding="utf-8"))
        result = process_invoice(document.name, document.read_bytes(), settings)
        groups = {
            "format": row["format"],
            "medium": "image_invoice"
            if row["format"] in {"png", "jpeg"}
            else row["format"],
            "quality": "degraded"
            if label["image_degradations"]
            else "clean"
            if not row["challenging"]
            else "other_challenge",
            "layout": "held_out" if row["unseen_template"] else "known",
        }
        record = {
            "id": row["document_id"],
            "groups": groups,
            "status": result.document.status,
            "processing_seconds": result.document.statistics.duration_seconds
            + result.invoice.seconds,
            "semantic_seconds": result.invoice.seconds,
            **score_invoice(label["displayed"], result.invoice),
        }
        records.append(record)
        for axis, group in groups.items():
            cache.setdefault(axis, {}).setdefault(group, []).append(record)
        print(
            f"{record['id']} {row['format']} {record['status']} {record['processing_seconds']:.2f}s",
            flush=True,
        )
    if not records:
        raise ValueError("No documents matched the requested split and formats.")
    grouped = {
        axis: {group: summarize(rows) for group, rows in values.items()}
        for axis, values in cache.items()
    }
    report = {
        "split": split,
        "seed": seed,
        "settings": settings.model_dump(),
        "dataset_size": len(manifest["documents"]),
        "overall": summarize(records),
        "groups": grouped,
        "documents": records,
    }
    output.mkdir(parents=True, exist_ok=True)
    (output / "invoice-benchmark.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    with (output / "invoice-benchmark.csv").open(
        "w", newline="", encoding="utf-8"
    ) as file:
        columns = [
            "axis",
            "group",
            *(key for key in report["overall"] if key != "fields"),
        ]
        writer = csv.DictWriter(file, fieldnames=columns)
        writer.writeheader()
        for axis, values in {"overall": {"all": report["overall"]}, **grouped}.items():
            for group, metrics in values.items():
                writer.writerow(
                    {
                        "axis": axis,
                        "group": group,
                        **{
                            key: value
                            for key, value in metrics.items()
                            if key != "fields"
                        },
                    }
                )
    return report


def main() -> None:
    """Evaluate a deterministic subset from a single benchmark split."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=DEMO_DIR)
    parser.add_argument(
        "--output", type=Path, default=Path("benchmark-output/invoices")
    )
    parser.add_argument(
        "--split", choices=["development", "evaluation"], default="development"
    )
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument(
        "--format",
        action="append",
        choices=["digital_pdf", "scanned_pdf", "png", "jpeg"],
        default=[],
    )
    parser.add_argument("--no-ocr", action="store_true")
    parser.add_argument("--deskew", action="store_true")
    args = parser.parse_args()
    if args.limit < 1:
        parser.error("--limit must be positive")
    report = evaluate(
        args.dataset,
        args.output,
        split=args.split,
        limit=args.limit,
        seed=args.seed,
        formats=args.format,
        settings=Settings(ocr_enabled=not args.no_ocr, deskew=args.deskew),
    )
    print(json.dumps(report["overall"], indent=2))
