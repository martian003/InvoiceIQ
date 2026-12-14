# Phase 4 validation and review

## Review an invoice

1. Add files in Document Upload and process them in Processing Center. The app creates a validation and review record for each first extraction and compares it with other processed invoices in the session.
2. Open Review and Correction. Search or filter the queue by vendor, document type, review state, severity or duplicate status. Select an invoice and choose **Start review**.
3. Compare the original preview with the extracted values, highlighted source fields and rule findings. **Observed** values come from the current invoice. **Calculated** values come from the validation rules.
4. Edit metadata or amounts, choose a listed extraction alternative, or add, edit and remove line items. Financial edits use text input and Decimal parsing. Changes remain drafts across page navigation. Reset restores the selected field from the original extraction when the draft is saved.
5. Set the invoice's accounting conventions in **Policy** when the source supports them. Save changes to revalidate the corrected data immediately. **Re-run validation** checks the saved version without OCR. Resolve or dismiss duplicate candidates with an explicit reason.
6. Mark the saved review ready, then confirm approval or rejection. Approval gathers a written override for unresolved Error or Critical findings and requires all duplicate decisions. Approval applies to the reviewed data inside InvoiceIQ.

**Data Quality** shows measured rule outcomes, missing required fields, financial findings, duplicate evidence and review status. Its passing count requires a successful grand total check and zero unresolved blocking findings. Its actionable issue view uses warning, error and critical findings. Filters can expose other individual rule outcomes.

## Validation architecture

`invoiceiq/validation/service.py` accepts a registry of rule callables and supports single and batch evaluation. Each finding records rule ID, category, severity, outcome, field and available evidence. Numerical comparisons add observed amount, computed amount and difference. Rule results can pass, fail, warn, be inapplicable or be unable to evaluate. Required-field omissions distinguish ambiguous extraction, reviewer-confirmed source absence, known extraction omission, unavailable processing and unknown cause.

Policy defaults require invoice number, invoice date, vendor, currency and grand total. Customer, subtotal, tax, vendor tax ID and line-item requirements can be enabled when applicable. Date rules check calendar validity, chronology, future issue dates and recognizable payment terms. Currency rules check configured codes and relevant alternative or line-item evidence. A reviewer can resolve alternatives while the original candidates remain available. Mixed line currencies suppress monetary aggregation. OCR recognition scores, heuristic extraction scores, validation outcomes and review states are displayed independently.

## Financial conventions

- Line extension is quantity multiplied by unit price. Subtract fixed or percentage line discounts once. After discounts, calculate tax from the net base for tax-exclusive unit prices or extract the tax portion from gross for tax-inclusive prices. Line totals may be gross or net according to the selected policy. The app recognizes explicit inclusive and exclusive unit-price statements from the source.
- Subtotal is net merchandise value before invoice-level adjustments. Sum net line amounts directly or remove stated line taxes from gross line amounts. Grand total is subtotal plus stated tax, shipping and additional charges, less the invoice-level discount. The percentage discount can use a net or gross basis.
- A pre-tax invoice discount can reduce the taxable base. Policy can include shipping or additional charges in that base. The amount due is the stated grand total less stated payment. Credit notes retain signed values.
- GST, CGST, SGST, IGST and VAT components can be reconciled to total tax. Explicit base and rate fields support component arithmetic. Invoice-level tax adjustments require sufficient evidence before comparing line taxes to invoice tax. GSTIN checks inspect identifier structure when indicated by the source or an INR vendor-tax policy. They perform no lookup or registration check. [GST portal format guidance](https://tutorial.gst.gov.in/userguide/refund/Refund_of_ITC_paid_on_Exports_of_Goods_and_Services.htm)
- Expected amounts use half-up rounding for the currency's configured minor units. The threshold is the larger of the configured tolerance and half a minor unit, with 0.01 as the default configured tolerance. Missing charges, discounts or taxes are treated as unknown by default. A reviewer can use Policy to explicitly permit zero for omitted amounts under the applicable invoice convention.

The engine checks the available evidence for arithmetic consistency. The accounting policies define interpretation of the displayed amounts. Tax eligibility, rate selection, registration status and legal treatment require separate evidence.

## Duplicate evidence and review states

Exact detection compares SHA-256 file hashes. Business comparisons normalize vendor and invoice identifiers. Conflicting known tax IDs or currencies exclude a business candidate. A strong candidate requires matched vendor identity and invoice number, backed by matching date or currency and amount. Conflicting business values downgrade strong evidence to possible.

Near comparisons use RapidFuzz signals for vendor name, invoice identifier, document text and line-item text. A vendor match requires the same tax ID or at least 88/100 name similarity. Possible matches with a changed invoice identifier require at least 82/100 identifier similarity, same date, amount and currency, and strong item or document similarity. If an invoice identifier is absent, both document and item similarity must reach 92/100 alongside the corroborating business fields. The amount match tolerance is 0.01. Scores measure similarity rather than probability. The available comparison set is the current session.

| State | Transition |
| --- | --- |
| Awaiting validation | Opening validation routes to validation completed, needs review, or processing failed |
| Validation completed, needs review, processing failed | Start review |
| Under review | Save corrections and revalidate, mark ready, reject, or confirm a duplicate |
| Ready for approval | Explicitly approve, reject, or reopen |
| Approved, rejected, duplicate confirmed | Reopen under review and retain previous decisions in history |

A newly discovered duplicate can return a ready invoice to review. A retained approval is a historical action. A reopened invoice can be checked against newly arrived evidence. Existing review snapshots and corrections survive Processing Center reruns. Upload again to open a separate review based on a newer extraction.

## Audit and downloads

Each review record holds the original extraction as immutable serialized JSON, a current editable version and timestamped local reviewer events. The history includes field and line changes, validation before and after saved edits, notes, duplicate decisions, approval, rejection and override reasons. Manually added lines have no original source page. Without authentication the actor is displayed as **Local session reviewer**. The history is session-level and does not offer durable storage or tamper resistance.

Downloads include validation JSON and CSV, corrected invoice JSON with the original snapshot, corrected line items CSV, reviewed summary CSV, duplicate JSON, audit JSON and a batch ZIP. CSV strings are protected against spreadsheet formula prefixes. Filenames are sanitized and ZIP size is bounded. Removing an upload or clearing the session removes associated private review data.

## Benchmark

```powershell
uv run python scripts/evaluate_validation.py --mode validation --split development --output benchmark-output/validation-development
uv run python scripts/evaluate_validation.py --mode validation --split evaluation --output benchmark-output/validation-evaluation
$env:PADDLE_PDX_CACHE_HOME = "$PWD/.ocr-models"
uv run --extra ocr python scripts/evaluate_validation.py --mode end-to-end --split development --limit 10 --output benchmark-output/validation-e2e
```

Validation-only parses the independent displayed annotations into structured inputs. End-to-end reads the actual files with PDF extraction or local OCR and then validates. Both benchmark modes use the corpus's known gross-line and post-tax-discount conventions and its explicit convention for omitted additional charges. Ground truth determines expected financial findings, omissions and review labels after inference, and helps select a development subset with duplicate family coverage and corruption examples. Validation-only uses the existing reference text for duplicate evidence. End-to-end uses text extracted from the file.

Financial inconsistency is scored per invoice against annotated incorrect totals, while required-field omissions are scored per document and field. Duplicate metrics are per unordered pair within each split and include both members of each sampled family. Review routing expectations combine annotated validation errors and warnings with known duplicate membership. Correct-invoice pass rate uses invoices without expected review. These metrics use synthetic inputs and measure only the defect types represented in the corpus.

| Mode and split | Documents | Financial findings TP / FP / FN | Missing fields TP / FP / FN | Duplicate pairs TP / FP / FN | Review routing TP / FP / FN | Clean passing |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Validation-only development | 121 | 17 / 0 / 0 | 24 / 0 / 0 | 5 / 0 / 0 | 49 / 0 / 0 | 72/72 |
| Validation-only held-out evaluation | 79 | 7 / 0 / 0 | 18 / 0 / 0 | 3 / 0 / 0 | 29 / 0 / 0 | 50/50 |
| End-to-end development | 10 | 3 / 0 / 0 | 2 / 2 / 0 | 2 / 0 / 0 | 8 / 1 / 0 | 2/2 |

The end-to-end sample includes eight digital PDFs, one scanned PDF and one JPEG. It found both the exact-file pair and the near pair. The combined validation-only splits found four exact and four near pairs. End-to-end missing-field precision was 50%, with 100% recall. Review routing precision was 88.89%, with 100% recall. One of the two documents without expected review was routed for an additional finding. Sample sizes and synthetic variation limit generalization to production inputs.

