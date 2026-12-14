# InvoiceIQ Phase 7A quality assurance

**Assessment.** The Windows local release candidate passed the core application acceptance checks. The resource-conscious profile is ready for a Phase 7B hosted synthetic pilot. Linux build verification, real-invoice accuracy, hosted resource behavior and authentication for private data remain release boundaries.

## Environment and coverage

Verification used the existing uv-managed environment on Python 3.11.15 and Windows build 26300. Tests use synthetic documents and disposable SQLite databases. Chrome inspected the shipped Streamlit entry point, and native desktop Excel reopened the generated workbook. [Local benchmark methodology and raw timing commands](PERFORMANCE.md)

No independent `InvoiceIQ_Test_Pack.zip`, extracted pack or expected-results key was provided. The existing 200-document synthetic corpus was used instead. Phase 7A did not tune extraction using the evaluation results. The evaluation split and the layout holdouts have previously been exercised in this project, so they are repeat synthetic regression samples.

## Issue register

| ID | Severity | Finding | Disposition |
| --- | --- | --- | --- |
| QA-01 | High | A locally generated report could remain downloadable in a session after its source upload was removed. | Fixed by invalidating the report result upon removal. |
| QA-02 | High | A successful retry left an untouched failed review linked to stale extraction status and values. | Fixed for improved automated attempts. Human-reviewed and saved records are protected; the recovery transition is audited. |
| QA-03 | Medium | Retry controls remained disabled on the same rerun after a newly failed batch. | Fixed by evaluating control availability after processing and dispatching button actions through session callbacks. |
| QA-04 | Medium | Saved report collection made per-invoice detail queries for evidence and unused relationships. | Fixed with batched projections in a consistent read transaction. |
| QA-05 | Medium | OpenPyXL rendering allocated identical body styles for each cell. | Fixed by reusing immutable styles within each worksheet and bounded shared fills. |
| QA-06 | Medium | Legacy CSV exports prefixed legitimate negative numeric objects with apostrophes and used a narrower set of indirect formula markers. | Fixed with shared value-aware escaping, including externally supplied CSV headers. |
| QA-07 | Medium | Rejected upload feedback interpolated the raw filename into Markdown-capable UI. | Fixed using sanitized display filenames for validation and byte-limit feedback. |
| QA-08 | Medium | Persisted duplicate comparisons deserialized all field provenance and alternatives on every save. | Fixed by projecting only the values consumed by the existing comparison rules. |
| QA-09 | Medium | Very small documents could accumulate in the working session, and the future hosted profile lacked conservative batch limits. | Fixed with a session document ceiling and explicit isolated hosted profile. |
| QA-10 | Medium | Raster line-item accuracy varies with scans and layouts. | Open. Keep human review and evaluate on independent invoices before making accuracy claims. |
| QA-11 | Medium | Active-registry duplicate comparisons still scale with registry size. | Open. Projection reduced measured time. Revisit indexing or candidate selection only with evidence that it preserves recall. |
| QA-12 | Medium | Linux, hosted OCR, hosted concurrent workloads and private multi-user authorization lack integration evidence. | Open. Use the hosted profile for public synthetic data; complete hosting and security validation in the next phase. |

**12 findings recorded.** Nine resolved. Three medium remain. The review identified no unresolved critical or high defects in the tested local scope.

## Extraction benchmark

Each run selected 12 documents from a single split with seed 42 and the existing evaluator. Reference-present field accuracy uses normalized text and case, exact cleaned identifiers and normalized dates, and a 0.01 monetary tolerance. Coverage measures returned values for reference-present fields. Missing-field detection counts correctly absent reference fields. Item detection uses the evaluator's one-to-one row matching and item field accuracy is measured on matched rows. These samples do not establish universal OCR accuracy. [Benchmark conventions](benchmark.md)

| Header field | Development | Evaluation |
| --- | ---: | ---: |
| Invoice number | 12/12 | 12/12 |
| Invoice date | 11/11 | 12/12 |
| Vendor | 11/11 | 12/12 |
| Customer | 12/12 | 12/12 |
| Currency | 12/12 | 12/12 |
| Subtotal | 11/12 | 12/12 |
| Total tax | 11/12 | 12/12 |
| Grand total | 11/12 | 12/12 |

| Split and stratum | N | Coverage | Item precision | Item recall | Item field accuracy |
| --- | ---: | ---: | ---: | ---: | ---: |
| Development digital PDF | 5 | 100% | 100% | 100% | 100% |
| Development scanned PDF | 3 | 100% | 100% | 100% | 89.6% |
| Development image invoice | 4 | 90.3% | 100% | 95.7% | 75.0% |
| Development clean | 6 | 100% | 100% | 100% | 88.6% |
| Development degraded | 1 | 62.5% | 100% | 83.3% | 15.0% |
| Development other challenge | 5 | 100% | 100% | 100% | 100% |
| Development known layouts | 12 | 96.7% | 100% | 98.6% | 90.1% |
| Evaluation digital PDF | 5 | 100% | 100% | 100% | 100% |
| Evaluation scanned PDF | 3 | 100% | 100% | 100% | 41.1% |
| Evaluation image invoice | 4 | 100% | 100% | 100% | 90.9% |
| Evaluation clean | 11 | 100% | 100% | 100% | 89.3% |
| Evaluation degraded | 1 | 100% | 100% | 100% | 27.6% |
| Evaluation known layouts | 3 | 100% | 100% | 100% | 100% |
| Evaluation held-out layouts | 9 | 100% | 100% | 100% | 62.2% |

Overall matched line-field accuracy was 90.1% in development and 74.0% in evaluation. Missing-field detection was **100% in each 12-document run**. The very small degraded strata should be interpreted as individual cases. The development run matched 68 of 69 reference lines.

## Validation, duplicates and financial controls

The label-input run supplied displayed structured values directly to the validation engine. It verifies rule behavior and is independent of OCR and semantic extraction. Pair counts distinguish exact hash matches and near business matches.

| Label-input check | Development, 121 documents | Evaluation, 79 documents |
| --- | ---: | ---: |
| Financial inconsistencies | 17/17, 0 false positives | 7/7, 0 false positives |
| Missing required fields | 24/24, 0 false positives | 18/18, 0 false positives |
| Exact duplicate pairs | 3/3, 0 false positives | 1/1, 0 false positives |
| Near duplicate pairs | 2/2, 0 false positives | 2/2, 0 false positives |
| Clean invoices passing | 72/72 | 50/50 |

The separate eight-document end-to-end evaluation used seven digital PDFs and one scanned PDF. It detected both labeled financial inconsistencies and both missing fields, with zero false positives for either check. It found the one exact and one near duplicate pair, with no false positive pairs across 28 possible pairs. Review routing was 7 true positives, 1 false positive and 0 false negatives (87.5% precision, 100% recall).

Controlled tests exercise vendor and currency conflicts, exact hashes, uncertain candidates and explicit confirmation or dismissal. Similar or unidentifiable transactions remain a human decision. The core review tests cover required evidence, value and line-item corrections, revalidation, approval and override restrictions, duplicate decisions, rejection and reopening. Approval updates review data only.

Financial controls compare against independently specified tax-inclusive and tax-exclusive results, GST component totals, VAT, credits, unknown balances and partial payments. In the reporting fixture, USD 100.25 less signed cash of 30 − 30 + 20 gives **USD 80.25** overdue; a future USD 40 payment is excluded at cutoff, and EUR 30.50 stays separate. SQLite tests cover initialization, migrations, foreign keys, rollback, precision, archive filtering, restart persistence, backup integrity and isolated demo scopes.

## Integration, browser and workbook

Chrome loaded all eight pages at 1440 × 900 in the isolated hosted-demo profile with no reported Streamlit exception or page-level horizontal overflow. The browser uploaded, classified and extracted a digital invoice, approved and saved it, and downloaded the Excel and ZIP reports. Reopening the downloaded workbook confirmed approved **IQ-00142**, **EUR 1,851.74**, and all 14 sheets. The package checksum manifest matched its members.

AppTest exercises document upload using an advisory MIME type with valid content, result recovery after a simulated failure, session preferences, extraction, correction, approval, save, restart, partial payment, analytics and report download controls. Ingestion regression coverage includes empty, damaged, encrypted, mismatched and unsupported files, excess dimensions and page counts, multiple uploads and sanitized paths. Content and extension checks are authoritative; MIME labels are informational. Real local PaddleOCR ran on scanned PDFs and on the rotated synthetic test image, where the test checks orientation, extracted text, confidence and coordinate evidence. Partial page and initialization-failure behavior have mocked coverage.

OpenPyXL verified all 14 worksheet names, typed amount and date cells, frozen rows, native table filters, validation formatting, chart references, cached report values, empty data and privacy cases. Native Excel opened the 30-chart demo and recalculated the linked invoice count from 14 to 13 and back on a disposable read-only verification copy. ZIP checks covered intact members, sanitized filenames, expected redaction and exact Decimal serialization.

## Security and hosting boundary

The code review covered content validation, bounded images and queues, path stripping, parameterized SQL, CSV/XLSX formula handling, ZIP members, sensitive exports, temp backup cleanup and per-session scope. The repository-pattern scan found no matching credential literals in inspected source files. Ignore rules cover local databases, backups, private upload/report files, caches and benchmark artifacts. The OSV advisory query submitted only public names and versions for 105 installed distributions and returned no reported findings for that sampled environment. This is a scoped review and regression test, not a penetration test.

Community Cloud supports selecting Python 3.11 and can resolve the committed `uv.lock`. Set `INVOICEIQ_HOSTED_DEMO=1` for an isolated synthetic pilot. The profile uses in-memory SQLite with no local backup access, disables default OCR initialization, and uses smaller upload and batch limits. Verify Linux wheel installation, first-use model availability if OCR is enabled, and concurrent memory behavior on the target host before opening the pilot. Private multi-user use requires authentication and production-specific upload, media, retention and rate controls. [Community Cloud dependency guidance](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/app-dependencies) · [Python version selection](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/deploy)


## Automated results and reproduction

The locked base environment passed **86 tests** and skipped three OCR-dependent cases (two optional OpenCV geometry tests and one opt-in PaddleOCR integration test). The OCR-enabled suite passed **89 of 89 tests** with zero failures and zero skips. Coverage.py measured **87.04% statement coverage** (6,051 of 6,952 statements) across `invoiceiq`. The Paddle optional compilation-cache warning did not affect inference. Ruff passed.

```powershell
uv sync --locked
uv run pytest
uv run ruff check .
uv sync --locked --extra ocr
$env:INVOICEIQ_REAL_OCR = "1"
$env:PADDLE_PDX_CACHE_HOME = "$PWD/.ocr-models"
$env:COVERAGE_FILE = "$PWD/benchmark-output/phase7a/.coverage"
New-Item -ItemType Directory -Force benchmark-output/phase7a | Out-Null
uv run --no-sync coverage run --source=invoiceiq -m pytest
uv run --no-sync coverage report
uv run --no-sync python scripts/evaluate_invoices.py --split evaluation --limit 12 --output benchmark-output/phase7a/fields-evaluation
uv run --no-sync python scripts/evaluate_validation.py --split evaluation --output benchmark-output/phase7a/validation-evaluation
uv run --no-sync python scripts/evaluate_validation.py --mode end-to-end --split evaluation --limit 8 --output benchmark-output/phase7a/validation-extracted
```

CLI outputs stay in the ignored `benchmark-output/` directory. To reproduce development results, use `--split development` and a different output path.

## Phase 7B documentation verification

The locked base verification reran 89 collected tests and finished with 86 passed, 3 optional OCR skips and no failures. Ruff passed. The documented synthetic generation and SQLite initialization commands ran in ignored output paths. Chrome started the app and captured the current report builder with seeded synthetic records. The Phase 7A OCR, performance and accuracy observations above retain their original scope.
