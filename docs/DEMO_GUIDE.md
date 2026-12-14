# Portfolio demonstration

Use the supplied synthetic files only. Start with `uv sync --locked --extra ocr` and `uv run --extra ocr streamlit run app.py`. Use a fresh demo session with model weights already downloaded. Prepare the scanned result before recording or cut the real processing wait from the video; the local warm scan took about 40 seconds. Use **Initialize synthetic demo records** to populate ledger examples if useful, and identify it as structured seeding.

| Approximate time | Action and narration |
| --- | --- |
| 0:00–0:25 | Open **Overview**. “InvoiceIQ takes invoice documents from intake to a reviewed registry and financial report.” |
| 0:25–1:05 | Upload `doc-0142.pdf` (digital) and `doc-0005.pdf` (scanned), plus the synthetic challenge files below. Open **Processing Center**, select **Process all**, show digital and scanned classifications, and inspect a selected field and source highlight. |
| 1:05–1:45 | In **Review and Correction**, open the duplicate pair `doc-0004.pdf` and `doc-0197.pdf` and show the candidate evidence. Explain that a reviewer makes the decision. |
| 1:45–2:40 | Review `doc-0012.pdf`. Under the policy controls verify omitted additional charges, line-total mode and discount timing against the fixture. Under **Financial summary** correct **Current grand total** to the calculated verified value. Save, revalidate and show the resolved finding. |
| 2:40–3:35 | For an uncomplicated save/payment path use `doc-0142.pdf` (IQ-00142). Mark ready, confirm and approve, then save. Open vendor intelligence and record a synthetic partial payment where opening paid is established. With a verified zero opening, EUR 10.25 against EUR 1,851.74 leaves EUR 1,841.49. |
| 3:35–4:30 | Show the currency-selected **Expense Analytics** and run **Reports and Exports → Generate Excel Report**. Open the download and show the register, summary and a native chart. |

Files are in [data/demo/documents](../data/demo/documents). If OCR initialization fails, verify the local extra and cache and use the separately verified digital path for the rest of the walkthrough. If grand total reconciliation is unable, review the source and accounting convention before changing values. If report preview is empty, select saved registry scope and confirm the invoice is approved and within the dates.

For Excel capture, run `uv run python -m scripts.demo_report`, open [the generated workbook](../outputs/demo/invoiceiq-synthetic-report.xlsx) in desktop Excel, use the Executive Summary and Monthly Expenses tabs at about 90% zoom, and capture only the application window. Verify only synthetic values are visible before saving under `docs/screenshots/`. [Screenshot map](screenshots/README.md)

