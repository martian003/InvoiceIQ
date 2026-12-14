# InvoiceIQ Phase 6B reporting

InvoiceIQ creates a client-ready Excel workbook and companion CSV and JSON exports from the same dated report snapshot. The report builder is under **Reports and Exports**. The earlier document and registry downloads remain available on the same page.

## Build a report

1. Select the saved registry, the current extraction session, or both. Saved versions take precedence when both scopes contain the same document ID or exact file fingerprint.
2. Choose a preset and enter a title, optional organization and reporting date. Expand the invoice filters to set the invoice date range, vendors, currencies, invoice types, payment statuses, review statuses and validation statuses.
3. Use the disclosure controls to include archived, confirmed duplicate or unreviewed records where appropriate for audit work. Preview the selected invoice, item, vendor and currency counts, exclusions and warnings before sending the report.
4. Customize worksheets, charts, register columns and file formats. Generate and download the available files. Settings persist during the session. Changing settings invalidates the current generated snapshot.

| Preset | Worksheets |
| --- | --- |
| Basic Invoice Extraction | Invoice Register, Line Items, Tax Summary |
| Accounts Payable Report | Executive Summary, Invoice Register, Vendor Analysis, Payment History, Accounts Payable, Aging Analysis |
| Data Quality and Audit Report | Invoice Register, Validation Issues, Duplicate Report, Review History, Methodology |
| Complete Business Report | All 14 worksheets |

Approved, active invoices are the default. Confirmed duplicates are excluded by default. Heuristic duplicate candidates remain identifiable for user review. A broad date, status or archive opt-in can change reported totals.

## Workbook and export structure

| Worksheet | Data |
| --- | --- |
| Executive Summary | Included/excluded counts, financial totals by currency, top vendors, monthly invoiced expenses, scope and chart highlights |
| Invoice Register | Selected invoice columns, dates, vendor, amounts, balance and disposition |
| Line Items | Item identifiers linked to invoice IDs, units, quantities, prices and extraction status |
| Vendor Directory | Vendor identities, permitted contact details and observed invoice dates |
| Vendor Analysis | Vendor spending, tax, paid amounts, concentration and balances by currency |
| Tax Summary | Stated tax evidence and monthly totals by tax type and currency |
| Monthly Expenses | Invoiced spending, volume, discounts, average, monthly changes and cumulative spending |
| Payment History | Dated signed ledger entries, reversal status and reversal links |
| Accounts Payable | Positive or unobservable balances, dated payment status and due-date intervals |
| Aging Analysis | Known positive balances by currency, age and vendor |
| Validation Issues | Rule outcomes with severity, observed and expected values, differences and source pages |
| Duplicate Report | Candidate pairs, evidence, contradictions and reviewer disposition |
| Review History | Recorded actions, permitted edits, notes and timestamps |
| Methodology | Scope, lineage and calculation and disclosure conventions |

The workbook uses OpenPyXL with editable charts, filterable native tables, frozen headings, status conditional formatting and print settings. The CSV package uses UTF-8 with BOM and carries the selected CSV tables. The JSON report includes metadata, structured invoice records, original and corrected snapshots and permitted review evidence. The complete ZIP includes the workbook, selected CSV tables, JSON, methodology, and a manifest with byte sizes and SHA-256 digests. Extracted text and retained originals are optional, separately enabled, and available only where the current workspace has them.

## Calculation conventions and limits

The reporting layer calls the existing registry balance, totals, aging, vendor and time-series calculations. Monetary amounts are grouped by the stated currency and never converted or combined across currencies. Missing money stays blank. Invoiced expenses come from billed amounts. Ledger cash includes signed payments and reversals through the selected cutoff. An opening historical amount is included once when the existing ledger logic can establish it. Positive balances feed aging, with balances due on the reporting date classified as not yet overdue. The report uses the current saved or working invoice, archive and review state with a historical payment cutoff, so it cannot reconstruct earlier versions of those states.

When the invoice supplies GST components, the GST aggregate is omitted from the component rows. A stated total is used as unsplit tax only where no numeric components are available. Missing components can leave the tax-type breakdown incomplete. Currency tax totals use the stated invoice total tax. These figures are for operational analysis rather than tax certification.

JSON encodes Decimal values as base-10 strings. Excel preserves up to 15 significant digits in numeric cells. Larger or unusually precise source amounts appear as exact text. Analysis ratios and averages may be rounded for display. Use the JSON values for exact interchange and Excel numeric displays at the currency minor-unit tolerance. A chart is omitted when its observed values cannot all safely be plotted or when a spending trend has fewer than two observations. The executive invoice count links to the register when its invoice ID column is present. It includes a saved numeric result for viewers that do not recalculate. The remaining summaries are dated snapshots.

## Privacy and operational bounds

Report generation is local and in memory, with session-scoped results. Spreadsheet text remains text in XLSX, and CSV prefixes formula-like strings. Negative Decimal amounts remain numbers. Filenames and ZIP paths are sanitized.

Default disclosures exclude contact data, tax identifiers, customer and purchase-order fields, source filenames, item descriptions and SKUs, raw evidence and private notes and payment references. Vendor names and invoice identifiers are business keys and remain visible. Review those keys and the report title before external delivery. Optional text or retained originals can contain everything present on the document and require sensitive disclosure. The default delivery limit is 32 MiB, configurable up to 64 MiB in the builder. Scope is limited to 2,000 source records and workbook projections to 800,000 cells per generation.

## Reproduce the synthetic workbook

```powershell
uv run python -m scripts.demo_report
uv run streamlit run app.py
```

The command creates [the synthetic workbook](../outputs/demo/invoiceiq-synthetic-report.xlsx) from a new in-memory registry. Its four currencies, payments, candidate pairs and audit events come from the fictional seed records. The seed action populates structured records and does not run OCR. The separate application smoke test uploads a synthetic PDF, processes it locally, and builds Excel from the resulting session data. No independent evaluation invoices or answer key were supplied with the Phase 6B brief.

```powershell
uv run pytest
uv run ruff check .
```


## Verified delivery

The synthetic demonstration contains 14 worksheets and 30 native charts. In the final local run, Excel serialization took about 3.3 seconds for 14 seeded invoices. Native Excel reopened the workbook and recalculated the Executive Summary count from 14 to 13 and back after a temporary edit on a read-only verification copy.

A separate Chrome run uploaded, extracted, approved and saved the digital synthetic invoice IQ-00142. The downloaded workbook reported EUR 1,851.74, and the complete ZIP contained the same workbook and matching file digests.
