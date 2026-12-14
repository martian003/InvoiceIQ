"""Measure extraction on independent, renderer-recorded benchmark references."""

import argparse
import csv
import json
from collections import defaultdict, deque
from pathlib import Path
from random import Random
from statistics import mean

from rapidfuzz.distance import Levenshtein

from invoiceiq.core.config import DEMO_DIR
from invoiceiq.extraction.models import (
    DEFAULT_SETTINGS,
    DocumentResult,
    Method,
    Settings,
    Status,
    normalize_text,
)
from invoiceiq.extraction.service import process_document

_FORMATS = ("digital_pdf", "scanned_pdf", "png", "jpeg")


def text_errors(reference: str, hypothesis: str) -> dict:
    """Measure edit counts and reference lengths under a shared whitespace convention."""
    expected = " ".join(normalize_text(reference).split())
    actual = " ".join(normalize_text(hypothesis).split())
    return {
        "char_edits": Levenshtein.distance(expected, actual),
        "reference_chars": len(expected),
        "word_edits": Levenshtein.distance(expected.split(), actual.split()),
        "reference_words": len(expected.split()),
    }


def _ratio(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def _label(root: Path, row: dict) -> dict:
    path = _asset(root, row["annotation_path"], "annotations")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _asset(root: Path, relative: str, folder: str) -> Path:
    candidate = (root / relative).resolve()
    if candidate.parent != (root / folder).resolve():
        raise ValueError(
            "Benchmark manifest contains a path outside its expected directory."
        )
    return candidate


def _sample(
    records: list[tuple[dict, dict]], limit: int | None, seed: int
) -> list[tuple[dict, dict]]:
    if limit is None or limit >= len(records):
        return records
    pool = records.copy()
    Random(seed).shuffle(pool)
    # Cover every available format before filling from different degradation groups.
    formats = {}
    for entry in pool:
        formats.setdefault(entry[0]["format"], entry)
    chosen = list(formats.values())[:limit]
    chosen_ids = {row["document_id"] for row, _ in chosen}
    categories = defaultdict(deque)
    for row, annotation in pool:
        if row["document_id"] not in chosen_ids:
            groups = annotation.get("image_degradations", [])
            group = groups[0]["name"] if groups else "unmodified"
            categories[(group == "unmodified", group, row["format"])].append(
                (row, annotation)
            )
    while len(chosen) < limit:
        for group in sorted(categories):
            if categories[group]:
                chosen.append(categories[group].popleft())
                if len(chosen) == limit:
                    break
    return chosen


def evaluate_result(row: dict, annotation: dict, result: DocumentResult) -> dict:
    """Compare one extraction with independently supplied full displayed page texts."""
    recorded = annotation.get("reference_text", {})
    refs = recorded.get("pages")
    expected_pages = row["page_count"]
    has_reference = (
        recorded.get("source") == "renderer_inputs"
        and isinstance(refs, list)
        and len(refs) == expected_pages
        and all(isinstance(ref, str) and ref.strip() for ref in refs)
    )
    per_page = {page.classification.number: page for page in result.pages}
    counts = {
        "char_edits": 0,
        "reference_chars": 0,
        "word_edits": 0,
        "reference_words": 0,
    }
    page_rows = []
    for number in range(1, expected_pages + 1):
        page = per_page.get(number)
        hypothesis = page.raw_text if page else ""
        page_errors = (
            text_errors(refs[number - 1], hypothesis) if has_reference else None
        )
        if page_errors:
            for key, value in page_errors.items():
                counts[key] += value
        expected_method = (
            Method.DIGITAL if row["format"] == "digital_pdf" else Method.OCR
        )
        actual_method = page.classification.strategy if page else None
        methods = (
            {line.method for block in page.blocks for line in block.lines}
            if page
            else set()
        )
        succeeded = expected_method in methods and bool(hypothesis.strip())
        page_rows.append(
            {
                "page": number,
                "expected_method": expected_method,
                "selected_method": actual_method,
                "routed_correctly": actual_method == expected_method,
                "text_success": succeeded,
                "status": page.status if page else Status.FAILED,
                "seconds": page.duration_seconds if page else None,
                "ocr_seconds": page.ocr_seconds if page else None,
                "errors": [issue.code for issue in page.errors]
                if page
                else ["page_unavailable"],
                "cer": _ratio(page_errors["char_edits"], page_errors["reference_chars"])
                if page_errors
                else None,
                "wer": _ratio(page_errors["word_edits"], page_errors["reference_words"])
                if page_errors
                else None,
            }
        )
    return {
        "document_id": row["document_id"],
        "format": row["format"],
        "split": row["split"],
        "predicted_type": result.classification.type,
        "classification_correct": result.classification.type == row["format"],
        "degradations": [
            change["name"] for change in annotation.get("image_degradations", [])
        ],
        "status": result.status,
        "seconds": result.statistics.duration_seconds,
        "has_reference": has_reference,
        "cer": _ratio(counts["char_edits"], counts["reference_chars"]),
        "wer": _ratio(counts["word_edits"], counts["reference_words"]),
        **counts,
        "pages": page_rows,
    }


def aggregate(records: list[dict]) -> dict:
    """Compute micro-averaged errors, measured timings and explicit success denominator counts."""
    pages = [page for row in records for page in row["pages"]]
    digital = [page for page in pages if page["expected_method"] == Method.DIGITAL]
    ocr = [page for page in pages if page["expected_method"] == Method.OCR]
    duration = [page["seconds"] for page in pages if page["seconds"] is not None]
    return {
        "documents": len(records),
        "pages": len(pages),
        "classification_accuracy": _ratio(
            sum(row["classification_correct"] for row in records), len(records)
        ),
        "routing_accuracy": _ratio(
            sum(page["routed_correctly"] for page in pages), len(pages)
        ),
        "digital_pages": len(digital),
        "digital_success_rate": _ratio(
            sum(page["text_success"] for page in digital), len(digital)
        ),
        "ocr_pages": len(ocr),
        "ocr_success_rate": _ratio(sum(page["text_success"] for page in ocr), len(ocr)),
        "document_failure_rate": _ratio(
            sum(row["status"] == Status.FAILED for row in records), len(records)
        ),
        "partial_documents": sum(row["status"] == Status.PARTIAL for row in records),
        "reference_documents": sum(row["has_reference"] for row in records),
        "cer": _ratio(
            sum(row["char_edits"] for row in records),
            sum(row["reference_chars"] for row in records),
        ),
        "wer": _ratio(
            sum(row["word_edits"] for row in records),
            sum(row["reference_words"] for row in records),
        ),
        "mean_page_seconds": mean(duration) if duration else None,
        "mean_document_seconds": mean(row["seconds"] for row in records)
        if records
        else None,
        "total_document_seconds": sum(row["seconds"] for row in records),
    }


def _grouped(records: list[dict], axis: str) -> dict:
    groups = defaultdict(list)
    for record in records:
        labels = (
            (record["degradations"] or ["unmodified"])
            if axis == "degradations"
            else [record[axis]]
        )
        for label in labels:
            groups[label].append(record)
    return {label: aggregate(group) for label, group in sorted(groups.items())}


def _write_csv(path: Path, records: list[dict]) -> None:
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, list(records[0]))
        writer.writeheader()
        writer.writerows(records)


def run_evaluation(
    root: Path,
    output: Path,
    *,
    split: str,
    limit: int | None = None,
    formats: tuple[str, ...] = (),
    seed: int = 42,
    settings: Settings = DEFAULT_SETTINGS,
) -> dict:
    """Run one split only and write JSON plus CSV reports."""
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    eligible = [
        (row, _label(root, row))
        for row in manifest["documents"]
        if row["split"] == split and (not formats or row["format"] in formats)
    ]
    chosen = _sample(eligible, limit, seed)
    if not chosen:
        raise ValueError(
            "No benchmark documents match the requested split and formats."
        )
    records = []
    for row, annotation in chosen:
        path = _asset(root, row["document_path"], "documents")
        result = process_document(path.name, path.read_bytes(), settings)
        record = evaluate_result(row, annotation, result)
        records.append(record)
        print(
            f"{row['document_id']} {row['format']} {result.status.value} {record['seconds']:.2f}s",
            flush=True,
        )
    formats_summary = _grouped(records, "format")
    degradation_summary = _grouped(records, "degradations")
    report = {
        "split": split,
        "selection_seed": seed,
        "manifest_document_count": len(manifest["documents"]),
        "eligible_document_count": len(eligible),
        "settings": settings.model_dump(),
        "overall": aggregate(records),
        "by_format": formats_summary,
        "by_degradation": degradation_summary,
        "documents": records,
    }
    output.mkdir(parents=True, exist_ok=True)
    (output / "extraction.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    _write_csv(
        output / "documents.csv",
        [
            {
                **{
                    key: value
                    for key, value in record.items()
                    if key not in {"pages", "degradations"}
                },
                "degradations": ",".join(record["degradations"]),
            }
            for record in records
        ],
    )
    _write_csv(
        output / "summary.csv",
        [
            {"axis": axis, "group": label, **metrics}
            for axis, groups in (
                ("overall", {"all": report["overall"]}),
                ("format", formats_summary),
                ("degradation", degradation_summary),
            )
            for label, metrics in groups.items()
        ],
    )
    return report


def main() -> None:
    """Run a repeatable extraction evaluation from the command line."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=DEMO_DIR)
    parser.add_argument(
        "--split", choices=["development", "evaluation"], default="development"
    )
    parser.add_argument("--limit", type=int)
    parser.add_argument("--format", action="append", choices=_FORMATS, default=[])
    parser.add_argument(
        "--profile",
        choices=["original", "standard", "low_resolution", "low_contrast", "noisy"],
        default="standard",
    )
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--dpi", type=int, default=220)
    parser.add_argument("--output", type=Path, default=Path("benchmark-output"))
    parser.add_argument("--no-ocr", action="store_true")
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be at least one")
    try:
        report = run_evaluation(
            args.dataset,
            args.output,
            split=args.split,
            limit=args.limit,
            formats=tuple(args.format),
            seed=args.seed,
            settings=Settings(
                profile=args.profile, dpi=args.dpi, ocr_enabled=not args.no_ocr
            ),
        )
    except (OSError, ValueError) as exc:
        parser.exit(2, f"Evaluation failed: {exc}\n")
    print(json.dumps(report["overall"], indent=2))
