# Internal Python API

These interfaces run in-process. InvoiceIQ does not expose REST endpoints.

| Interface | Inputs and return | Failures and usage |
| --- | --- | --- |
| [inspect_document](../invoiceiq/ingestion/documents.py) | Filename and bytes → `DocumentMetadata` | Raises `DocumentError` for invalid content. |
| [render_preview](../invoiceiq/ingestion/documents.py) | Accepted metadata, bytes, page → PNG bytes | Raises `DocumentError` for invalid pages or rendering. |
| [classify_document](../invoiceiq/extraction/classify.py) | Filename and bytes → `Classification` | Invalid classification carries issues. |
| [process_document](../invoiceiq/extraction/service.py) | Filename, bytes, optional `Settings`, backend and progress callback → `DocumentResult` | Inspect document and page statuses for partial/failed processing. |
| [process_invoice / extract_invoice](../invoiceiq/semantic/service.py) | Filename, bytes, settings → `InvoiceResult`; existing `DocumentResult` → `InvoiceData` | Inspect field status and missing values. |
| [validate](../invoiceiq/validation/service.py) | `CheckContext` and optional rule registry → `ValidationReport` | Missing evidence produces findings rather than guessed values. |
| [compare_pair / detect_duplicates](../invoiceiq/validation/duplicates.py) | `DuplicateInput` pair or peers → candidate or `None`, or `DuplicateReport` | Classification is candidate evidence. |
| [create_record / save / revalidate / approve](../invoiceiq/validation/review.py) | Stable ID and `InvoiceResult` → record; later edits or confirmed decisions mutate the working record | Disallowed operations raise `ReviewError`. |
| [Database](../invoiceiq/registry/db.py) | Optional filesystem path; `None` creates in-memory storage | Initialization and SQL errors surface as `RegistryError`; close the database when finished. |
| [Registry](../invoiceiq/registry/repository.py) | `save(record, intake, expected_revision=...)` → revision; `details(id)` → dossier; `entries(Filters(...))` → entries | `RegistryError` includes revision, duplicate and invalid storage errors. |
| [balance / record_payment](../invoiceiq/registry/payments.py) | Invoice, ledger, cutoff → `Balance`; registry, ID, Decimal amount and date → payment ID | Registry errors reject invalid ledger changes. |
| [as_of_entries / totals / aging](../invoiceiq/registry/analytics.py) | Registry entries and cutoff → dated entries; per-currency entries → totals; dated entries and cutoff → buckets | Separate currency before calling `totals`. |
| [ReportConfig / collect](../invoiceiq/reporting/collect.py) | Typed config, optional registry and review mapping → `Scope` | Invalid scope or limits raise `ReportError`. |
| [build_report](../invoiceiq/reporting/tables.py) and [generate](../invoiceiq/reporting/export.py) | Scope → report; report and format choices → `Delivery` | Inspect file bytes, names and chart count. Limits raise `ReportError`. |

```python
from pathlib import Path
from invoiceiq.extraction.models import Settings
from invoiceiq.semantic.service import process_invoice
from invoiceiq.validation.review import create_record

path = Path("data/demo/documents/doc-0142.pdf")
result = process_invoice(path.name, path.read_bytes(), Settings(ocr_enabled=False))
record = create_record("demo-invoice", result)
print(result.document.status, record.state)
```

