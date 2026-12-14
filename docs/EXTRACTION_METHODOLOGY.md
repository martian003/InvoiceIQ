# Extraction methodology

Digital PDFs use native words and text geometry plus pdfplumber tables. Image-only PDF pages and PNG/JPEG files can use optional local PaddleOCR. Hybrid pages combine native text and OCR evidence when needed. Classification is page-level, driven by useful text, corruption indicators and image area. In multi-page files the service records each page's strategy, status and page number; extraction can continue after one page fails. Configured page limits may leave partial output.

Raster input is bounded. Profiles use grayscale/contrast, thresholding, filtering or sharpening where configured. Optional deskew and manual rotation compose affine transforms; document orientation can run in Paddle. Detected polygons are mapped back to the display frame. Semantic extraction uses label aliases, regex parsing, fuzzy labels, nearby positions and table structure. It preserves ambiguous alternatives and raw evidence. Wrapped descriptions, complex tables, unfamiliar layouts, poor scans and ambiguous dates or numbers can need manual correction.

| Measure | Meaning |
| --- | --- |
| Paddle recognition confidence | Model output attached to recognized text when available |
| Semantic score | Heuristic evidence ranking, with an OCR-confidence penalty where available |
| Measured extraction accuracy | Offline comparison against displayed synthetic labels |
| Validation result | Rule outcome based on observed fields, policy and Decimal calculations |

The evaluator fixes a sample by split and seed, compares exact normalized dates/identifiers, case-normalized text and money within 0.01, and pairs rows one-to-one before calculating item precision/recall and matched-field accuracy. The known and held-out layout strata have been exercised before. Duplicate families remain in one split. Annotation values are evaluation references and structured seed data, not inference input.

| Phase 7A sample | Documents | Header coverage | Item precision | Item recall | Matched item-field accuracy |
| --- | ---: | ---: | ---: | ---: | ---: |
| Development | 12 | 96.7% | 100% | 98.6% | 90.1% |
| Evaluation | 12 | 100% | 100% | 100% | 74.0% |
| Evaluation digital PDFs | 5 | 100% | 100% | 100% | 100% |
| Evaluation scanned PDFs | 3 | 100% | 100% | 100% | 41.1% |
| Evaluation image invoices | 4 | 100% | 100% | 100% | 90.9% |

Independent invoices were unavailable. [Complete stratified results](QA_REPORT.md#extraction-benchmark) · [Code and thresholds](TECHNICAL_GUIDE.md) · [Benchmark conventions](benchmark.md)

