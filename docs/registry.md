# Phase 5 invoice registry

## Run the workspace

Use the existing uv environment. The default mode, **demo**, creates one in-memory SQLite database per Streamlit session. It keeps saved invoices across page navigation within that session. Separate sessions each have their own database. Demo data disappears when its session ends or Streamlit restarts.

For a private single-owner installation, explicitly enable local storage:

```powershell
uv sync --locked
$env:INVOICEIQ_STORAGE = "local"
$env:INVOICEIQ_DB_PATH = "$PWD/private/invoiceiq.sqlite3"
uv run python scripts/registry.py init
uv run streamlit run app.py
```

The database path defaults to `private/invoiceiq.sqlite3` in local mode. Files under the committed synthetic demo directory are disallowed. For scanned invoices, install and launch with the existing OCR extra:

```powershell
uv sync --locked --extra ocr
$env:PADDLE_PDX_CACHE_HOME = "$PWD/.ocr-models"
uv run --extra ocr streamlit run app.py
```

Use demo mode for any hosted public demonstration. Local mode exposes the configured database to sessions that reach that local app, so bind a private installation to a trusted local interface. This app has no authentication layer or database encryption. Streamlit session memory is temporary and hosting does not make local disk durable.

## Database and migrations

The runtime uses SQLAlchemy 2.0 sessions backed by SQLite. Every connection enables foreign keys. Writes run in short transactions with rollback on error and close their connection afterward. SQLite serializes writes. A persistent review save checks the last observed revision before overwriting current fields. Database access uses bound SQLAlchemy parameters. Migrations run through Alembic on an empty or recognized database. Startup never resets a database.

```powershell
uv run alembic current
uv run alembic upgrade head
uv run alembic check
```

These commands use the configured local database path. The same migration applies to the isolated demo engines. The initial revision is `0001`. Eleven application tables and the Alembic version table are created. The repository boundaries allow future database work. SQLite is the verified backend.

```mermaid
erDiagram
    DOCUMENTS ||--o| INVOICES : source
    VENDORS o|--o{ INVOICES : supplies
    CUSTOMERS o|--o{ INVOICES : billed
    INVOICES ||--o{ LINE_ITEMS : contains
    INVOICES ||--o{ TAX_BREAKDOWN : states
    INVOICES ||--o{ VALIDATION_RESULTS : checked_by
    INVOICES ||--o{ DUPLICATE_RELATIONSHIPS : compares
    INVOICES ||--o{ REVIEW_VERSIONS : versions
    INVOICES ||--o{ AUDIT_EVENTS : logs
    INVOICES ||--o{ PAYMENTS : receives
    PAYMENTS o|--o| PAYMENTS : reverses
```

Documents hold intake and processing metadata plus an optional original BLOB. Invoices hold the current indexed header amounts, party references, review disposition and archive flag. Their line items, stated tax components, findings and duplicate evidence are relational children. Review version zero preserves the original extraction. Later versions contain complete current review snapshots, including field provenance, policies, candidate evidence and validation. Review and registry audit events append alongside edits and payment actions.

Money is stored as canonical fixed-point decimal **text**, then reconstructed as Decimal. Amount-range queries and amount sorts use a SQLite collation that compares Decimal values exactly. SQL indexes support lookups, date filters and reporting by archive, status, currency and date. Ledger-derived fields use Python Decimal aggregation with batched SQL reads. Chart coordinates are converted to float for display only. Invoice, ledger and CSV amounts retain decimal precision.

## Save, reopen and manage invoices

1. Process an uploaded document and open Review and Correction. Use **Save invoice to registry** for the current draft, corrected state or approved version.
2. Open Invoice Registry to search, filter, page through records or inspect original and saved versions. Current payment status and historical balances are computed from the ledger. Choose the balance reporting date to change the cutoff.
3. Open a saved invoice for review, reopen it where appropriate, save corrections to revalidate it, then approve again and save the new revision. Stale saves are rejected and a confirmed reload can replace the session draft with the stored version.
4. Archive or restore an invoice with confirmation. Archive retains source metadata, snapshots and ledger history. Registry queries and default analytics omit archived rows unless explicitly requested where supported.

A stable document ID and unique file hash prevent repeated saves and exact re-uploads from creating additional rows. Case and punctuation normalization, exact tax-ID identity and exact normalized-name identity within currency are used for vendor records. The vendor tab shows candidate matches, relevant profiles, invoice histories and currency-specific totals. Fuzzy matches require human inspection. Vendor merging is outside this phase.

The original file remains in the working session by default. Local persistent mode offers an explicit original-retention checkbox before saving. A retained file can be previewed after restart. Otherwise the registry retains its source evidence and explains why the document preview is unavailable. Removing a working upload or clearing the working session leaves explicit registry saves intact.

## Payment conventions

The payment ledger keeps printed historical amounts and subsequent manual entries separate. It uses a stated paid amount or an opening amount derived from an explicit stated balance and total. Conflicting or unavailable opening evidence remains unknown until a reviewer records and explains the verified opening amount. An opening amount is anchored to the invoice date. A nonzero undated opening remains unknown in dated balances.

- Later manual events must be positive and use the invoice currency. Record only payments that occurred after the invoice’s printed paid amount and are new to the ledger.
- The reporting cutoff includes entries dated on or before it. Outstanding is stated invoice total less opening paid and net posted payments. Positive residuals are liabilities. Negative residuals remain visible as credit balances.
- A reversal appends a signed event linked to the original. A correction combines reversal and replacement in one transaction. The ledger retains both versions. A historical report before the effective reversal date still includes the original.
- Rejected, duplicate-confirmed and archived invoices cannot receive new manual ledger activity. Payment records are annotations of real-world events entered by the reviewer. InvoiceIQ executes no payments.
- Overdue requires a positive known balance and a due date before the reporting date. Aging groups are not yet due, 1–30, 31–60, 61–90, over 90 days or unknown due date. Unconfirmed balances remain outside the aging totals. Upcoming obligations cover the reporting date through 30 days ahead.

## Expense and vendor analytics

Analytics starts with approved, active invoices, excluding duplicate-confirmed records. An explicit option includes drafts and other review states. Reports use the currently saved invoice version and current archive/review states; only ledger dates and invoice issue dates are evaluated historically. This phase does not reconstruct historical review or archival states.

Amounts are partitioned by invoice currency. No exchange rates are collected. Invoiced spending is the stated grand total. Actual recorded cash is net manual ledger activity, with printed opening paid shown separately within computed total paid. Averages and shares use observed values. Unknown totals and balances remain visible as coverage counts. A zero-denominator growth or concentration value remains unavailable. Time series group by invoice date and compare adjacent calendar periods where a comparison exists.

Vendor summaries show invoice counts, approval counts, invoiced and paid values, average invoice amount, outstanding balance, first and latest invoice dates, overdue count and concentration by currency. Product and service tables group stated descriptions by currency, unit and invoice period. Quantity and average unit price require a comparable explicit unit. Component taxes and stated total tax are reported separately. One component row per tax type reflects the currently extracted summary model; item-level rates remain available on line items.

## Synthetic demo and backups

In either workspace, select **Initialize synthetic demo records**. For a local database, the equivalent command is:

```powershell
uv run python scripts/registry.py seed-demo
```

This selects up to 14 structured records from the existing synthetic corpus, including clean invoices, a duplicate pair, multiple currencies and illustrative partial payments. It imports annotations explicitly as demo data and performs no OCR. Seeded rows have a synthetic origin and no processing timestamp or original file. Stable synthetic IDs make initialization repeatable and leave existing invoice rows untouched.

Local workspace setup exposes **Prepare SQLite backup**. It uses SQLite’s online backup mechanism, then offers the consistent database file as a download. Backups can contain private invoice data, audit history and explicitly retained originals. The public demo omits backup controls. The app supports no database upload or restoration workflow. Registry, vendor, payment, invoice and audit exports use fixed safe filenames and formula-safe CSV where applicable.

## Verification scope

The integration suite uses temporary SQLite databases. It verifies migrations and foreign keys, exact Decimal round trips, rollback, duplicate-save prevention, backup integrity, session isolation, approval and audit persistence, dated payments and reversals, currency-separated analytics, and the Streamlit flow from synthetic PDF upload through approval, registry save and payment to analytics.

