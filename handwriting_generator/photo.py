"""Open whatever the user has: phone photos, scans, HEIC, or scanned PDFs."""

from __future__ import annotations

import io
from typing import Optional, Sequence, Tuple

from PIL import Image, ImageOps

from .errors import HandwritingError, UnreadableImage

MAX_PIXELS = 60_000_000
MAX_SIDE = 4200
_FORMATS = ("JPEG", "PNG", "WEBP", "TIFF", "BMP", "GIF", "HEIF")
_PDF_PAGES = 10
_PDF_DPI = 200

Crop = Optional[Sequence[float]]

try:  # iPhone photos dropped in from Finder arrive as HEIC
    from pillow_heif import register_heif_opener

    register_heif_opener()
except ImportError:  # pragma: no cover - only on platforms without a wheel
    _FORMATS = tuple(f for f in _FORMATS if f != "HEIF")


def open_photo(data: bytes, *, crop: Crop = None, turn: int = 0) -> Image.Image:
    """Decode an untrusted upload into an upright greyscale image.

    Phones store portrait photos sideways with an orientation flag, so that flag
    is applied first. ``turn`` (clockwise degrees) and ``crop`` (fractions of the
    upright image) then follow what the user did on screen.
    """
    if turn not in (0, 90, 180, 270):
        raise HandwritingError("Photos can only be turned in quarter turns.")
    im = _open_pdf(data) if data[:1024].lstrip().startswith(b"%PDF-") else _open_image(data)
    if turn:
        im = im.rotate(-turn, expand=True)
    if crop is not None:
        im = im.crop(_crop_box(crop, im.size))
    if max(im.size) > MAX_SIDE:
        im.thumbnail((MAX_SIDE, MAX_SIDE), Image.LANCZOS)
    return im


def preview(data: bytes, max_side: int = 1600) -> Tuple[bytes, int, int]:
    """An upright JPEG small enough to show on a phone, and its size."""
    im = open_photo(data)
    im.thumbnail((max_side, max_side), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=82)
    return buf.getvalue(), im.width, im.height


def can_read_text() -> bool:
    return False


def read_text(data: bytes, *, crop: Crop = None, turn: int = 0) -> str:
    return ""


def _open_image(data: bytes) -> Image.Image:
    try:
        with Image.open(io.BytesIO(data), formats=_FORMATS) as im:
            if im.width * im.height > MAX_PIXELS:
                raise UnreadableImage("That photo is too large. Use one under 60 megapixels.")
            if im.format in ("JPEG", "MPO"):  # iPhones write MPO, a JPEG with extras
                im.draft("L", (MAX_SIDE, MAX_SIDE))  # decode big JPEGs at reduced size
            im.load()
            im = ImageOps.exif_transpose(im)
            if im.mode in ("RGBA", "LA", "PA") or "transparency" in im.info:
                rgba = im.convert("RGBA")
                paper = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
                im = Image.alpha_composite(paper, rgba)
            return im.convert("L")
    except UnreadableImage:
        raise
    except Image.DecompressionBombError as exc:
        raise UnreadableImage("That photo is too large. Use one under 60 megapixels.") from exc
    except Exception as exc:  # decoders raise many types on malformed input
        raise UnreadableImage(
            "That file couldn't be opened as a photo. Use a JPEG, PNG, HEIC or PDF."
        ) from exc


def _open_pdf(data: bytes) -> Image.Image:
    """Stack a scanned PDF's pages into one tall image, in reading order."""
    try:
        import pypdfium2

        pdf = pypdfium2.PdfDocument(data)
        try:
            if not 1 <= len(pdf) <= _PDF_PAGES:
                raise UnreadableImage(f"Use a PDF with at most {_PDF_PAGES} pages.")
            pages = []
            for page in pdf:
                w, h = page.get_size()
                scale = min(_PDF_DPI / 72.0, 3000.0 / max(w, h, 1.0))
                pages.append(page.render(scale=scale, grayscale=True).to_pil().convert("L"))
        finally:
            pdf.close()
    except UnreadableImage:
        raise
    except Exception as exc:  # pdfium reports damage with its own error types
        raise UnreadableImage("That PDF couldn't be opened.") from exc
    sheet = Image.new("L", (max(p.width for p in pages), sum(p.height for p in pages)), 255)
    y = 0
    for p in pages:
        sheet.paste(p, (0, y))
        y += p.height
    return sheet


def _crop_box(crop: Sequence[float], size: Tuple[int, int]) -> Tuple[int, int, int, int]:
    try:
        left, top, right, bottom = (min(1.0, max(0.0, float(v))) for v in crop)
    except (TypeError, ValueError):
        raise HandwritingError("That crop doesn't make sense.") from None
    w, h = size
    box = (int(left * w), int(top * h), int(round(right * w)), int(round(bottom * h)))
    if box[2] - box[0] < 24 or box[3] - box[1] < 24:
        raise HandwritingError("That crop is too small to contain writing.")
    return box
