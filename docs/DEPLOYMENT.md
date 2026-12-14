# Deployment preparation

The phase delivers a local release candidate and an isolated synthetic hosting profile. Linux CI and Community Cloud deployment remain to be exercised. Local Windows uses Python 3.11; choose the same version for Linux testing and in the Community Cloud deployment settings.

Community Cloud runs on Linux and recognizes the root `uv.lock`. The existing `pyproject.toml` and lockfile are the single dependency definition. Use `app.py` as the entry point. There is no additional requirements or OS package manifest pending a measured Linux need. Verify platform wheels and the health check on the target before public access. [Dependency selection](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/app-dependencies) · [Python configuration](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/deploy)

## Profile

Set `INVOICEIQ_HOSTED_DEMO=1` in the environment. On Community Cloud, configure the top-level secret `INVOICEIQ_HOSTED_DEMO = "1"`. This enforces in-memory per-session registry storage even if local mode was configured, keeps the OCR toggle off initially, and permits up to 12 documents and 32 MiB accepted per session, with a maximum of eight documents and 24 pages per processing action. The Streamlit upload ceiling is 20 MiB per file. Use synthetic assets only. The session registry and results are temporary. [Streamlit secrets management](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/secrets-management)

## Digital and OCR checks

Run `uv sync --locked` and `uv run streamlit run app.py` for a digital-only smoke test. On a capable local host, `uv sync --locked --extra ocr` and `uv run --extra ocr streamlit run app.py` enable the optional PaddleOCR and PaddlePaddle CPU stack and OpenCV. Configure `PADDLE_PDX_CACHE_HOME` to a writable local directory if needed. Official weights load lazily on first use, with download access or pre-existing weights. Verify local native wheel compatibility and cache permissions before troubleshooting OCR inference. The Windows scan workload peaked near 998 MiB. First-download latency, Linux wheels, hosting memory and concurrent sessions remain unverified. [Measurements](PERFORMANCE.md)

## CI and publication

The [workflow](../.github/workflows/ci.yml) installs Python 3.11 and uv on Ubuntu, syncs the base lock, then runs Ruff and pytest without OCR model downloads. To run the real OCR smoke separately, sync the OCR extra, set `INVOICEIQ_REAL_OCR=1`, and run `uv run --extra ocr pytest tests/test_real_ocr.py` using local weights. [uv and GitHub Actions](https://docs.astral.sh/uv/guides/integration/github/)

Review candidate files before staging. Inspect `git status --short --untracked-files=all`, `git ls-files`, and `git remote -v`. After approved staging, inspect `git diff --cached --stat` and `git diff --cached --check`. Repository creation, commits, pushes and deployment require an explicit release decision. Obtain the owner's license decision before publishing with an open-source license.

