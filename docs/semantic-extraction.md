# Phase 3 semantic extraction

## Workspace

InvoiceIQ uses a light operational workspace with a slate canvas, white surfaces, blue primary actions and violet source highlights. The sidebar groups intake and extraction apart from downstream work. Overview focuses on recent intake and processing status. Document Upload pairs a drag-and-drop area with file requirements and a document preview. The Processing Center combines search and status filters with existing OCR settings and batch actions.

1. Upload PDF, PNG, JPG or JPEG files or choose synthetic demos.
2. Open Processing Center. Select files to process, or process all accepted uploads. The existing Phase 2 queue still reports PDF and OCR diagnostics and supports retries.
3. Select a processed document and open **Invoice fields**. Expand the relevant section or choose a line item. **Source and alternatives** shows the raw candidate, source text, matched label, page, OCR score when available and heuristic ranking score.
4. Choose a field in **Highlight a field** to jump to its page and draw its violet source box over the original. The existing blue native text, green OCR and red low-confidence overlays can still be toggled.
5. Download structured invoice JSON, summary CSV or line-item CSV. **Prepare invoice batch exports** provides JSON and ZIP for processed invoices. Raw document extraction downloads are still available.

## Architecture and evidence

`invoiceiq/semantic/service.py` consumes the Phase 2 structured document result. Every single or batch invoice result preserves the underlying document, its processing status, warnings and errors. The UI reuses the existing session document cache and retains semantic results only for the active session. It removes the result when an upload is removed.

The caller can override field aliases by passing `aliases` to `extract_invoice`. Matching favors longer exact aliases and considers conservative fuzzy spelling matches. The engine looks for an inline value, a compatible neighboring fragment or a vertically aligned value. It parses candidate values before ranking them and favors closer, stronger label matches. OCR recognition confidence can lower the ranking score. The score is a 0–100 heuristic. It carries no calibrated probability.

Conflicting values within six ranking points remain ambiguous. Missing and ambiguous values are null. Low-confidence values and tentative OCR repairs retain their evidence for review. Each field can report its source text, raw candidate, normalized value, page, original display bounding box, extraction method, matched label, alternative candidates, warnings and review status. When the extractor can only locate a full line or cell, its source box covers that line or cell. The schema supports derived values. Phase 3 does not compute missing amounts from arithmetic.

Party extraction uses labeled horizontal regions for sellers, buyers and addresses. It keeps address lines together and recognizes contact and tax identifier patterns within their party context. Invoice financial labels distinguish component tax, aggregate tax, billed total, amount paid and balance due.

## Line items and normalization

The engine compares usable Phase 2 table candidates with its own reconstruction from spatially aligned text. It maps column aliases, handles variable column order, keeps unobserved values null and supports repeated headers and continuation pages. Nearby description-only fragments can extend a preceding row. Summary and payment rows end a table. Merged or decorative columns, many missing headers, and OCR split or joined cells can still disrupt alignment.

Monetary values, quantities and percentages use Decimal. Monetary parsing handles currency codes and symbols, parenthesized negatives, Indian and international grouping, and decimal comma and decimal point. Decimal values are emitted as precise JSON strings. Currency can remain unresolved when the only hint is a bare dollar or yen symbol. The normalizer avoids guessing unclear signs, grouping or date order. ISO and named-month dates, unambiguous numeric dates and dates supported by location evidence are accepted. Obvious OCR substitutions in otherwise numeric tokens require review. Identifiers retain case, punctuation and visible spacing boundaries.

CSV downloads escape spreadsheet formula prefixes. Export names are sanitized and batch payloads are bounded. The semantic engine uses no remote LLM or paid API. OCR remains local once official model weights are installed.

## Benchmark methodology

The field evaluator loads Phase 1 annotations offline only after an invoice is processed. It compares against `displayed` values, including intentionally incorrect amounts. Identifier and date comparisons are exact after whitespace cleanup. Names and textual fields compare case-insensitively with normalized whitespace. Monetary fields use an absolute tolerance of 0.01 in the invoice currency. Quantities and percentages match exactly.

Line-item pairs are assigned one-to-one, prioritizing exact SKU, then description similarity at or above 88 out of 100. Quantity or total agreement and document order break ties. Unmatched predictions and references contribute to precision and recall. Line-item field accuracy is calculated only over matched rows, and only for annotated values present in those rows. Dimensions with no reference are unavailable. Missing-field detection uses the number of fields absent in the displayed labels as its denominator. Coverage uses the number of fields present in those labels.

Reports include strata for format, document medium, clean or visually degraded scans, deliberate non-image challenges and known or held-out layouts. Processing duration includes Phase 2 intake and extraction plus semantic processing; semantic duration is reported separately. The development and evaluation runs below are deliberately small. They measure extraction on synthetic invoices and leave validation of real financial correctness to later work.

```powershell
$env:PADDLE_PDX_CACHE_HOME = "$PWD/.ocr-models"
uv run --extra ocr python scripts/evaluate_invoices.py --split development --limit 10 --deskew --output benchmark-output/invoices
uv run python scripts/evaluate_invoices.py --split evaluation --format digital_pdf --limit 8 --no-ocr --output benchmark-output/invoices-evaluation
```



## Measured Phase 3 results

The source corpus contains 200 synthetic documents. The development run sampled four digital PDFs, two scanned PDFs, two PNGs and two JPEGs. Five were clean, four had non-image challenges and one had visual degradation. The separate digital evaluation run sampled eight documents, five from held-out layouts. Evaluation documents were kept out of rule development.

| Run | Invoices | Reference fields selected | Correct present summary fields | Absent fields left empty | Item precision / recall | Matched item field accuracy | Mean total / semantic time |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Mixed development | 10 | 151/151 | 151/151 | 9/9 | 61/61 · 61/61 | 468/488 | 18.32 s · 0.035 s |
| Digital evaluation | 8 | 119/119 | 119/119 | 9/9 | 71/71 · 71/71 | 544/544 | 0.18 s · 0.034 s |

In the development run, invoice number, due date, customer name, currency, subtotal, total tax and grand total matched on all 10 documents. Invoice date and vendor name matched on all nine documents where each was displayed. Matched item field accuracy was 100% on digital PDFs, 84.38% on scanned PDFs, 86.11% on PNGs and 100% on JPEGs. The visually degraded stratum has one document, so its result has limited scope. The five held-out layout documents contain 44 matched rows and 352 correctly extracted matched fields.

The development run used the optional deskew setting. The inspected end-to-end desktop flow used the default digital settings. Native and scanned documents both worked with the real local processing stack. No private or production invoice outcomes were measured.
