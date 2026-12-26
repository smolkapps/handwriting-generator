"""Open whatever the user has: phone photos, scans, HEIC, or scanned PDFs."""

from __future__ import annotations

import cmath
import importlib.util
import io
import sys
from typing import List, Optional, Sequence, Tuple

import numpy as np
from PIL import Image, ImageOps

from .errors import HandwritingError, ReaderBusy, UnreadableImage

MAX_PIXELS = 60_000_000
_TOO_LARGE = "That photo has too many pixels to open. Use the camera's normal setting, or a smaller copy."
MAX_SIDE = 4200
_FORMATS = ("JPEG", "PNG", "WEBP", "TIFF", "BMP", "GIF", "HEIF")
_PDF_PAGES = 10
_PDF_DPI = 200

Crop = Optional[Sequence[float]]
# A piece of text and three corners of its box, as the writing runs: top left, top right,
# bottom left. Each is right + up * 1j, in pixels.
Seen = Tuple[str, complex, complex, complex]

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
    """Whether this computer can suggest what a page says (Apple's reader, on a Mac)."""
    return sys.platform == "darwin" and importlib.util.find_spec("Vision") is not None


def read_text(data: bytes, *, crop: Crop = None, turn: int = 0) -> str:
    """A first guess at what a page says, line by line, for a person to correct.

    Returns an empty string when nothing here can read handwriting. Joined writing
    with loops tangled between lines defeats the reader, so it also gets a tidied
    copy with every line straightened and set well apart, and the fuller reading
    of the two is used.
    """
    if not can_read_text():
        return ""
    page = open_photo(data, crop=crop, turn=turn)
    for _look in range(4):  # it can say which way a page is turned, but reads best upright
        plain, turned = _recognise(page)
        if plain and not turned:
            break
        page = page.rotate(-90 * (turned or 1), expand=True)
    try:
        tidy, _ = _recognise(_tidied(page))
    except HandwritingError:  # no lines to tidy; what was read is still something
        return plain
    return plain if len(plain.split()) >= 0.9 * len(tidy.split()) else tidy


def _tidied(page: Image.Image) -> Image.Image:
    """The page's lines, cleaned and straightened, stacked with room between them."""
    from .ink import comfortable_size, find_lines, ink_from_photo

    lines = find_lines(ink_from_photo(comfortable_size(np.asarray(page))))
    if not lines:
        raise HandwritingError("No lines of writing were found in that photo.")
    k = 48.0 / float(np.median([ln.x_height for ln in lines]))
    strips = [(Image.fromarray((np.clip(ln.alpha, 0, 1) * 235).astype(np.uint8)), ln.baseline * k) for ln in lines]
    strips = [(im.resize((max(1, round(im.width * k)), max(1, round(im.height * k))), Image.BICUBIC), base)
              for im, base in strips]
    pitch = 6 * 48
    ink = np.zeros((pitch * (len(strips) + 1), max(im.width for im, _ in strips) + 120), np.uint8)
    for i, (im, base) in enumerate(strips):
        y = int((i + 1) * pitch - base)
        part = np.asarray(im)[max(0, -y):]
        y = max(0, y)
        spot = ink[y: y + len(part), 60: 60 + part.shape[1]]
        np.maximum(spot, part[: len(spot)], out=spot)
    return Image.fromarray(255 - ink)


def _recognise(page: Image.Image) -> Tuple[str, int]:
    """What a page says, and how many quarter turns anticlockwise its writing is from upright."""
    buf = io.BytesIO()
    page.save(buf, format="PNG", compress_level=1)
    for _attempt in range(2):  # it's a system service, sometimes caught restarting
        seen = _ask_vision(buf.getvalue(), page.size)
        if seen is not None:
            return _in_reading_order(seen), round(cmath.phase(_direction(seen)) / (cmath.pi / 2)) % 4
    raise ReaderBusy("This Mac's text reader isn't answering. Try again, or type what the page says.")


def _ask_vision(raw: bytes, size: Tuple[int, int]) -> Optional[List[Seen]]:
    """Every piece of text it can make out, or None if it failed."""
    import Vision
    from Foundation import NSData

    handler = Vision.VNImageRequestHandler.alloc().initWithData_options_(
        NSData.dataWithBytes_length_(raw, len(raw)), None)
    request = Vision.VNRecognizeTextRequest.alloc().init()
    request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
    request.setUsesLanguageCorrection_(True)
    ok, _error = handler.performRequests_error_([request], None)
    if not ok:
        return None
    seen = []
    for item in request.results() or []:
        best = item.topCandidates_(1)
        if best:
            corners = (complex(c.x * size[0], c.y * size[1]) for c in (item.topLeft(), item.topRight(), item.bottomLeft()))
            seen.append((str(best[0].string()), *corners))
    return seen


def _direction(seen: List[Seen]) -> complex:
    """Which way most of the writing runs, as a step to the right along it.

    The reader copes with a page lying on its side or upside down, and its corners
    follow the writing.
    """
    along = sum(len(text) * (right - left) / (abs(right - left) or 1.0) for text, left, right, _ in seen)
    return along / abs(along) if along else 1.0


def _in_reading_order(seen: List[Seen]) -> str:
    """Join pieces of text into lines, top to bottom, whichever way up the page is."""
    along, pieces = _direction(seen), []
    for text, left, _, low in seen:
        left, low = left / along, low / along
        pieces.append((-0.5 * (left + low).imag, left.real, abs(left - low), text))
    lines: List[List[Tuple[float, float, float, str]]] = []
    for item in sorted(pieces):
        last = lines[-1] if lines else None
        if last and item[0] - sum(i[0] for i in last) / len(last) < 0.3 * max(item[2], last[-1][2]):
            last.append(item)
        else:
            lines.append([item])
    return "\n".join(" ".join(i[3] for i in sorted(line, key=lambda i: i[1])) for line in lines)


def _open_image(data: bytes) -> Image.Image:
    try:
        with Image.open(io.BytesIO(data), formats=_FORMATS) as im:
            if im.width * im.height > MAX_PIXELS:
                raise UnreadableImage(_TOO_LARGE)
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
        raise UnreadableImage(_TOO_LARGE) from exc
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
