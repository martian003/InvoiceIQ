"""Plan and publish a seeded invoice benchmark with per-document labels."""

import argparse
import json
from collections import Counter
from dataclasses import asdict, dataclass
from itertools import cycle
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory

from faker import Faker

from invoiceiq.core.config import DEMO_DIR
from invoiceiq.core.models import Invoice, ValidationResult
from invoiceiq.demo.invoices import CATEGORIES, invoice_currency, make_invoice
from invoiceiq.demo.layouts import LAYOUTS, UNSEEN_LAYOUTS, render_pdf
from invoiceiq.demo.raster import DEGRADATIONS, encode_document

SCHEMA_VERSION = 2
GENERATOR = "invoiceiq-demo"
EXTENSIONS = {"digital_pdf": "pdf", "scanned_pdf": "pdf", "png": "png", "jpeg": "jpg"}
MISSING = ("metadata.number", "metadata.invoice_date", "vendor", "taxes")
ERRORS = ("subtotal", "grand_total")


@dataclass(frozen=True)
class DatasetConfig:
    """Generation proportions apply to documents in the published manifest."""

    count: int = 200
    seed: int = 42
    scanned: float = 0.25
    images: float = 0.20
    challenging: float = 0.35

    def __post_init__(self) -> None:
        """Reject invalid sizes and proportions before starting generation."""
        if self.count < 1:
            raise ValueError("Document count must be at least one.")
        if not all(
            0 <= value <= 1 for value in (self.scanned, self.images, self.challenging)
        ):
            raise ValueError("Proportions must be between zero and one.")
        if self.scanned + self.images > 1:
            raise ValueError("Scanned and image proportions must sum to at most one.")


def _write_json(path: Path, value: dict) -> None:
    path.write_text(
        json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


def _format_plan(
    config: DatasetConfig, rng: Random, categories: list[str]
) -> list[str]:
    formats = ["digital_pdf"] * config.count
    single_pages = [
        index for index, category in enumerate(categories) if category != "multi_page"
    ]
    rng.shuffle(single_pages)
    images = min(len(single_pages), round(config.count * config.images))
    for cursor, index in enumerate(single_pages[:images]):
        formats[index] = "png" if cursor % 2 == 0 else "jpeg"
    pdfs = [index for index, kind in enumerate(formats) if kind == "digital_pdf"]
    rng.shuffle(pdfs)
    for index in pdfs[: round(config.count * config.scanned)]:
        formats[index] = "scanned_pdf"
    return formats


def _alter(
    invoice: Invoice, field: str | None
) -> tuple[Invoice, list[str], list[dict], list[ValidationResult]]:
    displayed = invoice.model_copy(deep=True)
    if field is None:
        return displayed, [], [], []
    if field in MISSING:
        parent = displayed.metadata if field.startswith("metadata.") else displayed
        setattr(parent, field.split(".")[-1], None)
        missing = [field]
        if field == "taxes":
            displayed.total_tax = None
            missing.append("total_tax")
            for index, line in enumerate(displayed.line_items):
                line.tax_amount = line.tax_rate = None
                missing.extend(
                    [f"line_items.{index}.tax_amount", f"line_items.{index}.tax_rate"]
                )
        issues = [
            ValidationResult(code="missing_field", outcome="error", field=name)
            for name in missing
        ]
        return displayed, missing, [], issues
    original = getattr(displayed, field)
    changed = original + 7
    setattr(displayed, field, changed)
    record = {"field": field, "intended": str(original), "displayed": str(changed)}
    return (
        displayed,
        [],
        [record],
        [ValidationResult(code="total_mismatch", outcome="error", field=field)],
    )


def _populate(root: Path, config: DatasetConfig) -> dict:
    rng = Random(config.seed)
    scan_rng = Random(config.seed + 1)
    fake = Faker("en_US")
    fake.seed_instance(config.seed)
    (root / "documents").mkdir()
    (root / "annotations").mkdir()
    categories = [CATEGORIES[index % len(CATEGORIES)] for index in range(config.count)]
    formats = _format_plan(config, rng, categories)
    challenge_count = round(config.count * config.challenging)
    family_count = min(
        challenge_count // 3, config.count // 4, max(1, config.count // 50)
    )
    family_formats = Counter(formats)
    # Reserve copies with format-compatible, single-page sources.
    candidates = [
        i
        for i in reversed(range(config.count))
        if categories[i] != "multi_page" and family_formats[formats[i]] > 1
    ]
    copies = {}
    used = set()
    for index in candidates:
        if len(copies) == family_count * 2:
            break
        source = next(
            (
                i
                for i in range(index)
                if i not in used
                and formats[i] == formats[index]
                and categories[i] != "multi_page"
            ),
            None,
        )
        if source is not None and index not in used:
            copies[index] = (source, "exact" if len(copies) % 2 == 0 else "near")
            used.update((index, source))
    sources = {source for source, _ in copies.values()}
    primary_pool = [
        i
        for i in range(config.count)
        if i not in used
        and categories[i] != "tax_exempt"
        and invoice_currency(i, categories[i]) != "USD"
    ]
    rng.shuffle(primary_pool)
    challenge_order = primary_pool + [
        i for i in range(config.count) if i not in used and i not in primary_pool
    ]
    active = challenge_order[: max(0, challenge_count - len(copies))]
    errors = dict(zip(active, cycle(MISSING + ERRORS)))
    raster_order = [i for i in active if formats[i] != "digital_pdf"]
    degradation = {
        index: [{"name": name, "value": value}]
        for position, index in enumerate(raster_order)
        for name, value in [DEGRADATIONS[position % len(DEGRADATIONS)]]
    }

    records = []
    invoices = {}
    for index, kind in enumerate(formats):
        doc_id = f"doc-{index + 1:04d}"
        source, relationship = copies.get(index, (index, None))
        category = categories[source]
        layout = LAYOUTS[source % len(LAYOUTS)]
        unseen = layout.id in UNSEEN_LAYOUTS
        split = "evaluation" if unseen or source % 5 == 0 else "development"
        reference = records[source] if relationship else None
        invoice = (
            invoices[source] if reference else make_invoice(index, rng, fake, category)
        )
        if index in sources:
            invoices[index] = invoice
        error = "grand_total" if relationship == "near" else errors.get(index)
        displayed, missing, corruptions, issues = _alter(invoice, error)
        if relationship:
            issues.append(
                ValidationResult(code=f"{relationship}_duplicate", outcome="warning")
            )
        changes = degradation.get(index, [])
        path = f"documents/{doc_id}.{EXTENSIONS[kind]}"
        reference_text: list[str] = []
        if relationship == "exact":
            payload = (root / reference["document_path"]).read_bytes()
            page_count = reference["page_count"]
            source_annotation = json.loads(
                (root / reference["annotation_path"]).read_text(encoding="utf-8")
            )
            reference_text = source_annotation["reference_text"]["pages"]
        else:
            payload, page_count = encode_document(
                render_pdf(displayed, layout, category, reference=reference_text),
                kind,
                changes,
                scan_rng,
            )
        (root / path).write_bytes(payload)
        entry = {
            "document_id": doc_id,
            "document_path": path,
            "annotation_path": f"annotations/{doc_id}.json",
            "format": kind,
            "category": category,
            "template_id": layout.id,
            "page_count": page_count,
            "currency": invoice.currency.code,
            "split": split,
            "unseen_template": unseen,
            "challenging": bool(error or changes or relationship),
            "duplicate": {
                "family_id": f"doc-{source + 1:04d}",
                "source_id": reference["document_id"] if reference else None,
                "relationship": relationship
                or ("source" if index in sources else None),
            },
            "size_bytes": len(payload),
        }
        annotation = {
            **entry,
            "schema_version": SCHEMA_VERSION,
            "reference_text": {
                "source": "renderer_inputs",
                "reading_order": "top_to_bottom_left_to_right",
                "pages": reference_text,
            },
            "intended": invoice.model_dump(mode="json"),
            "displayed": displayed.model_dump(mode="json"),
            "missing_fields": missing,
            "corruptions": corruptions,
            "image_degradations": changes,
            "expected_validation": [issue.model_dump(mode="json") for issue in issues]
            or [
                ValidationResult(code="invoice_checks", outcome="pass").model_dump(
                    mode="json"
                )
            ],
        }
        _write_json(root / entry["annotation_path"], annotation)
        records.append(entry)
    manifest = {
        "generator": GENERATOR,
        "schema_version": SCHEMA_VERSION,
        "config": asdict(config),
        "unseen_templates": sorted(UNSEEN_LAYOUTS),
        "documents": records,
        "summary": {
            "total_documents": len(records),
            "formats": dict(Counter(row["format"] for row in records)),
            "templates": dict(Counter(row["template_id"] for row in records)),
            "currencies": dict(Counter(row["currency"] for row in records)),
            "splits": dict(Counter(row["split"] for row in records)),
            "unseen_template_documents": sum(row["unseen_template"] for row in records),
            "clean_documents": sum(not row["challenging"] for row in records),
            "challenging_documents": sum(row["challenging"] for row in records),
            "duplicate_documents": len(copies),
            "document_bytes": sum(row["size_bytes"] for row in records),
        },
    }
    _write_json(root / "manifest.json", manifest)
    return manifest


def generate_dataset(
    output: Path, config: DatasetConfig, *, overwrite: bool = False
) -> dict:
    """Stage a complete dataset before publishing it. Replace only managed output."""
    output = output.resolve()
    manifest_path = output / "manifest.json"
    occupied = output.exists() and (not output.is_dir() or any(output.iterdir()))
    if occupied:
        if not overwrite or not manifest_path.is_file():
            raise ValueError(
                "Use an empty output directory or overwrite an existing InvoiceIQ dataset."
            )
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest.get("generator") != GENERATOR or {
            p.name for p in output.iterdir()
        } != {
            "documents",
            "annotations",
            "manifest.json",
        }:
            raise ValueError("The output directory contains unmanaged files.")
        for key, folder in (
            ("document_path", "documents"),
            ("annotation_path", "annotations"),
        ):
            directory = output / folder
            expected = {Path(row[key]).name for row in manifest["documents"]}
            if (
                directory.is_symlink()
                or {p.name for p in directory.iterdir()} != expected
            ):
                raise ValueError(f"The {folder} directory contains unmanaged files.")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".invoiceiq-", dir=output.parent) as workspace:
        staging = Path(workspace) / "new"
        staging.mkdir()
        manifest = _populate(staging, config)
        backup = Path(workspace) / "previous"
        if output.exists():
            output.rename(backup)
        try:
            staging.rename(output)
        except OSError:
            if backup.exists():
                backup.rename(output)
            raise
    size = sum(path.stat().st_size for path in output.rglob("*") if path.is_file())
    return {**manifest, "dataset_size_bytes": size}


def main() -> None:
    """Generate a benchmark from the command line and print measured results."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=200)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--output", type=Path, default=DEMO_DIR)
    parser.add_argument("--scanned-proportion", type=float, default=0.25)
    parser.add_argument("--image-proportion", type=float, default=0.20)
    parser.add_argument("--challenging-proportion", type=float, default=0.35)
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args()
    try:
        result = generate_dataset(
            args.output,
            DatasetConfig(
                args.count,
                args.seed,
                args.scanned_proportion,
                args.image_proportion,
                args.challenging_proportion,
            ),
            overwrite=args.overwrite,
        )
    except (OSError, ValueError) as exc:
        parser.exit(2, f"Generation failed: {exc}\n")
    print(
        json.dumps(
            {**result["summary"], "dataset_size_bytes": result["dataset_size_bytes"]},
            indent=2,
        )
    )
