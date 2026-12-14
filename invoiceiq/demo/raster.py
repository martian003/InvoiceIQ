"""Rasterize documents and apply reproducible scan degradations."""

from io import BytesIO
from random import Random

import pymupdf
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter


def _degrade(image: Image.Image, change: dict, rng: Random) -> Image.Image:
    value = change["value"]
    match change["name"]:
        case "rotation" | "skew":
            return image.rotate(
                value, resample=Image.Resampling.BICUBIC, expand=True, fillcolor="white"
            )
        case "blur":
            return image.filter(ImageFilter.GaussianBlur(value))
        case "low_resolution":
            return image.resize(
                tuple(round(side * value) for side in image.size),
                Image.Resampling.LANCZOS,
            )
        case "jpeg_compression":
            buffer = BytesIO()
            image.save(buffer, "JPEG", quality=value)
            buffer.seek(0)
            with Image.open(buffer) as encoded:
                return encoded.convert("RGB")
        case "uneven_brightness":
            mask = (
                Image.linear_gradient("L")
                .resize(image.size)
                .point(lambda pixel: pixel * value / 255)
            )
            return Image.composite(
                ImageEnhance.Brightness(image).enhance(0.55), image, mask
            )
        case "reduced_contrast":
            return ImageEnhance.Contrast(image).enhance(value)
        case "background_noise":
            draw = ImageDraw.Draw(image)
            for _ in range(int(image.width * image.height * value)):
                x, y = rng.randrange(image.width), rng.randrange(image.height)
                tone = rng.randrange(186, 253)
                draw.point((x, y), fill=(tone, tone, tone))
    return image


DEGRADATIONS = (
    ("rotation", 90),
    ("skew", 3),
    ("blur", 1.25),
    ("low_resolution", 0.52),
    ("jpeg_compression", 24),
    ("uneven_brightness", 135),
    ("reduced_contrast", 0.55),
    ("background_noise", 0.005),
)


def encode_document(
    pdf: bytes, kind: str, changes: list[dict], rng: Random
) -> tuple[bytes, int]:
    """Encode the requested format, using only image objects for scanned PDFs."""
    with pymupdf.open(stream=pdf, filetype="pdf") as source, pymupdf.open() as scan:
        if kind == "digital_pdf":
            return pdf, source.page_count
        for page in source:
            pixmap = page.get_pixmap(dpi=120, alpha=False)
            image = Image.frombytes(
                "RGB", (pixmap.width, pixmap.height), pixmap.samples
            )
            for change in changes:
                image = _degrade(image, change, rng)
            buffer = BytesIO()
            if kind == "png":
                image.save(buffer, "PNG", optimize=True)
                return buffer.getvalue(), 1
            image.save(
                buffer, "JPEG", quality=80 if kind == "jpeg" else 72, optimize=True
            )
            if kind == "jpeg":
                return buffer.getvalue(), 1
            target = scan.new_page(width=image.width * 0.6, height=image.height * 0.6)
            target.insert_image(target.rect, stream=buffer.getvalue())
        # Suppress file IDs and timestamps so repeated generation yields identical bytes.
        return scan.tobytes(garbage=4, deflate=True, no_new_id=True), source.page_count
