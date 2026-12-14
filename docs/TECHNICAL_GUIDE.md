# Technical guide

## Intake and page processing

[`ingestion/documents.py`](../invoiceiq/ingestion/documents.py) accepts a filename and bytes in `inspect_document`. It checks the supported extension, size, format signature or decoded image type, encryption/repair status, dimensions and page count. `sanitize_filename` strips directories and reserved names. Accepted documents get distinct IDs and a SHA-256 content digest. `render_preview` uses bounded PDF rasterization or EXIF-aware image resizing.

[`extraction/classify.py`](../invoiceiq/extraction/classify.py) uses page-level meaningful-character and word counts, corruption ratios, block/text coverage and raster coverage. In particular, usable text requires at least 24 meaningful characters, four words, and either two blocks or 1.5% text coverage. Raster evidence can lead to OCR or hybrid work; a PDF can contain pages using different methods. [`classify.py`](../invoiceiq/extraction/classify.py) describes the decision branches and flags.

[`digital.py`](../invoiceiq/extraction/digital.py) wraps PyMuPDF spans, words, lines and geometry and pdfplumber table strategies. [`layout.py`](../invoiceiq/extraction/layout.py) reconstructs reading frames, groups geometric rows/blocks, and looks for OCR table candidates from positioned text. [`service.py`](../invoiceiq/extraction/service.py) assembles page results, handles hybrid evidence, records issues and returns completed, partial or failed status. The per-session `ExtractionCache` keys successful results by content hash and settings and supports retries.

[`preprocess.py`](../invoiceiq/extraction/preprocess.py) prepares a bounded raster with an affine transform. Profiles can apply grayscale, contrast, sharpening, thresholding and filtering. Deskew estimates line angles with OpenCV; manual rotation and Paddle document orientation are separate. Inverse transforms map OCR polygons to the source display frame. [`ocr.py`](../invoiceiq/extraction/ocr.py) lazily loads Paddle CPU detection and English recognition, optionally enables document orientation, and serializes inference. `parse_paddle_result` adapts model output to page lines, boxes and recognition confidence. Import, model, initialization and inference errors are distinct issues; native PDF mode continues to work independently.

## Semantic ranking and normalization

[`semantic/service.py`](../invoiceiq/semantic/service.py) turns geometry, tokens and detected tables into `InvoiceData` through `extract_invoice`; `process_invoice` wraps document and semantic processing. [`aliases.py`](../invoiceiq/semantic/aliases.py) defines field labels; [`candidates.py`](../invoiceiq/semantic/candidates.py) combines label patterns and fuzzy label strength, while the service uses same-line and spatially nearby candidates. Exact labels and stronger geometry generally outrank fallback evidence. Longer labels can qualify via fuzzy similarity of at least 0.86. Ranking is bounded 0–100, with a recognition penalty when OCR confidence is available. Equivalent candidates collapse; a different runner-up within six points leaves the value unresolved. Scores under 65 or OCR confidence under 0.55 can mark low confidence. Up to six alternatives are kept.

[`normalize.py`](../invoiceiq/semantic/normalize.py) returns dates, Decimal amounts, currency codes or unresolved results for ambiguous formats. [`parties.py`](../invoiceiq/semantic/parties.py) uses party sections and surrounding evidence; [`items.py`](../invoiceiq/semantic/items.py) maps table headers and can reconstruct fallback rows. `InvoiceField` distinguishes chosen value, status, selected evidence and alternatives. `Evidence` retains raw text and source page, box, method and available OCR confidence.

## Finance, review and persistence

[`validation/service.py`](../invoiceiq/validation/service.py) applies structural, date, currency, tax, evidence and monetary rules to a `CheckContext`. [`finance.py`](../invoiceiq/validation/finance.py) extends quantity × unit price, accounts for evidenced discounts and tax conventions, and compares totals using Decimal. Example under explicit tax-exclusive inputs: quantity 2 × price 50 gives 100; a 10 discount gives 90; tax at 10% gives 9. With a net subtotal of 90, 5 shipping, zero additional charges and no second invoice-level discount, grand total is 104. A printed payment of 20 implies due 84. A stated 110 total fails the grand total check. With tax-inclusive 110 at 10%, the embedded tax is 110 − 110/1.10 = 10. [All rules and applicability](VALIDATION_RULES.md)

[`duplicates.py`](../invoiceiq/validation/duplicates.py) identifies exact byte matches via SHA-256 and business candidates via invoice identifiers, vendor/tax identity, date, currency, total and optional line/text similarities. It rejects incompatible tax IDs or currencies and guards against template-only matches. [`review.py`](../invoiceiq/validation/review.py) creates immutable extraction snapshots, validates current values, transitions review states, records audit events and requires confirmation for decisions. Editing a reviewed invoice begins by reopening it. A saved invoice is revision-checked by [`registry/repository.py`](../invoiceiq/registry/repository.py). SQLAlchemy projections and append-only review/payment history are stored transactionally; see the [schema](DATABASE_SCHEMA.md).

[`analytics.py`](../invoiceiq/registry/analytics.py) groups invoice dates by month, quarter or year and separates currencies. Average uses observed totals; vendor concentration is vendor invoiced total ÷ currency invoiced total when the denominator is positive. [`payments.py`](../invoiceiq/registry/payments.py) computes paid as verified/defensible opening plus signed ledger entries through cutoff. Outstanding is billed less paid. Positive past-due balances are overdue; aging buckets group positive balances by due date and currency. Unknown opening remains unknown. An excess payment can produce a credit, and reversals remain ledger events rather than deleting history.

## Reporting

[`reporting/config.py`](../invoiceiq/reporting/config.py) describes source, cutoff, scope and limits. `collect` takes session reviews and/or a Registry and builds a filtered `Scope`, with saved records taking precedence on shared identity or file hash. `build_report` projects tables and chart inputs. [`workbook.py`](../invoiceiq/reporting/workbook.py) creates filterable typed spreadsheets, native charts, frozen rows and conditional rules; high-precision numbers can be stored as exact text. [`export.py`](../invoiceiq/reporting/export.py) serializes CSV, JSON with exact Decimal strings, and ZIP with a digest manifest. External strings are kept as XLSX text and escaped in CSV; paired path and size limits protect export packaging. [Reporting guide](reporting.md)

## Trace one invoice

Use synthetic `doc-0012.pdf` for correction and `doc-0142.pdf` for the already-verified digital reporting path. Values below describe data structures and observed fixture behavior.

| Step | Actual code | Input and output |
| --- | --- | --- |
| 1. Upload | [ui/app.py](../invoiceiq/ui/app.py) `upload_page` | Browser PDF → uploader event |
| 2. Accept | Same file, `_accept_uploads`, `_accept` | Uploaded object → filename and bytes |
| 3. Validate | [ingestion/documents.py](../invoiceiq/ingestion/documents.py) `inspect_document` | Validated bytes → `DocumentMetadata` with ID, digest and pages |
| 4. Classify | [extraction/classify.py](../invoiceiq/extraction/classify.py) `classify_document` | PDF → `Classification` and per-page strategy |
| 5. Extract | [extraction/service.py](../invoiceiq/extraction/service.py) `process_document` | Bytes and `Settings` → lines, blocks, tables and issues |
| 6. Select fields | [semantic/service.py](../invoiceiq/semantic/service.py) `extract_invoice` | `DocumentResult` → `InvoiceData` |
| 7. Normalize | Same service, `_value`, and [normalize.py](../invoiceiq/semantic/normalize.py) | Raw numeric token → Decimal or unresolved field |
| 8. Validate | [validation/service.py](../invoiceiq/validation/service.py) `validate` | Invoice and policy → observed/expected findings |
| 9. Compare | [validation/review.py](../invoiceiq/validation/review.py) `refresh_duplicates` | Active records and authorized saved peers → candidate evidence |
| 10. Route | [ui/review_session.py](../invoiceiq/ui/review_session.py) `register_reviews` | Result and fields → human review record |
| 11. Correct | [validation/review.py](../invoiceiq/validation/review.py) `save` | Replace current grand total with the verified expected Decimal; original survives |
| 12. Revalidate | Same module, `revalidate` | Corrected amount → updated findings and history |
| 13. Approve | Same module, `ready`, `approve` | Confirmation, findings and state → approved snapshot or actionable error |
| 14. Persist | [registry/repository.py](../invoiceiq/registry/repository.py) `Registry.save` | Record, intake and revision → transactional saved revision |
| 15. Aggregate | [registry/analytics.py](../invoiceiq/registry/analytics.py) `as_of_entries`, `totals`, `time_series` | Entries and cutoff → currency-scoped summaries |
| 16. Export | [reporting/export.py](../invoiceiq/reporting/export.py) `generate` | Prepared report → workbook bytes and download metadata |

The browser verification reopened `IQ-00142` as an approved EUR 1,851.74 register row and verified its complete ZIP against the manifest. Approval applied to review data only. [QA evidence](QA_REPORT.md)

