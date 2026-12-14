# Security and privacy

InvoiceIQ is a local invoice workflow and synthetic demonstration application. It has no financial-system certification, tax certification or professional penetration-test attestation.

- **Intake.** Content checks pair PDF signatures and parser checks or Pillow image verification with supported extensions. PDFs must be readable and unencrypted, at most 50 pages. Files are capped at 20 MiB. Images are single frame and limited to 8,000 pixels per side and 24 million pixels. File names are stripped of paths and sanitized before display or archive use. Raster previews are bounded and source annotations are disabled for PDF rendering.
- **Resources.** Local intake caps accepted files at 100 documents and 80 MiB per session. Hosted demo limits are stricter. Preview and extraction caches are bounded and session-owned. Invoice processing is local; OCR can fetch public model weights. The SQLite backup uses a temporary directory and closes the destination connection before cleanup.
- **Storage.** Demo has per-session in-memory SQLite and cannot download a database backup. Explicit local mode stores invoice records and review history. Original bytes require an additional local retention choice. Local backups can contain private originals and identifiers. SQLite queries are constructed using bound SQLAlchemy values; schema constraints and transactions protect consistency.
- **Exports.** CSV escapes formula-like external strings while preserving numeric values. XLSX user text is written as strings. ZIP names are sanitized and package sizes bounded. Professional reports exclude known sensitive fields by default; original documents and raw OCR text require opting in. Vendor names and invoice identifiers may remain. Other export categories can contain the underlying record; inspect them before sharing.
- **Hosting.** Use the hosted demo only with synthetic data. Private multi-user operations need authentication, authorization, parser isolation, rate controls and retention policies. File validation and session state alone are insufficient production security boundaries. Removing an upload invalidates active report artifacts but cannot revoke files already downloaded.

[Deployment](DEPLOYMENT.md) · [QA scope and dependency audit](QA_REPORT.md)

