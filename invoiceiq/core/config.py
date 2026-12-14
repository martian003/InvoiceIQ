"""Phase 1 ingestion and application settings."""

from os import environ
from pathlib import Path

DEMO_DIR = Path(__file__).resolve().parents[2] / "data" / "demo"
MAX_FILE_BYTES = 20 * 1024**2
MAX_SESSION_BYTES = 80 * 1024**2
MAX_PDF_PAGES = 50
MAX_IMAGE_SIDE = 8000
MAX_IMAGE_PIXELS = 24_000_000
PREVIEW_SIDE = 1400

MAX_SESSION_DOCUMENTS = 100
MAX_BATCH_DOCUMENTS = 100


def hosted_demo() -> bool:
    """Select the low-resource, isolated deployment profile explicitly."""
    return environ.get("INVOICEIQ_HOSTED_DEMO", "").strip().lower() in {"1", "true"}


def session_limits() -> tuple[int, int]:
    """Return the accepted bytes and document count for the current profile."""
    return (
        (32 * 1024**2, 12)
        if hosted_demo()
        else (MAX_SESSION_BYTES, MAX_SESSION_DOCUMENTS)
    )
