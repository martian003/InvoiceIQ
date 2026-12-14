# InvoiceIQ

**Intelligent Invoice Processing and Financial Automation**

![Python 3.11](https://img.shields.io/badge/Python-3.11-3776AB) ![Streamlit](https://img.shields.io/badge/UI-Streamlit-FF4B4B) ![SQLite](https://img.shields.io/badge/Registry-SQLite-003B57) ![OpenPyXL](https://img.shields.io/badge/Reports-OpenPyXL-217346)

InvoiceIQ turns digital and scanned invoices into structured records with source evidence. It brings extraction, financial validation, human approval, payment tracking, and Excel reporting into one local workspace.

![Overview with synthetic demo controls](docs/screenshots/phase-6a/01-overview.png)

## What it solves

Scans and inconsistent invoice layouts make manual rekeying slow. Incorrect totals and duplicates can carry over into spreadsheets. Scattered records also make outstanding payments and recurring Excel reporting difficult to reconcile.

InvoiceIQ accepts PDF, PNG, and JPEG files. It extracts native PDF text and tables or applies optional CPU OCR with image preprocessing. It identifies invoice fields and line items, retains source provenance, checks arithmetic, and proposes duplicate candidates for human review. Approved records can be saved, searched by vendor, and analyzed for payments, expenses and accounts payable aging. Reports are available as XLSX, CSV, JSON and ZIP.

```mermaid
flowchart LR
    U[Streamlit upload] --> I[Validated ingestion] --> X[Native PDF or OCR]
    X --> S[Semantic fields and items] --> V[Validation and duplicates] --> H[Human review]
    H --> R[SQLite registry] --> A[Expense and aging analytics]
    H --> E[Reporting]
    R --> E --> F[Excel CSV JSON ZIP]
```

| Layer | Tools |
| --- | --- |
| Runtime and interface | Python 3.11, uv, Streamlit, Pandas, Plotly |
| Parsing and OCR | PyMuPDF, pdfplumber, Pillow, NumPy, optional PaddleOCR, PaddlePaddle and OpenCV |
| Domain and persistence | Pydantic, Decimal, RapidFuzz, SQLAlchemy, SQLite, Alembic |
| Reporting, fixtures and QA | OpenPyXL, ReportLab, Faker, pytest, Ruff, coverage.py |

## Install and run

Install Git and [uv](https://docs.astral.sh/uv/getting-started/installation/). For a published checkout, replace the placeholder with its confirmed clone URL.

```sh
git clone <repository-url> InvoiceIQ
cd InvoiceIQ
uv python install 3.11
uv sync --locked
uv run streamlit run app.py
```

These commands apply to Windows and Linux. Phase 7 was verified on Windows. The prepared Linux CI has yet to run on GitHub. For local CPU OCR, use `uv sync --locked --extra ocr` and `uv run --extra ocr streamlit run app.py`. The first OCR request needs cached official model weights or access to download them. [Deployment and installation details](docs/DEPLOYMENT.md)

For persistent SQLite, set `INVOICEIQ_STORAGE=local` and optionally `INVOICEIQ_DB_PATH` to a private path. Run `uv run python scripts/registry.py init` before launch. For a separate synthetic corpus and demonstration workbook:

```sh
uv run python scripts/generate_demo_data.py --count 12 --seed 42 --output benchmark-output/readme-demo
uv run python -m scripts.demo_report
```

## Try it

1. Load synthetic documents from **Overview** or add them in **Document Upload**.
2. In **Processing Center**, select **Process all** and inspect fields against the original page.
3. In **Review and Correction**, inspect findings, correct values, re-run validation, approve, and save to the registry.
4. Use **Invoice Registry** for vendor lookup and manual payments. Open **Expense Analytics** to see spending and aging by currency.
5. In **Reports and Exports**, choose a report source and preset, generate the report, and download the workbook.

Sample uploads run through extraction. **Initialize synthetic demo records** inserts separate structured registry examples directly. [User guide](docs/USER_GUIDE.md) · [Portfolio demo](docs/DEMO_GUIDE.md) · [Screenshots](docs/screenshots/README.md) · [Synthetic workbook](outputs/demo/invoiceiq-synthetic-report.xlsx)

![Original source and extracted invoice fields](docs/screenshots/phase-6a/04-extraction-inspection.png)

## Verification and limitations

The locked base suite passed **86 tests** with 3 OCR-related skips. The OCR-enabled Phase 7A run passed **89 tests**. In a 12-document synthetic evaluation, all displayed grand totals matched. Matched line-item field accuracy was **74.0% overall** and **41.1% for three scanned PDFs**. The separate eight-document end-to-end sample found both labeled financial errors and both duplicate pairs. Repeat Excel export for 14 records took **1.79 s**. [QA results](docs/QA_REPORT.md) · [Performance](docs/PERFORMANCE.md)

Review remains essential for unclear scans, unsupported layouts and uncertain matches. Amounts remain separated by currency. Arithmetic checks do not establish authenticity or tax compliance. Demo sessions are temporary and isolated. Local SQLite is intended for a single owner. Hosted OCR, concurrent capacity, and private multi-user operation require separate verification. [Security](docs/SECURITY.md) · [Extraction methodology](docs/EXTRACTION_METHODOLOGY.md)

[Architecture](docs/ARCHITECTURE.md) · [Technical guide](docs/TECHNICAL_GUIDE.md) · [Internal API](docs/API_REFERENCE.md) · [Database schema](docs/DATABASE_SCHEMA.md) · [Validation rules](docs/VALIDATION_RULES.md)

## Author

Rohit Raj Hembram · [GitHub](https://github.com/martian003) · [LinkedIn](https://www.linkedin.com/in/rohit-raj-hembram-29a673290/)

