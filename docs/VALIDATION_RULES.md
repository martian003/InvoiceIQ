# Validation rules

[`validation.service`](../invoiceiq/validation/service.py) runs the following rules against observed fields and a declared [Policy](../invoiceiq/validation/models.py). Standard accounting comparisons use Decimal, quantize expected values to currency minor units with half-up rounding, and compare using the larger of the configured rounding tolerance (default 0.01) and half one minor unit. Omitted values stay unknown unless a verified policy permits treating the specific field as zero.

For financial comparisons, agreement means **passed / information**, disagreement means **failed / error** (critical for grand total), and missing operands mean **unable to evaluate / warning**. Precision overflow is unable/error. Optional omitted checks may be skipped or marked not applicable. Examples use fictional numbers and assume relevant fields and policy are available.

| Rule ID | Inputs and applicable cases | Check and illustrative passing / failing result |
| --- | --- | --- |
| `required_{field}` | Required keys plus policy-required customer, subtotal, tax, vendor tax ID and items, all invoice types | Present, unambiguous evidence passes; missing invoice ID fails. Amount/currency failures can be critical; other failures are errors. |
| `invoice_date_format`, `due_date_format` | Corresponding dates | Valid calendar date passes; impossible date fails/error; ambiguous or missing date is unable, with severity depending on evidence. |
| `future_invoice` | Invoice date, as-of date and future tolerance | Within tolerance emits no warning; beyond tolerance warns. |
| `date_order` | Invoice and due dates | Due date on/after invoice date passes; earlier due date fails/error; missing dates can be unable. |
| `payment_terms` | Recognized payment terms and both dates | Date matching the term emits no warning; an inconsistent term such as Net 30 with a materially shorter period warns. |
| `currency` | Policy accepted currencies and invoice code | EUR can pass; disallowed currency fails/error; missing/unclear code is unable/error. |
| `currency_reconciliation` | Mixed-currency conflict | No finding without the conflict; with the conflict, line finance, invoice finance and tax results are unable/error and their reconciliation rules are skipped. |
| `mixed_currency` | Explicit source money or item currencies and invoice currency | Same-currency values emit no conflict; conflicting explicit USD line and EUR invoice fail/critical. No exchange-rate inference. |
| `line_value` | Quantity, price, discount and rate fields when stated | Ordinary in-bounds values emit no failure; negative percentage or out-of-bounds rate fails/error, subject to credit handling. |
| `line_extension` | Quantity, price, printed extension | 2 × 50 agrees with 100; printed 110 fails. |
| `discount_amount` | Stated fixed and percentage discount plus applicable base | 10 on a 100 base at 10% agrees; stated 15 fails. Invoice discount uses configured net/gross basis. |
| `line_tax` | Net, rate, tax and pricing policy | Exclusive 100 at 10% gives 10; printed 15 fails. Inclusive 110 at 10% embeds 10. Unknown pricing can leave tax unevaluable. |
| `line_total` | Extension, discount, tax and total convention | 100 less 10 plus 9 gives gross 99; 109 fails under that convention. |
| `item_subtotal` | Complete item totals, line tax and inclusive/exclusive total convention | Net items 60+40 agree with subtotal 100; 110 fails. Incomplete sets stay unevaluable. |
| `sum_line_amounts` | Complete item totals and printed line sum | 60+40 agrees with 100; 90 fails. |
| `taxable_base` | Subtotal, discount timing, taxable charges and stated taxable value | 100 minus explicitly pre-tax discount 10 yields 90 before taxable charges; 100 fails under that convention. |
| `tax_rollup` | Complete line taxes and printed total tax | 4+6 agrees with 10; 13 fails when policy permits direct rollup. Taxable charges can prevent comparison. |
| `tax_components` | Stated tax components and total tax | CGST 9 + SGST 9 agrees with total 18; 20 fails. Component grouping avoids counting a GST summary again. |
| `tax_base_rate` | Explicit component/total rate, taxable base and tax | VAT at 20% on 100 agrees with 20; 25 fails. |
| `tax_exemption` | Recognized exempt invoice and stated total tax | Stated zero agrees; tax 5 fails. |
| `gstin_structure` | Applicable GST vendor/customer identifiers | A syntactically valid GSTIN passes; malformed value fails/error. Format does not establish registration or identity. |
| `grand_total` | Subtotal, tax, shipping, other charges and discount | 100+10+5+0−5 agrees with 110; 120 fails/critical. |
| `balance` | Printed grand total, paid and due | 110−20 agrees with 90; 100 fails. This check is distinct from the saved dated ledger. |
| `extraction_evidence` | Selected fields, ambiguity, confidence and evidence | Clear evidence emits no warning; ambiguous or weak evidence warns. |
| `incomplete_items` | Observed item rows and coverage evidence | Adequate item evidence emits no warning; incomplete coverage warns. |
| `partial_processing` | Extraction status | Completed processing emits no issue; partial/failed can be unable, with warning/critical severity respectively. |

## Duplicate candidates

[`validation.duplicates`](../invoiceiq/validation/duplicates.py) tests SHA-256 first. Business candidates require independent signals. Conflicting known tax IDs, currencies, or insufficient vendor similarity can reject pairs. Exact identifier and matching vendor plus date or consistent currency and amount can produce a strong candidate. Near matches use identifier similarity (82 or higher in the near-ID branch), date, amount, currency and item/text similarity. Different totals can produce a conflict rather than prevent all candidate detection. Thresholds in code are heuristic; differences in OCR text, layout and vendor identities can affect results. Only the review workflow records human confirmation or dismissal. Financial agreement neither authenticates source documents nor certifies legal tax compliance.

