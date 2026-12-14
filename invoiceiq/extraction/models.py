"""JSON contracts for page classification and source-grounded extraction."""

import re
import unicodedata
from enum import StrEnum

from pydantic import BaseModel, Field

from invoiceiq.core.models import DocumentMetadata


class DocumentType(StrEnum):
    """Classification based on visible document content."""

    DIGITAL = "digital_pdf"
    SCANNED = "scanned_pdf"
    HYBRID = "hybrid_pdf"
    PNG = "png"
    JPEG = "jpeg"
    INVALID = "invalid"


class PageType(StrEnum):
    """Classification of an individual page."""

    DIGITAL = "digital"
    SCANNED = "scanned"
    HYBRID = "hybrid"
    IMAGE = "image"
    EMPTY = "empty"
    UNKNOWN = "unknown"


class Method(StrEnum):
    """Extraction strategy and element provenance."""

    DIGITAL = "digital"
    OCR = "ocr"
    HYBRID = "hybrid"
    NONE = "none"


class Status(StrEnum):
    """Processing lifecycle and terminal outcomes."""

    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    PARTIAL = "partial"
    FAILED = "failed"


class Issue(BaseModel):
    """Safe diagnostic with a machine-readable identifier."""

    code: str
    message: str
    page: int | None = None


class Box(BaseModel):
    """Axis-aligned bounds in original display coordinates."""

    left: float
    top: float
    right: float
    bottom: float

    @property
    def height(self) -> float:
        """Return the vertical span."""
        return self.bottom - self.top

    @property
    def area(self) -> float:
        """Return the enclosed area."""
        return max(0, self.right - self.left) * max(0, self.height)

    def intersection(self, other: "Box") -> float:
        """Return shared area."""
        return max(0, min(self.right, other.right) - max(self.left, other.left)) * max(
            0, min(self.bottom, other.bottom) - max(self.top, other.top)
        )

    @classmethod
    def enclosing(cls, boxes: list["Box"]) -> "Box":
        """Enclose a non-empty collection of bounds."""
        return cls(
            left=min(box.left for box in boxes),
            top=min(box.top for box in boxes),
            right=max(box.right for box in boxes),
            bottom=max(box.bottom for box in boxes),
        )


class Confidence(BaseModel):
    """Backend-reported probabilities where the backend supplies them."""

    recognition: float | None = Field(default=None, ge=0, le=1)
    detection: float | None = Field(default=None, ge=0, le=1)


def normalize_text(value: str) -> str:
    """Normalize Unicode and horizontal whitespace, preserving line boundaries."""
    lines = unicodedata.normalize("NFKC", value).splitlines()
    return "\n".join(re.sub(r"[^\S\n]+", " ", line).strip() for line in lines).strip()


class Element(BaseModel):
    """Source coordinates and extraction method for a page element."""

    page: int
    method: Method
    box: Box | None = None


class Text(Element):
    """Source text and its normalized form."""

    raw_text: str
    normalized_text: str
    confidence: Confidence | None = None
    font_names: list[str] = Field(default_factory=list)
    font_sizes: list[float] = Field(default_factory=list)


class Word(Text):
    """Individual token emitted by a digital backend."""


class Line(Text):
    """Detected line with optional ordered source polygon and words."""

    order: int = 0
    orientation_degrees: int | None = None
    polygon: list[tuple[float, float]] | None = None
    words: list[Word] = Field(default_factory=list)


class Block(Text):
    """Spatial group of related lines."""

    kind: str
    order: int
    lines: list[Line]


class Cell(Text):
    """One table cell. A missing cell is represented by null in its row."""

    column: int


class Row(Element):
    """A row whose cell positions preserve table columns."""

    cells: list[Cell | None]


class Table(Element):
    """Detected or inferred candidate table."""

    strategy: str
    rows: list[Row]


class PageClassification(BaseModel):
    """Measured evidence used to route a page."""

    number: int
    type: PageType
    strategy: Method
    reason: str
    width: float
    height: float
    unit: str
    rotation: int = 0
    meaningful_chars: int = 0
    text_chars: int = 0
    text_coverage: float = 0
    image_coverage: float = 0
    text_blocks: int = 0
    warnings: list[Issue] = Field(default_factory=list)


class Classification(BaseModel):
    """Document type and routing evidence for its pages."""

    type: DocumentType
    pages: list[PageClassification] = Field(default_factory=list)
    errors: list[Issue] = Field(default_factory=list)


class Settings(BaseModel, frozen=True):
    """Hashable settings included in the extraction cache key."""

    profile: str = Field(
        default="standard",
        pattern="^(original|standard|low_resolution|low_contrast|noisy)$",
    )
    dpi: int = Field(default=220, ge=100, le=300)
    rotation: int = Field(default=0, ge=0, le=270, multiple_of=90)
    deskew: bool = False
    auto_orient: bool = True
    ocr_enabled: bool = True
    max_pages: int = Field(default=50, ge=1, le=50)
    max_raster_side: int = Field(default=3000, ge=600, le=3500)


DEFAULT_SETTINGS = Settings()


class PageResult(BaseModel):
    """Extracted elements, diagnostics and timings for one page."""

    classification: PageClassification
    status: Status
    blocks: list[Block] = Field(default_factory=list)
    tables: list[Table] = Field(default_factory=list)
    raw_text: str = ""
    normalized_text: str = ""
    warnings: list[Issue] = Field(default_factory=list)
    errors: list[Issue] = Field(default_factory=list)
    transforms: list[str] = Field(default_factory=list)
    source_to_ocr: list[list[float]] | None = None
    duration_seconds: float = 0
    ocr_seconds: float | None = None


class Statistics(BaseModel):
    """Measured processing duration and page counts."""

    duration_seconds: float
    pages_processed: int
    pages_requiring_ocr: int


class DocumentResult(BaseModel):
    """Serializable extraction result without uploaded file bytes."""

    metadata: DocumentMetadata | None = None
    classification: Classification
    settings: Settings
    status: Status
    pages: list[PageResult] = Field(default_factory=list)
    statistics: Statistics
    errors: list[Issue] = Field(default_factory=list)

    @property
    def raw_text(self) -> str:
        """Join page text with a form feed separator."""
        return "\n\f\n".join(page.raw_text for page in self.pages)
