# User guide

1. Start with `uv sync --locked` and `uv run streamlit run app.py`. Default **demo** storage lasts for the session. For persistent storage set `INVOICEIQ_STORAGE=local`, optionally set `INVOICEIQ_DB_PATH`, and run `uv run python scripts/registry.py init`. Windows uses PowerShell `$env:` assignments; Linux uses `export`. [Setup](DEPLOYMENT.md)
2. Choose **Load synthetic demo documents** in **Overview** or upload PDF, PNG, JPG or JPEG from **Document Upload**. **Initialize synthetic demo records** populates the separate saved registry from structured examples.
3. Open **Processing Center**. Use **Process all** or **Process selected**. **Advanced extraction settings** controls OCR, rotation, deskew, page limit and DPI. Install the OCR extra for scanned files. Under **Inspect extraction**, select the page and a field to highlight its source. Inspect raw text and detected tables when a value looks wrong.
4. Open **Review and Correction**, choose **Invoice to review**, and select **Start review**. Inspect **Validation** and **Duplicate candidates**. For a match, confirm the decision with a reason; dismiss a candidate only after comparing the source evidence. Under **Fields** choose the relevant **Field section**, edit the current value or review line items, then select **Save changes** and **Re-run validation**.
5. Select **Mark ready**, open **Review decisions**, check **Confirm the selected decision**, and choose **Approve reviewed data**. Open **Save to Invoice Registry** and select **Save invoice to registry**. Local original retention is optional. Approval alone records no payment.
6. Use **Invoice Registry → Saved invoices** and filter by vendor, currency, status or text. Select an invoice and inspect its payment tab. Set a verified opening paid amount only when the baseline is known; enter amount, payment date and other available details, confirm the ledger change as prompted, and choose **Record payment**. Use **Vendor intelligence** for profiles and history.
7. Open **Expense Analytics** and set the cutoff and currency. Charts and detail tables distinguish invoiced amounts and cash. Use **Reports and Exports**, choose one scope and preset, preview, then select **Generate Excel Report**. Download the workbook or selected CSV, JSON and ZIP files. Existing document exports are grouped separately.
8. Local backups are under **Invoice Registry → Workspace setup and backups → Prepare SQLite backup**. Store the exported database privately. Verify restore in a separate local path. Demo storage has no backup download.

| Symptom | Check |
| --- | --- |
| Upload rejected | Confirm the extension matches the bytes and the file is readable, unencrypted and within limits. |
| Scanned page has no text | Confirm **Enable OCR**, install with `uv sync --locked --extra ocr`, then start using `uv run --extra ocr streamlit run app.py`. Check the weights and retry. Digital extraction remains available. |
| Ready or approval unavailable | Save or discard the draft, resolve open duplicate candidates and inspect blocking rules. An allowed override requires explicit confirmation and a reason. |
| Invoice missing in report | Check source, date, archive, review and currency filters. Default financial reports select approved records and exclude confirmed duplicates. |
| Unknown payment balance | Verify the opening paid figure. Missing evidence is not treated as zero. |

