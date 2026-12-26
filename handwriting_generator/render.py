"""Lay out text on a page and draw it in a learned hand."""

from __future__ import annotations

import io
import math
import zlib
from dataclasses import dataclass, field
from typing import List, Optional, Sequence, Tuple

import numpy as np
from PIL import Image, ImageColor, ImageDraw
from scipy import ndimage as ndi

from .compose import BLEND, Piece, Scribe, Written, scribe_for
from .errors import HandwritingError, LimitReached
from .hand import Hand
from .learn import plain_text

# Width, height and margin in millimetres.
_SHEETS = {
    "letter": (215.9, 279.4, 22.0),
    "a4": (210.0, 297.0, 22.0),
    "a5": (148.0, 210.0, 16.0),
    "card-4x6": (152.4, 101.6, 12.0),
    "card-5x7": (127.0, 177.8, 14.0),
}
PAGES = ("auto", *_SHEETS)
PAPERS = ("plain", "lined", "grid", "cream")
_AUTO_COLUMN, _AUTO_MARGIN = 150.0, 9.0
_X_MM = 2.6  # a comfortable x-height on paper
_PITCH_MM = 8.0  # and the distance between lines that goes with it
_GRID_MM = 5.0
_CREAM, _RULE, _GRID = (250, 245, 232), (178, 200, 226), (214, 224, 234)

PREVIEW_DPI, EXPORT_DPI = 144, 300
MAX_PAGES = 40


@dataclass(frozen=True)
class RenderOptions:
    page: str = "letter"
    paper: str = "plain"
    ink: str = "#1b2a6b"
    size: float = 1.0
    variation: float = 1.0
    line_spacing: float = 1.0
    margin: float = 1.0
    seed: Optional[int] = None
    transparent: bool = False

    def __post_init__(self) -> None:
        if self.page not in PAGES:
            raise HandwritingError(f"Choose a page size: {', '.join(PAGES)}.")
        if self.paper not in PAPERS:
            raise HandwritingError(f"Choose a paper: {', '.join(PAPERS)}.")
        limits = (("size", 0.5, 2.5), ("variation", 0, 2), ("line_spacing", 0.7, 2), ("margin", 0, 2))
        for name, low, high in limits:
            value = getattr(self, name)
            if not isinstance(value, (int, float)) or not low <= value <= high:
                raise HandwritingError(f"{name.replace('_', ' ').capitalize()} must be from {low} to {high}.")
        object.__setattr__(self, "colour", _colour(self.ink))


@dataclass
class _Spot:
    """A word in its place on a line, in x-heights."""

    word: Written
    x: float
    lift: float
    lean: float
    size: float
    press: float


@dataclass
class _Sheet:
    """Everything needed to draw one page at any resolution."""

    width: float  # millimetres
    height: float
    margin: float
    x_mm: float
    baselines: List[float]
    lines: List[List[_Spot]] = field(default_factory=list)


def preview_png(hand: Optional[Hand], text: str, options: RenderOptions, page: int = 0) -> Tuple[bytes, int]:
    """One page as a PNG sized for screens, and how many pages there are."""
    scribe = scribe_for(hand)
    sheets = _lay_out(scribe, text, options)
    sheet = sheets[min(max(int(page), 0), len(sheets) - 1)]
    return _png(_paint(scribe, sheet, options, PREVIEW_DPI), PREVIEW_DPI), len(sheets)


def export_file(
    hand: Optional[Hand], text: str, options: RenderOptions, fmt: str, page: Optional[int] = None,
) -> bytes:
    """The finished text as a print-ready PDF, or one page as a 300 dpi PNG."""
    if fmt not in ("pdf", "png"):
        raise HandwritingError("Export as PDF or PNG.")
    scribe = scribe_for(hand)
    sheets = _lay_out(scribe, text, options)
    if fmt == "pdf":
        return _pdf(scribe, sheets, options)
    if len(sheets) > 1 and page is None:
        raise HandwritingError(f"This text fills {len(sheets)} pages. Export a PDF, or choose the auto page size.")
    return _png(_paint(scribe, sheets[min(max(page or 0, 0), len(sheets) - 1)], options, EXPORT_DPI), EXPORT_DPI)


def left_out(hand: Optional[Hand], text: str) -> List[str]:
    """Characters of ``text`` missing from its pages, because nothing here can draw them."""
    can_write = scribe_for(hand).can_write
    return [c for c in dict.fromkeys(plain_text(text)) if not c.isspace() and not can_write(c)]


def specimen_png(hand: Hand, text: str, height: int = 64, ink: str = "#000000") -> bytes:
    """One line of writing on a transparent background, ``height`` pixels tall."""
    scribe = scribe_for(hand)
    colour, height = _colour(ink), int(min(max(height, 16), 400))
    line = _one_line(scribe, text[:120])
    above, below = _headroom(scribe)
    scale = height / (above + below)
    width = int(min(6000, max(8, math.ceil(_line_end(line) * scale) + 0.5 * scale)))
    ink_map = np.zeros((height, width), np.float32)
    for spot in line:
        _draw_word(ink_map, scribe, spot, 0.2 * scale, above * scale, scale, 0.0, np.random.default_rng(1))
    return _png(_tinted(ink_map, colour), PREVIEW_DPI)


def _headroom(scribe: Scribe) -> Tuple[float, float]:
    """Room above and below the baseline that shows this hand's loops and tails whole."""
    return max(2.55, 1.25 * scribe.tall), max(1.55, 1.25 * scribe.deep)


def letter_png(hand: Hand, word_id: str, index: int) -> bytes:
    """One letter lifted out of the word it was written in, black on transparent."""
    word = hand.word(word_id)
    if not 0 <= index < len(word.text):
        raise HandwritingError("That letter isn't in this word.")
    scribe = scribe_for(hand)
    ink = scribe.lift(Piece(word, index, index + 1))
    rows, cols = np.nonzero(ink.max(1) > 0.1)[0], np.nonzero(ink.max(0) > 0.1)[0]
    if len(rows) and len(cols):
        # Same height for every letter, so a grid of them lines up on the baseline.
        above, below = _headroom(scribe)
        top, bottom = int(word.baseline - above * word.x_height), int(word.baseline + below * word.x_height)
        ink = np.pad(ink, ((max(0, -top), max(0, bottom - ink.shape[0])), (0, 0)))
        ink = ink[max(0, top): max(0, top) + bottom - top, max(0, cols[0] - 2): cols[-1] + 3]
    return _png(_tinted(ink, (0, 0, 0)), PREVIEW_DPI)


# -- layout --------------------------------------------------------------------------


def _lay_out(scribe: Scribe, text: str, o: RenderOptions) -> List[_Sheet]:
    rng = np.random.default_rng(o.seed)
    auto = o.page == "auto"
    # Someone with tall loops writes smaller letters to fit the same lines.
    x_mm = min(_X_MM, _PITCH_MM / scribe.room) * o.size
    pitch = _PITCH_MM * o.size * o.line_spacing
    if o.paper == "grid":
        pitch = _GRID_MM * max(1, round(pitch / _GRID_MM))
    if auto:
        margin = _AUTO_MARGIN * o.margin
        width, height = _AUTO_COLUMN + 2 * margin, None
    else:
        width, height, margin = _SHEETS[o.page]
        margin *= o.margin
    column = max(8.0, (width - 2 * margin) / x_mm)
    lines = _break_lines(scribe, text, column, o.variation, rng)
    first = margin + max(2.2, 1.1 * scribe.tall) * x_mm
    if o.paper == "grid":
        first = _GRID_MM * math.ceil(first / _GRID_MM)
    if auto:
        longest = max((_line_end(line) for line in lines), default=0.0) * x_mm
        if longest < 0.92 * _AUTO_COLUMN:
            width = max(longest, 6.0) + 2 * margin
        height = first + pitch * (len(lines) - 1) + 1.4 * x_mm + margin
        if height > 3000:
            raise LimitReached("That's too long for one image. Choose a page size instead.")
        per_page = len(lines)
    else:
        per_page = max(1, int((height - 0.6 * margin - 0.9 * x_mm - first) / pitch) + 1)
        if len(lines) > per_page * MAX_PAGES:
            raise LimitReached(f"That runs past {MAX_PAGES} pages. Split it into parts.")
    sheets = []
    for i in range(0, max(1, len(lines)), per_page):
        chunk = lines[i: i + per_page]
        count = len(chunk) if auto else per_page
        sheets.append(_Sheet(width, height, margin, x_mm, [first + pitch * k for k in range(count)], chunk))
    return sheets


def _break_lines(scribe: Scribe, text: str, column: float, variation: float, rng) -> List[List[_Spot]]:
    """Write word after word, starting a new line when one won't fit."""
    lines: List[List[_Spot]] = []
    most = max(8, int(2.5 * column))  # more letters than any line holds
    for paragraph in plain_text(text).replace("\t", "    ").split("\n"):
        indent = min(0.55 * (len(paragraph) - len(paragraph.lstrip(" "))), 0.5 * column)
        line: List[_Spot] = []
        state = _hand_at_rest(rng, variation)
        todo = [w for w in paragraph.split(" ") if w]
        while todo:
            # A "word" can be a whole page long, so write no more of it than could fit.
            text_word = todo.pop(0)
            text_word, rest = text_word[:most], text_word[most:]
            written = scribe.write(text_word, rng, variation)
            if not written.pieces and not rest:
                continue  # nothing in it can be drawn
            space = scribe.space * (1.0 + 0.12 * variation * float(np.clip(rng.normal(), -1.3, 1.8)))
            x = line[-1].x + written.follow(line[-1].word, space) if line else indent - written.left
            if (rest or x + written.right > column) and line:
                lines.append(line)
                line, indent, state = [], 0.0, _hand_at_rest(rng, variation)
                x = -written.left
            if (rest or x + written.right > column) and len(text_word) > 1:
                fit = len(text_word) * column / max(0.1, written.right - written.left)
                keep = max(1, min(len(text_word) - 1, int(0.96 * fit)))  # it varies a little when rewritten
                todo[:0] = [text_word[:keep], text_word[keep:] + rest]
                most = min(most, int(1.3 * fit) + 4)
                continue
            drift, slope = state
            drift = 0.7 * drift + 0.035 * variation * float(rng.normal())
            state = (drift, slope)
            line.append(_Spot(
                written, x, drift + slope * x,
                scribe.lean + 0.018 * variation * float(rng.normal()),
                1.0 + 0.02 * variation * float(rng.normal()),
                1.0 - 0.07 * min(1.0, variation) * float(rng.random()),
            ))
        lines.append(line)
        if len(lines) > 6000:
            raise LimitReached(f"That runs past {MAX_PAGES} pages. Split it into parts.")
    return lines


def _hand_at_rest(rng, variation: float) -> Tuple[float, float]:
    """Where the hand starts a line: slightly high or low, rising or sinking."""
    return 0.04 * variation * float(rng.normal()), 0.0022 * variation * float(rng.normal())


def _one_line(scribe: Scribe, text: str) -> List[_Spot]:
    lines = _break_lines(scribe, " ".join(text.split()), 1e6, 0.6, np.random.default_rng(1))
    return lines[0] if lines else []


def _line_end(line: Sequence[_Spot]) -> float:
    return max((s.x + s.word.right * s.size + abs(s.lean) * 2.0 for s in line), default=0.0)


# -- drawing -------------------------------------------------------------------------


def _ink_map(scribe: Scribe, sheet: _Sheet, o: RenderOptions, dpi: float) -> np.ndarray:
    """Ink coverage for a whole page, 0 to 1."""
    mm = dpi / 25.4
    page = np.zeros((round(sheet.height * mm), round(sheet.width * mm)), np.float32)
    # Drawn from its own stream so a page looks the same however it's reached.
    rng = np.random.default_rng(None if o.seed is None else [o.seed, 7])
    for baseline, line in zip(sheet.baselines, sheet.lines):
        for spot in line:
            _draw_word(page, scribe, spot, sheet.margin * mm, baseline * mm, sheet.x_mm * mm, o.variation, rng)
    return page


def _draw_word(page, scribe: Scribe, spot: _Spot, left: float, baseline: float, scale: float, variation: float, rng):
    for piece in spot.word.pieces:
        phase = rng.uniform(0, 2 * math.pi, 4)
        x, y, size = left + spot.x * scale, baseline - spot.lift * scale, scale * spot.size
        _stamp(page, scribe, piece, x, y, size, spot.lean, spot.press, 0.018 * variation, phase)
        if piece.bridge is not None:
            _bridge(page, piece.bridge, x, y, size, spot.lean, spot.press)


def _stamp(page, scribe, piece: Piece, left, baseline, scale, lean, press, wobble, phase) -> None:
    """Resample one piece onto the page in a single pass."""
    word = piece.word
    ink, x0, y0 = scribe.lifted(piece)
    if not ink.size:
        return
    h, w = ink.shape
    size = word.x_height
    kx = ky = 1.0
    if size > 1.5 * scale:  # average when shrinking a lot, or thin strokes drop out
        small = (max(1, round(w * 1.2 * scale / size)), max(1, round(h * 1.2 * scale / size)))
        kx, ky = small[0] / w, small[1] / h
        ink = np.asarray(Image.fromarray(ink).resize(small, Image.BOX))
    zero = word.cuts[piece.start]
    corners_up = (word.baseline - np.array([y0, y0 + h, y0, y0 + h])) / size
    corners_u = (np.array([x0, x0, x0 + w, x0 + w]) - word.slant * corners_up * size - zero) / size
    across = left + scale * (piece.x + corners_u + lean * corners_up)
    pad = 2 + int(0.1 * scale)
    ox0, ox1 = max(0, int(across.min()) - pad), min(page.shape[1], int(across.max()) + pad + 1)
    oy0 = max(0, int(baseline - corners_up.max() * scale) - pad)
    oy1 = min(page.shape[0], int(baseline - corners_up.min() * scale) + pad + 1)
    if ox1 <= ox0 or oy1 <= oy0:
        return
    up = ((baseline - np.arange(oy0, oy1, dtype=np.float32) - 0.5) / scale)[:, None]
    u = (np.arange(ox0, ox1, dtype=np.float32)[None, :] + 0.5 - left) / scale - piece.x - lean * up
    up = np.broadcast_to(up, u.shape)
    ease = 0.0
    if piece.ease_left:
        ease = ease + piece.ease_left * _fade(u)
    if piece.ease_right:
        ease = ease + piece.ease_right * _fade(piece.width - u)
    if wobble:
        ease = ease + wobble * np.sin(1.9 * u + 0.8 * up + phase[0])
        u = u + wobble * np.sin(1.3 * up - 1.1 * u + phase[1])
    up = up - ease
    sx = (zero + size * (u + word.slant * up) - x0) * kx - 0.5
    sy = (word.baseline - size * up - y0) * ky - 0.5
    drawn = ndi.map_coordinates(ink, [sy, sx], order=1, mode="constant", prefilter=False)
    if scale > 1.05 * size * kx:  # enlarged: keep edges crisp
        drawn = np.clip((drawn - 0.5) * min(4.0, scale / (size * kx)) + 0.5, 0.0, 1.0)
    grow = 0.5 * (scribe.pen - word.pen) * scale
    if abs(grow) > 0.3 and word.pen > 0:
        drawn = _reweigh(drawn, float(np.clip(grow, -0.08 * scale, 0.12 * scale)))
    spot = page[oy0:oy1, ox0:ox1]
    # Union, not overlay: where two strokes overlap at a join the ink must not double.
    np.maximum(spot, drawn * press, out=spot)


def _bridge(page, bridge: Tuple[float, ...], left, baseline, scale, lean, press) -> None:
    """Draw the short connecting stroke between two pieces, following both slopes."""
    x0, h0, s0, x1, h1, s1, thick = bridge
    s0, s1 = float(np.clip(s0, -1.5, 1.5)), float(np.clip(s1, -1.5, 1.5))
    x0, h0, x1, h1 = x0 - 0.04, h0 - 0.04 * s0, x1 + 0.04, h1 + 0.04 * s1
    if x1 < x0:
        return  # the strokes already overlap
    t = np.linspace(0.0, 1.0, max(6, int(4 * (x1 - x0 + abs(h1 - h0)) * scale)))
    run = x1 - x0
    u = x0 + run * t
    h = ((2 * t**3 - 3 * t**2 + 1) * h0 + (t**3 - 2 * t**2 + t) * run * s0
         + (-2 * t**3 + 3 * t**2) * h1 + (t**3 - t**2) * run * s1)
    px, py = left + scale * (u + lean * h), baseline - scale * h
    r = 0.5 * thick * scale
    ox0, ox1 = max(0, int(px.min() - r) - 1), min(page.shape[1], int(px.max() + r) + 2)
    oy0, oy1 = max(0, int(py.min() - r) - 1), min(page.shape[0], int(py.max() + r) + 2)
    if ox1 <= ox0 or oy1 <= oy0:
        return
    gx, gy = np.arange(ox0, ox1) + 0.5, np.arange(oy0, oy1) + 0.5
    away = np.sqrt(((gx[None, :, None] - px) ** 2 + (gy[:, None, None] - py) ** 2).min(-1))
    spot = page[oy0:oy1, ox0:ox1]
    np.maximum(spot, np.clip(r + 0.5 - away, 0.0, 1.0).astype(np.float32) * press, out=spot)


def _fade(distance: np.ndarray) -> np.ndarray:
    t = np.clip(1.0 - distance / BLEND, 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _reweigh(ink: np.ndarray, grow: float) -> np.ndarray:
    """Thicken or thin strokes by ``grow`` pixels a side, as a different pen would."""
    solid = ink > 0.5
    if not solid.any():
        return ink
    edge = ndi.distance_transform_edt(solid) - ndi.distance_transform_edt(~solid)
    edge = np.where(np.abs(edge) < 1.5, np.sign(edge) * (np.abs(edge) - 0.5) + (ink - solid), edge)
    return np.clip(edge + grow + 0.5, 0.0, 1.0).astype(np.float32)


def _paint(scribe: Scribe, sheet: _Sheet, o: RenderOptions, dpi: float) -> Image.Image:
    ink = _ink_map(scribe, sheet, o, dpi)
    if o.transparent:
        return _tinted(ink, o.colour)
    h, w = ink.shape
    paper = Image.new("RGB", (w, h), _CREAM if o.paper == "cream" else (255, 255, 255))
    draw, mm = ImageDraw.Draw(paper), dpi / 25.4
    thick = max(1, round(0.18 * mm))
    for x1, y1, x2, y2, colour in _ruling(sheet, o):
        draw.line([(x1 * mm, y1 * mm), (x2 * mm, y2 * mm)], fill=colour, width=thick)
    return Image.composite(Image.new("RGB", (w, h), o.colour), paper, _mask(ink))


def _ruling(sheet: _Sheet, o: RenderOptions):
    if o.paper == "lined":
        for y in sheet.baselines:
            yield 0.0, y + 0.25, sheet.width, y + 0.25, _RULE
    elif o.paper == "grid":
        for k in range(1, int(sheet.width / _GRID_MM) + 1):
            yield k * _GRID_MM, 0.0, k * _GRID_MM, sheet.height, _GRID
        for k in range(1, int(sheet.height / _GRID_MM) + 1):
            yield 0.0, k * _GRID_MM, sheet.width, k * _GRID_MM, _GRID


def _mask(ink: np.ndarray) -> Image.Image:
    return Image.fromarray((np.clip(ink, 0, 1) * 255 + 0.5).astype(np.uint8))


def _tinted(ink: np.ndarray, colour: Tuple[int, int, int]) -> Image.Image:
    im = Image.new("RGBA", (ink.shape[1], ink.shape[0]), (*colour, 0))
    im.putalpha(_mask(ink))
    return im


def _colour(name: str) -> Tuple[int, int, int]:
    try:
        return ImageColor.getrgb(name)[:3]
    except (ValueError, AttributeError, TypeError):
        raise HandwritingError("That ink color isn't recognized. Use a value like #1b2a6b.") from None


def _png(im: Image.Image, dpi: float) -> bytes:
    buf = io.BytesIO()
    im.save(buf, format="PNG", dpi=(dpi, dpi), compress_level=6)
    return buf.getvalue()


# -- PDF -----------------------------------------------------------------------------


def _pdf(scribe: Scribe, sheets: Sequence[_Sheet], o: RenderOptions) -> bytes:
    """A print-ready PDF: vector ruling, lossless ink, clear background.

    Written directly because Pillow can only put pages in a PDF as JPEGs, which
    leaves smudges around every pen stroke.
    """
    objects: List[bytes] = [b"", b""]  # catalogue and page tree, filled in last
    kids = []
    point = 72.0 / 25.4

    def add(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    def stream(entries: str, data: bytes) -> int:
        packed = zlib.compress(data, 6)
        head = f"<< {entries} /Filter /FlateDecode /Length {len(packed)} >>\nstream\n".encode()
        return add(head + packed + b"\nendstream")

    for sheet in sheets:
        ink = np.asarray(_mask(_ink_map(scribe, sheet, o, EXPORT_DPI)))
        width, height = sheet.width * point, sheet.height * point
        ops = []
        if not o.transparent:
            if o.paper == "cream":
                ops.append(f"{_rgb(_CREAM)} rg 0 0 {width:.2f} {height:.2f} re f")
            for x1, y1, x2, y2, colour in _ruling(sheet, o):
                ops.append(f"{_rgb(colour)} RG 0.5 w {x1 * point:.2f} {height - y1 * point:.2f} m "
                           f"{x2 * point:.2f} {height - y2 * point:.2f} l S")
        rows, cols = np.nonzero(ink.any(1))[0], np.nonzero(ink.any(0))[0]
        resources = ""
        if len(rows):
            y0, y1, x0, x1 = rows[0], rows[-1] + 1, cols[0], cols[-1] + 1
            crop = ink[y0:y1, x0:x1]
            h, w = crop.shape
            alpha = stream(f"/Type /XObject /Subtype /Image /Width {w} /Height {h} /ColorSpace /DeviceGray "
                           "/BitsPerComponent 8", crop.tobytes())
            hexed = "".join(f"{c:02x}" for c in o.colour)
            solid = stream(f"/Type /XObject /Subtype /Image /Width {w} /Height {h} /BitsPerComponent 1 "
                           f"/ColorSpace [/Indexed /DeviceRGB 0 <{hexed}>] /SMask {alpha} 0 R",
                           bytes(((w + 7) // 8) * h))
            k = 72.0 / EXPORT_DPI
            ops.append(f"q {w * k:.3f} 0 0 {h * k:.3f} {x0 * k:.3f} {height - y1 * k:.3f} cm /Ink Do Q")
            resources = f"/XObject << /Ink {solid} 0 R >>"
        content = stream("", "\n".join(ops).encode())
        kids.append(add(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {width:.2f} {height:.2f}] "
                        f"/Resources << {resources} >> /Contents {content} 0 R >>".encode()))
    objects[0] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objects[1] = f"<< /Type /Pages /Count {len(kids)} /Kids [{' '.join(f'{k} 0 R' for k in kids)}] >>".encode()
    out, offsets = io.BytesIO(), []
    out.write(b"%PDF-1.5\n%\xe2\xe3\xcf\xd3\n")
    for i, body in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(f"{i} 0 obj\n".encode() + body + b"\nendobj\n")
    start = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    out.write(b"".join(f"{at:010d} 00000 n \n".encode() for at in offsets))
    out.write(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF\n".encode())
    return out.getvalue()


def _rgb(colour: Tuple[int, int, int]) -> str:
    return " ".join(f"{c / 255:.3f}" for c in colour)


__all__ = [
    "PAGES", "PAPERS", "RenderOptions", "export_file", "left_out", "letter_png", "preview_png", "specimen_png",
]
