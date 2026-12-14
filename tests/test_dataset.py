"""Verify generated files, annotation integrity and benchmark isolation."""

import json
from collections import defaultdict
from decimal import Decimal

import pymupdf
import pytest

from invoiceiq.core.models import Invoice
from invoiceiq.demo.dataset import DatasetConfig, generate_dataset
from invoiceiq.demo.invoices import money
from invoiceiq.demo.layouts import UNSEEN_LAYOUTS
from invoiceiq.ingestion.documents import inspect_document, render_preview


@pytest.fixture(scope="module")
def benchmark(tmp_path_factory):
    out = tmp_path_factory.mktemp("benchmark") / "demo"
    config = DatasetConfig(36, seed=42, challenging=0.75, scanned=0.3, images=0.3)
    return out, config, generate_dataset(out, config)


def test_counts_and_annotations(benchmark):
    root, config, result = benchmark
    records = result["documents"]
    assert len(records) == config.count
    assert len({row["document_id"] for row in records}) == len(records)
    assert len(result["summary"]["templates"]) == 8
    assert len(result["summary"]["currencies"]) == 4
    assert sum(result["summary"]["formats"].values()) == config.count
    for info in records:
        path = root / info["document_path"]
        content = path.read_bytes()
        meta = inspect_document(path.name, content)
        assert (meta.page_count or 1) == info["page_count"]
        assert render_preview(meta, content).startswith(b"\x89PNG")
        if meta.format == "pdf":
            with pymupdf.open(stream=content, filetype="pdf") as pdf:
                for page in pdf:
                    if info["format"] == "scanned_pdf":
                        assert page.get_images()
                        assert not page.get_text().strip()
                    else:
                        assert "Grand total" in page.get_text() or len(pdf) > 1
        label = json.loads((root / info["annotation_path"]).read_text(encoding="utf-8"))
        assert all(label[key] == value for key, value in info.items())
        assert {
            "intended",
            "displayed",
            "missing_fields",
            "corruptions",
            "image_degradations",
            "expected_validation",
        } <= label.keys()


def test_finance_and_corruptions(benchmark):
    root, _, result = benchmark
    found = set()
    for info in result["documents"]:
        label = json.loads((root / info["annotation_path"]).read_text(encoding="utf-8"))
        intended = Invoice.model_validate(label["intended"])
        displayed = Invoice.model_validate(label["displayed"])
        assert intended.subtotal == sum(
            line.total - line.tax_amount for line in intended.line_items
        )
        assert intended.total_tax == sum(
            line.tax_amount for line in intended.line_items
        )
        assert intended.total_tax == sum(tax.amount for tax in intended.taxes)
        assert (
            intended.grand_total
            == intended.subtotal
            - intended.discount.amount
            + intended.shipping
            + intended.total_tax
        )
        for line in intended.line_items:
            priced = money(line.unit_price * line.quantity - line.discount.amount)
            assert line.total == (
                priced if intended.tax_inclusive else priced + line.tax_amount
            )
        for record in label["corruptions"]:
            field = record["field"]
            found.add(field)
            assert getattr(intended, field) == Decimal(record["intended"])
            assert getattr(displayed, field) == Decimal(record["displayed"])
        for field in label["missing_fields"]:
            current = label["displayed"]
            for part in field.split("."):
                current = (
                    current[int(part)] if isinstance(current, list) else current[part]
                )
            assert current is None
            found.add(field)
    assert {
        "metadata.number",
        "metadata.invoice_date",
        "vendor",
        "taxes",
        "subtotal",
        "grand_total",
    } <= found


def test_split_and_duplicates(benchmark):
    root, _, result = benchmark
    splits = defaultdict(set)
    rows = {row["document_id"]: row for row in result["documents"]}
    relationships = set()
    for row in rows.values():
        relation = row["duplicate"]
        splits[relation["family_id"]].add(row["split"])
        if row["template_id"] in UNSEEN_LAYOUTS:
            assert row["split"] == "evaluation"
        if relation["source_id"]:
            source = rows[relation["source_id"]]
            identical = (root / source["document_path"]).read_bytes() == (
                root / row["document_path"]
            ).read_bytes()
            assert identical == (relation["relationship"] == "exact")
            relationships.add(relation["relationship"])
    assert relationships == {"exact", "near"}
    assert all(len(split) == 1 for split in splits.values())


def test_byte_reproducibility_and_safe_overwrite(benchmark, tmp_path):
    root, config, _ = benchmark
    second = tmp_path / "second"
    generate_dataset(second, config)
    assert all(
        path.read_bytes() == (second / path.relative_to(root)).read_bytes()
        for path in root.rglob("*")
        if path.is_file()
    )
    with pytest.raises(ValueError, match="overwrite"):
        generate_dataset(second, config)
    (second / "keep.txt").write_text("keep", encoding="utf-8")
    with pytest.raises(ValueError, match="unmanaged"):
        generate_dataset(second, config, overwrite=True)
    assert (second / "keep.txt").is_file()


@pytest.mark.parametrize(
    "kwargs", [{"count": 0}, {"images": 1.1}, {"images": 0.8, "scanned": 0.4}]
)
def test_config_validation(kwargs):
    with pytest.raises(ValueError):
        DatasetConfig(**kwargs)
