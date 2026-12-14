# Phase 2 extraction

## Local OCR setup

The base installation processes selectable text in digital PDFs. The optional OCR extra adds PaddleOCR 3.3.3, PaddlePaddle CPU 3.2.2 and the PaddleX-compatible OpenCV distribution. This combination was verified on Windows x86-64 with Python 3.11.15, NumPy 2.4.6, PaddleX 3.3.13 and OpenCV Contrib 4.10.0.84. PaddleX checks for `opencv-contrib-python` by package name, so use that distribution alone in this environment.

```powershell
uv sync --locked --extra ocr
$env:PADDLE_PDX_CACHE_HOME = "$PWD/.ocr-models"
uv run --extra ocr streamlit run app.py
```

The first requested OCR page initializes the engine and downloads missing official model files. The three downloaded model directories occupied about 19 MiB on the verified machine. Allow additional disk space for uv wheels, installed libraries and temporary downloads. First use requires access to a supported PaddleX model host. For a local cache already populated, set `PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK=True` to skip model host probing. The app never uploads invoice content for inference.

The CPU engine calls PaddleOCR 3.x `predict` with `PP-OCRv5_mobile_det`, `en_PP-OCRv5_mobile_rec` and optional `PP-LCNet_x1_0_doc_ori`. It uses four CPU threads, a 1600-pixel detection side limit and disables MKL-DNN, unwarping and per-line orientation. Model initialization and prediction are serialized. Changing the setting from disabled to enabled for document orientation can require reinitializing the engine with the orientation model.

## Processing Center

1. Add documents in Document Upload and open Processing Center. The queue classifies accepted file contents and shows each document's planned extraction methods.
2. Select documents and choose **Process selected** or **Process all**. Settings include OCR on/off, raster DPI, image preprocessing, manual counterclockwise rotation, auto orientation, slight deskew and a page limit. **Retry failed or partial** reruns affected documents with the current settings.
3. Choose a processed document and page. Inspect the original preview, color-coded source regions and optional prepared OCR image. The preview of the OCR input shows preprocessing before Paddle orientation. Low-confidence highlighting uses recognition scores supplied by the backend.
4. Download the selected result as TXT or JSON, download its page table candidates as CSV, or generate a batch ZIP. CSV cells with formula prefixes are escaped. The JSON export retains the original text.

Processing outputs and the hash/settings cache belong to the active session. Removing an upload removes its result, and clearing the session removes private extraction state. A shared OCR engine holds model weights. Pages run sequentially and partial results survive page failures.

## Classification and extraction

- **Classification** measures usable character count, word count, broken characters, text block coverage and raster coverage. Coverage estimates use a coarse occupancy grid that counts overlaps once. A full-page scan with a short selectable footer is routed to OCR. Sparse usable native text on a page with little raster artwork can still be extracted.
- **Digital** pages use PyMuPDF native text, structured line spans, words and available fonts. pdfplumber separately checks ruled and whitespace-aligned table regions. Its cell text does not feed back into the page text stream.
- **OCR** pages use RGB or grayscale raster preparation, local text detection and English recognition. Punctuation, low contrast, dense tables, handwriting, very small print and languages beyond the English model can reduce quality.
- **Hybrid** documents route each page independently. Same-page hybrid extraction prefers native text where the OCR region substantially overlaps it. An unusable text layer, vector-only content or raster dominance can trigger OCR even when there are selectable characters.
- **Layout** uses approximate top-to-bottom and left-to-right row grouping. Nearby rows become blocks. Candidate headers and footers are based on location. Scanned tables require repeated row fragments and alignment evidence. Multi-column reading order, nested tables, merged cells and image-heavy layouts can remain ambiguous. Candidate tables are geometric observations.

## Preprocessing profiles

| Profile | Operations |
| --- | --- |
| Original | Preserve pixel values apart from display conversion or size limits |
| Standard | Grayscale, contrast normalization, mild sharpening |
| Low resolution | Bounded upscaling plus standard enhancement |
| Low contrast | Grayscale, contrast normalization, adaptive threshold and one-pixel border cleanup |
| Noisy scan | Grayscale, contrast normalization, median filtering and Otsu threshold |

Manual rotation and slight deskew are optional across profiles. Thresholding can remove faint marks, so standard enhancement is the default. The original upload remains available.

## Models and coordinates

The JSON contracts in `invoiceiq/extraction/models.py` include document and page classification, status, statistics, diagnostics, blocks, lines, words, tables, rows, cells, and source attribution. Native text has no OCR confidence. Recognition confidence comes from PaddleOCR. The selected API does not report matched detection confidence, so that field remains null. Text lines retain raw and normalized forms, and unsupported geometry remains null.

Coordinates use the top-left of the displayed page, increasing rightward and downward. PDF pages use points after page rotation. PNG and JPEG use pixels after EXIF orientation. Bounding boxes contain left, top, right and bottom. OCR polygons map back to those same source units using the inverse of the recorded source-to-OCR affine. It accounts for PDF raster scale, resize, manual rotation, deskew and Paddle document orientation. Digital and OCR overlays can use the same original-page preview. pdfplumber table boundaries are approximate on PDFs with nonstandard page boxes or rotation.

## Resource and deployment considerations

Uploads keep the Phase 1 validation limits. OCR rasterization defaults to 220 DPI, with a 300 DPI setting ceiling, a 3,000-pixel side limit and approximately seven megapixels before optional deskew. The session cache retains up to 12 compatible successful results by content hash and settings. The UI allows up to 100 documents in one batch and constructs ZIP downloads on demand.

Digital-only operation keeps model download and CPU inference optional. Streamlit Community Cloud's resource constraints may favor digital-only operation or a separate deployment with dedicated memory and CPU for OCR. CPU inference is substantially slower than native extraction. The local app is designed for trusted use of the interface, with parser isolation and process-level quotas left for a public deployment.

## Verification commands

```powershell
uv run pytest
uv run ruff check .
$env:INVOICEIQ_REAL_OCR = "1"
uv run --extra ocr pytest -s tests/test_real_ocr.py
Remove-Item Env:INVOICEIQ_REAL_OCR
```

