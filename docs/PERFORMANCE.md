# InvoiceIQ Phase 7A performance

Measured on Windows NT 10.0 build 26300 with an AMD Ryzen 7 5800H (16 logical processors, about 15.3 GiB available to the local runtime). Python 3.11.15, uv 0.10.9, Streamlit 1.68.0, PyMuPDF 2.2, SQLAlchemy 2.0.59, OpenPyXL 3.1.5, PaddleOCR 3.3.3 and PaddlePaddle 3.2.2.

## Startup and process memory

- Streamlit returned its local health response **3.86 s** after launch. Chrome observed the first Overview controls **6.57 s** after navigating. These were successive checks with different start points; the health measurement includes polling and browser launch overhead.
- The digital and reporting benchmark process peaked at **216.8 MiB** resident working set. It retained staged results for up to 100 invoices in a synthetic benchmark, including the temporary in-memory registry.
- The separate CPU OCR process peaked at **997.9 MiB** while processing one scanned PDF twice. Its local official model cache occupied **19.8 MB**. The installed Windows Paddle package directory was **388.5 MB**, excluding other OCR packages and weights. These are local sizes, not Linux package-size or cloud capacity estimates.

## Digital processing

Each row is a fresh in-memory SQLite workload using a prefix of the same synthetic digital PDF sample. Times measure wall-clock seconds for the whole workload. The first digital workload follows workbook warm-up and is not a pure process cold start. PDF processing includes reading, ingest validation, classification, native text and table extraction. Financial validation creates the review record. Duplicate detection compares all selected session records; saves include persisted duplicate comparisons and individual transactions. Analytics runs on eligible saved entries. The workload is a local measurement and can be affected by concurrent benchmark processes.

| Invoices | Pages | PDF processing | Semantic | Validation | Session duplicates | Registry saves | Registry query | Analytics |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 1 | 0.066 | 0.048 | 0.004 | 0.0001 | 0.027 | 0.0032 | 0.0003 |
| 10 | 14 | 2.180 | 0.620 | 0.072 | 0.0020 | 0.403 | 0.0059 | 0.0018 |
| 25 | 33 | 5.526 | 1.291 | 0.184 | 0.0129 | 1.580 | 0.0058 | 0.0029 |
| 50 | 69 | 11.045 | 2.570 | 0.374 | 0.0795 | 4.911 | 0.0054 | 0.0050 |
| 100 | 127 | 24.085 | 5.526 | 0.972 | 0.5099 | 22.080 | 0.0076 | 0.0089 |

## CPU OCR

One generated image-only PDF, `doc-0005.pdf`, ran twice through the actual extraction service in a fresh process with local weights already present. Inference included document orientation. The first model initialization took **6.60 s**. OCR times include the first call's initialization and both runs' recognition/coordinate conversion. Host contention affected this one-document sample.

| Run | Pages | End-to-end seconds | OCR seconds per page | Result |
| --- | ---: | ---: | ---: | --- |
| Cold process, existing weights | 1 | 50.12 | 49.87 | Completed |
| Warm engine, same input | 1 | 40.36 | 40.07 | Completed |

First-use download latency and hosted OCR memory were outside the measurement. The model downloads on first use if weights are missing and a network source is available. The service handles unavailable OCR dependencies and missing models without preventing native digital extraction.

## Before and after

| Workload | Earlier | Phase 7A |
| --- | ---: | ---: |
| SQL statements for 14-invoice report collection | 146 | 9 |
| First report collection | 0.214 s | 0.043 s |
| Repeat report collection | 0.094 s | 0.040 s |
| First complete Excel serialization | 3.123 s | 1.799 s |
| Repeat complete Excel serialization | 3.187 s | 1.792 s |
| Saving 100 digitally extracted invoices including duplicate checks | 32.457 s | 22.080 s |

Report collection now batches ledger, document metadata, vendor, version, audit and duplicate queries under one read snapshot. It avoids opening retained originals and unused detail relationships. Workbook rows reuse identical style objects. Saved duplicate comparisons deserialize only evaluated values and preserve the same similarity rules. Registry saves still scale with the number of active records compared. OCR and PDF processing dominate longer document workloads.

## Reproduce locally

```powershell
uv sync --locked
uv run --no-sync python -m scripts.benchmark_release --output benchmark-output/phase7a/performance.json
uv sync --locked --extra ocr
$env:PADDLE_PDX_CACHE_HOME = "$PWD/.ocr-models"
uv run --no-sync python -m scripts.benchmark_release --ocr-only --output benchmark-output/phase7a/ocr.json
```

For a resource-constrained synthetic demo, set `INVOICEIQ_HOSTED_DEMO=1`. It forces in-memory storage, starts with OCR off and limits accepted uploads to 12 documents and 32 MiB per session. Batch ceilings are eight documents and 24 pages. An installed OCR stack can still be enabled manually. Validate Linux packages, process memory, disk usage and session concurrency on the target host before enabling OCR there. [Streamlit Community Cloud dependency documentation](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/app-dependencies)


Phase 7B retained these Phase 7A measurements. A locked Linux x86-64 dependency dry run resolved successfully on Windows. It did not run Linux packages or measure hosted performance.
