# InvoiceIQ development instructions

- Use the existing uv-managed Python 3.11 environment. Use `uv add` and `uv add --dev` for dependencies and keep the lockfile in sync. Keep scope to the requested phase.
- Keep business logic, document ingestion and future inference independent of Streamlit. Use Pydantic for domain records and Decimal for money. Preserve missing values and keep raw extracted values separate from normalized fields.
- Report extraction confidence and quality metrics only when supported by actual evidence. Keep synthetic labels offline and use duplicate-family split isolation for evaluation.
- Validate files by content, enforce resource limits and keep previews bounded. Treat uploaded documents as untrusted. Avoid persistent storage, external transmission and sensitive logs unless explicitly authorized.
- Use synthetic examples for demos. Keep private documents, credentials, caches and virtual environments out of version control.
- Add type hints and docstrings to public interfaces and provide meaningful errors. Keep modules focused and add architecture only as features need it.
- Run `uv run pytest` and `uv run ruff check .` before handing off changes. Use temporary small datasets in tests. Verify the user-facing entry point when changing the application.
- Preserve the existing Phase 1 CLI and annotation contract when possible. Document schema changes and update corresponding tests when a change is necessary.

