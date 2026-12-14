# InvoiceIQ Phase 6A

Phase 6A refines the light Streamlit workspace from intake through reporting. It uses the existing extraction, validation, review, payment, registry, and export services. The final Excel workbook is scheduled for Phase 6B.

## Workspace audit and changes

| Page | Issue observed in the previous interface | Phase 6A change |
| --- | --- | --- |
| Overview | Technical dataset information and separate counters obscured the next action. | A contextual next action, intake and review summaries, per-currency saved balances, and a synthetic walkthrough. |
| Document Upload | Large controls and repeated feedback pushed the accepted queue down. | Compact intake requirements, consolidated success feedback, an accepted-file table, a preview with explicit removal, and a direct route to Processing Center. |
| Processing Center | Advanced controls competed with the queue. Processing and verification were easy to confuse. | Expandable extraction settings, search and status filters, progress, distinct processing and verification columns, and remembered document context. |
| Extraction inspection | Source and structured output competed for width. File and evidence controls were scattered. | A fit-to-panel viewer beside structured fields, page navigation, source highlighting, optional overlay and zoom, and grouped downloads. |
| Review and Correction | Frequent actions sat below long forms and severity was hard to scan. | A queue and workstation with early lifecycle controls, an unsaved draft indicator, severity-ordered findings, evidence jumps, and explicit review decisions. |
| Data Quality | Distributions and repeated filters occupied the top of the page. | Prioritized metrics, a findings-first table, readable statuses, and optional distributions that render on demand. |
| Invoice Registry | Three rows of filters and a wide dataset delayed invoice selection. | Summary counts above the filters, a compact invoice table, secondary filters and exports in expanders, and the existing payment and vendor detail workflows. |
| Expense Analytics | Wide breakdowns preceded charts and each tab calculated results on every visit. | Currency-specific summaries and charts first, supporting details, and calculation of the visible reporting tab. |
| Reports and Exports | The page was a placeholder. | Working downloads grouped by category, available format and data scope. |

## Reusable UI and navigation

The workspace uses a slate-on-white palette with blue action and focus states. Status badges pair color with readable text. The shared UI modules provide page headings, compact metrics, bordered panels, empty states, status and format badges, and financial and date formatters. The chart component retains the measured Decimal value in hover text and uses numeric coordinates for plotting. Input and export data preserve their original representations.

The sidebar puts Overview, Document Upload and Processing Center first, followed by Review and Correction and Data Quality, then Invoice Registry and Expense Analytics. Reports and Exports has a separate Output group. The sidebar identifies the storage mode and the accepted document count.

Key filters and selections are restored during the current session. Review drafts remain tied to their review record. Navigating between pages uses stored extraction results. The bounded preview cache holds up to six original raster pages in each session and is cleared when intake is cleared. Reports defer supported serializers to the download action and build ZIP archives on explicit request. Vendor analytics and data-quality chart groups are lazy.

## Synthetic demonstration and screenshots

Run `uv run streamlit run app.py` from the repository root. For scanned invoices, use `uv run --extra ocr streamlit run app.py` with the local OCR models available. Keep the demo storage mode for a disposable workspace.

1. Open Overview and initialize the synthetic registry demonstration to populate the saved ledger and charts.
2. Open Document Upload and upload the synthetic files `doc-0142.pdf` (digital), `doc-0005.pdf` (scanned) and `doc-0012.pdf` (digital with validation issues) from `data/demo/documents`.
3. Process all three documents. Inspect an extracted field and its original page in Processing Center. Open Data Quality and filter the issue table.
4. Open the issue-bearing invoice in Review and Correction. Start review, check the financial policy and evidence, correct the field, save the draft and re-run validation. Complete the review decision and save the invoice to the registry.
5. Open the saved invoice and record a positive partial payment below its outstanding balance. Inspect the payment status, balance, and same-currency analytics.
6. Open Reports and Exports, choose Extracted invoice data, select the digital invoice and download its extracted text.

Capture the actual pages at a desktop viewport in the disposable synthetic workspace. For inspection and review captures, scroll until the original and corresponding fields are visible. The portfolio captures use 1440 × 900 and contain synthetic records only.

[Overview](screenshots/phase-6a/01-overview.png) · [Upload](screenshots/phase-6a/02-document-upload.png) · [Processing](screenshots/phase-6a/03-processing-center.png) · [Extraction inspector](screenshots/phase-6a/04-extraction-inspection.png) · [Review](screenshots/phase-6a/05-review-and-correction.png) · [Registry](screenshots/phase-6a/06-invoice-registry.png) · [Data quality](screenshots/phase-6a/07-data-quality.png) · [Expense analytics](screenshots/phase-6a/08-expense-analytics.png) · [Reports](screenshots/phase-6a/09-reports-and-exports.png)

## Accessibility and limits

Native widget labels, visible keyboard focus, textual states, and readable amount and date formats support common navigation tasks. Chart values are also available in supporting tables. Dense tables and tab rows can require horizontal scrolling within their containers. Optional preview zoom can increase scrolling. Full mobile and assistive-technology conformance were outside this phase. OCR runtime varies with the document, machine and local model warm-up.


## Verification

Chrome processed three uploaded synthetic PDFs, including one scanned PDF through local PaddleOCR, and downloaded the extracted-text report for the digital sample. The eight routes were checked at 1366 × 768, with visual captures at 1440 × 900. Processing, review and analytics were also checked at 1920 × 1080, and upload and data quality at 820 × 900.

The regression suite covers field correction and revalidation, approval, saved registry versions, a recorded partial payment, and the resulting analytics. Phase 6A adds a smoke test for export availability and queue preferences after navigation.
