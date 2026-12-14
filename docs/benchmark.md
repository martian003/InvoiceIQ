# Benchmark conventions

## Invoice values

All vendors, customers, addresses and tax IDs are synthetic. Dates fall in a fixed 2024–2025 window. The pricing rules model document diversity and arithmetic reconciliation for INR, USD, EUR and GBP.

- Amounts use Decimal with two decimal places and half-up rounding. Tax rates are percentages.
- Calculate the line's discounted price from quantity multiplied by unit price, less its line discount. For tax-exclusive pricing that amount is the tax base. For inclusive pricing divide by one plus the combined tax rate and round to derive the base.
- Round line tax from the exclusive base or take the difference between the inclusive price and the rounded base. When splitting GST, allocate the rounding remainder to the final component. Line totals include tax and exclude shipping and invoice-level discount.
- Subtotal is the sum of the tax-exclusive line bases. Grand total is subtotal plus line taxes plus shipping, less invoice-level discount. The benchmark treats shipping as untaxed and the invoice-level discount as a post-tax adjustment.
- The invoice's stated currency applies to all monetary fields. Tax-exempt records and synthetic USD examples carry zero tax. GST and VAT rates are illustrative and tax identifiers use a fictional DEMO prefix.

## Labels and evaluation

`intended` captures the original invoice. `displayed` captures the normalized values used by the renderer. Null represents an absent value. The `missing_fields` array flags deliberate omissions. `corruptions` holds original and changed values for deliberate monetary inconsistencies. `image_degradations` records each scan operation and its parameter. `expected_validation` provides target outcomes for later evaluation.

Exact duplicates share file bytes. Near duplicates retain the original identifiers and change the displayed grand total. All members of a duplicate family share a stable family ID and split. Outline and Folio are reserved for unseen-template evaluation. The other layouts contribute both development and familiar-template evaluation examples. Dataset generation and labels are offline evaluation assets. Extraction must receive only the target document and appropriate inference configuration.



## Extraction evaluation

Schema version 2 records every visible text draw operation as a page reference, in descending baseline order and then left-to-right within a row. This reference comes from the rendered invoice inputs before PDF text extraction, rasterization or image degradation. Exact copies inherit the source reference, and near duplicates record the changed displayed value. Old labels and records without a complete verified reference report unavailable CER and WER.

The evaluator uses a seeded sample from one split. With a limit it selects available formats first and then samples across degradation and format groups. The prediction path receives only document bytes and extraction settings. Reference labels and degradation metadata are used by the evaluator for scoring and grouping.

Scoring applies Unicode NFKC and collapses whitespace. It retains case and punctuation. Character and word edits use Levenshtein distance, divided by the corresponding reference character or word count. Aggregate CER and WER sum edit counts and reference lengths across documents. Reading-order differences can increase both rates. A failed or missing page contributes an empty hypothesis when a complete reference exists.

Document classification is scored against the generated format. Routing is scored page by page. Native and OCR page success require text from the expected method. A completed page alone does not establish the accuracy of its text. Failed document rate counts failed documents, and partially processed documents are counted separately. End-to-end duration includes validation, classification and extraction. Page timing covers page extraction, and the first OCR call can include model initialization. Development and evaluation reports should use separate output directories.


## Measured Phase 2 runs

Both runs used the development split of the 200-document benchmark with seed 42. The mixed run deliberately sampled more raster documents and scan degradations. The held-out evaluation split was left available for a later fixed-configuration evaluation.

| Run | Documents | Pages | Correct classification | Expected-method text success | CER | WER | Mean time per page | Mean time per document |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Mixed formats | 16 | 18 | 16/16 | 18/18 | 5.08% | 8.98% | 30.18 s | 33.97 s |
| Native PDF only | 12 | 14 | 12/12 | 14/14 | 1.99% | 2.06% | 0.12 s | 0.15 s |

Both runs completed every document. The mixed run produced native text on both expected native pages and OCR text on all 16 expected OCR pages. OCR pages averaged 33.94 seconds end-to-end at the page level on this host. The mixed sample classified and routed all pages as expected, including image-only multi-page scans. Hybrid routing was verified separately by automated tests because the Phase 1 benchmark does not generate hybrid PDFs.

These are development measurements on synthetic documents and include machine-specific CPU timing. The standard profile's single skew sample measured 50.43% CER. Table and column reading order contributes to reported error rates. The detailed JSON and CSV files include each format and observed degradation group.

A separate rerun of that skewed development sample enabled the existing deskew option. It estimated a −2.88° correction and lowered CER to 0.32% and WER to 2.65%. This is a single-document comparison. The aggregate runs above retain the default settings.
