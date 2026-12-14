"""Bounded raster preparation with reversible source geometry."""

from dataclasses import dataclass, field
from io import BytesIO
from math import sqrt

import numpy as np
import pymupdf
from numpy.typing import NDArray
from PIL import Image, ImageFilter, ImageOps

from invoiceiq.extraction.models import Settings


class RasterError(ValueError):
    """A raster operation failed safely."""


@dataclass
class Raster:
    """Prepared image and affine transform from original display coordinates."""

    image: Image.Image
    transform: NDArray = field(default_factory=lambda: np.eye(3))
    steps: list[str] = field(default_factory=list)


def load_image(content: bytes) -> Image.Image:
    """Decode an already validated image in its displayed EXIF orientation."""
    try:
        with Image.open(BytesIO(content), formats=["PNG", "JPEG"]) as source:
            if max(source.size) > 8000 or source.width * source.height > 24_000_000:
                raise RasterError("Image exceeds the raster decode limit.")
            oriented = ImageOps.exif_transpose(source)
            if oriented.mode in {"RGBA", "LA", "P"}:
                rgba = oriented.convert("RGBA")
                white = Image.new("RGB", rgba.size, "white")
                white.paste(rgba, mask=rgba.getchannel("A"))
                return white
            return oriented.convert("RGB")
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        raise RasterError("Unable to decode a supported image.") from exc


def render_pdf_raster(page: pymupdf.Page, settings: Settings) -> Raster:
    """Render one page, up to the requested DPI and the configured bounds."""
    width, height = page.rect.width, page.rect.height
    scale = min(
        settings.dpi / 72,
        settings.max_raster_side / max(width, height),
        sqrt(7_000_000 / (width * height)),
    )
    pixmap = page.get_pixmap(
        matrix=pymupdf.Matrix(scale, scale),
        alpha=False,
        annots=False,
        colorspace=pymupdf.csRGB,
    )
    image = Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)
    return Raster(
        image, np.diag([scale, scale, 1]), [f"PDF raster at {72 * scale:.0f} DPI"]
    )


def _cv2():
    try:
        import cv2
    except (ImportError, OSError) as exc:
        raise RasterError("This operation needs OpenCV from the OCR extra.") from exc
    return cv2


def rotation_geometry(
    width: int, height: int, angle: float
) -> tuple[NDArray, tuple[int, int]]:
    """Compute the affine used by OpenCV and PaddleX for expanded rotation."""
    cv2 = _cv2()
    aff = cv2.getRotationMatrix2D((width / 2, height / 2), angle, 1)
    cosine, sine = abs(aff[0, 0]), abs(aff[0, 1])
    size = (int(height * sine + width * cosine), int(height * cosine + width * sine))
    aff[0, 2] += (size[0] - width) / 2
    aff[1, 2] += (size[1] - height) / 2
    return np.vstack((aff, [0, 0, 1])), size


def _rotate(raster: Raster, angle: float, label: str) -> None:
    cv2 = _cv2()
    affine, size = rotation_geometry(*raster.image.size, angle)
    image = cv2.warpAffine(
        np.asarray(raster.image),
        affine[:2],
        size,
        flags=cv2.INTER_CUBIC,
        borderValue=(255, 255, 255),
    )
    raster.image = Image.fromarray(image)
    raster.transform = affine @ raster.transform
    raster.steps.append(f"{label}: {angle:g} degrees")


def _skew_angle(image: Image.Image) -> float:
    cv2 = _cv2()
    gray = np.asarray(image.convert("L"))
    edges = cv2.Canny(gray, 60, 180)
    segments = cv2.HoughLinesP(
        edges,
        1,
        np.pi / 1800,
        threshold=50,
        minLineLength=max(35, image.width // 10),
        maxLineGap=10,
    )
    if segments is None:
        return 0
    lines = segments[:, 0, :]
    angles = np.degrees(
        np.arctan2(lines[:, 3] - lines[:, 1], lines[:, 2] - lines[:, 0])
    )
    angles = ((angles + 90) % 180) - 90
    angles = angles[(abs(angles) <= 9)]
    return round(float(np.median(angles)), 2) if len(angles) >= 3 else 0


def grayscale_threshold(image: Image.Image, *, adaptive: bool) -> Image.Image:
    """Threshold with a local adaptive or global Otsu rule."""
    cv2 = _cv2()
    gray = np.asarray(image.convert("L"))
    if min(gray.shape) < 3:
        raise RasterError("The image is too small for thresholding.")
    if adaptive:
        pixels = cv2.adaptiveThreshold(
            gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 25, 13
        )
    else:
        _, pixels = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)
    return Image.fromarray(pixels)


def prepare_raster(source: Raster, settings: Settings) -> Raster:
    """Prepare a copy with profile-specific operations and an affine history."""
    raster = Raster(source.image, source.transform.copy(), source.steps.copy())
    width, height = raster.image.size
    candidate_scale = 1.6 if settings.profile == "low_resolution" else 1
    # Reserve room for optional deskewing, which expands the canvas.
    side_limit = settings.max_raster_side * (0.85 if settings.deskew else 1)
    scale = min(
        candidate_scale,
        side_limit / max(width, height),
        sqrt(7_000_000 / (width * height)),
    )
    if abs(scale - 1) > 0.001:
        size = (max(1, round(width * scale)), max(1, round(height * scale)))
        raster.image = raster.image.resize(size, Image.Resampling.LANCZOS)
        raster.transform = (
            np.diag([size[0] / width, size[1] / height, 1]) @ raster.transform
        )
        raster.steps.append(f"Resize to {size[0]} × {size[1]} pixels")
    if settings.rotation:
        _rotate(raster, settings.rotation, "Manual rotation")
    if settings.deskew:
        angle = _skew_angle(raster.image)
        if abs(angle) >= 0.35:
            _rotate(raster, angle, "Deskew")
    profile = settings.profile
    if profile != "original":
        raster.image = ImageOps.autocontrast(raster.image.convert("L"), cutoff=0.5)
        raster.steps.append("Grayscale and contrast normalization")
    if profile in {"standard", "low_resolution"}:
        raster.image = raster.image.filter(
            ImageFilter.UnsharpMask(radius=1, percent=65, threshold=4)
        )
        raster.steps.append("Mild sharpening")
    if profile == "noisy":
        raster.image = raster.image.filter(ImageFilter.MedianFilter(size=3))
        raster.image = grayscale_threshold(raster.image, adaptive=False)
        raster.steps.extend(["Median noise reduction", "Otsu threshold"])
    if profile == "low_contrast":
        raster.image = grayscale_threshold(raster.image, adaptive=True)
        # Replace one pixel of the derived image at the boundary without shifting coordinates.
        if min(raster.image.size) > 4:
            raster.image.paste(255, (0, 0, raster.image.width, 1))
            raster.image.paste(
                255,
                (0, raster.image.height - 1, raster.image.width, raster.image.height),
            )
            raster.image.paste(255, (0, 0, 1, raster.image.height))
            raster.image.paste(
                255,
                (raster.image.width - 1, 0, raster.image.width, raster.image.height),
            )
        raster.steps.extend(["Adaptive threshold", "One-pixel border cleanup"])
    return raster


def map_polygon(
    polygon: list, transform: NDArray, width: float, height: float
) -> list[tuple[float, float]]:
    """Map prepared coordinates back to clipped original display coordinates."""
    matrix = np.linalg.inv(transform)
    points = [matrix @ [float(x), float(y), 1] for x, y in polygon]
    return [
        (float(np.clip(x, 0, width)), float(np.clip(y, 0, height)))
        for x, y, _ in points
    ]
