"""Write text in a learned hand. (Placeholder layout; the real engine replaces this.)"""

from __future__ import annotations

import io
from dataclasses import dataclass
from typing import List, Optional, Tuple

import numpy as np
from PIL import Image, ImageColor, ImageDraw, ImageFont

from .errors import HandwritingError
from .fonts import default_font_path
from .hand import Hand

PAGES = ("auto", "letter", "a4", "a5", "card-4x6", "card-5x7")
PAPERS = ("plain", "lined", "grid", "cream")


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
        for name, low, high in (("size", 0.5, 2.5), ("variation", 0, 2), ("line_spacing", 0.7, 2), ("margin", 0, 2)):
            if not low <= getattr(self, name) <= high:
                raise HandwritingError(f"{name.replace('_', ' ').capitalize()} must be from {low} to {high}.")
        try:
            ImageColor.getrgb(self.ink)
        except ValueError:
            raise HandwritingError("That ink colour isn't recognised.") from None


def _pages(text: str, o: RenderOptions) -> List[Image.Image]:
    font = ImageFont.truetype(str(default_font_path()), int(64 * o.size))
    lines, out = text.split("\n") or [""], []
    for i in range(0, max(1, len(lines)), 24):
        im = Image.new("RGBA", (1700, 2200), (0, 0, 0, 0) if o.transparent else (255, 255, 255, 255))
        d = ImageDraw.Draw(im)
        for k, line in enumerate(lines[i:i + 24]):
            d.text((140, 120 + k * 84), line, font=font, fill=ImageColor.getrgb(o.ink))
        out.append(im)
    return out


def _png(im: Image.Image) -> bytes:
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def preview_png(hand: Optional[Hand], text: str, options: RenderOptions, page: int = 0) -> Tuple[bytes, int]:
    pages = _pages(text, options)
    return _png(pages[min(max(page, 0), len(pages) - 1)]), len(pages)


def export_file(hand: Optional[Hand], text: str, options: RenderOptions, fmt: str) -> bytes:
    pages = _pages(text, options)
    if fmt == "png":
        return _png(pages[0])
    if fmt != "pdf":
        raise HandwritingError("Export as PDF or PNG.")
    buf, rgb = io.BytesIO(), [p.convert("RGB") for p in pages]
    rgb[0].save(buf, format="PDF", resolution=200.0, save_all=True, append_images=rgb[1:])
    return buf.getvalue()


def specimen_png(hand: Hand, text: str, height: int = 64, ink: str = "#000000") -> bytes:
    font = ImageFont.truetype(str(default_font_path()), int(height * 0.7))
    im = Image.new("RGBA", (int(font.getlength(text)) + 20, height), (0, 0, 0, 0))
    ImageDraw.Draw(im).text((8, 0), text, font=font, fill=ImageColor.getrgb(ink))
    return _png(im)


def letter_png(hand: Hand, word_id: str, index: int) -> bytes:
    word = hand.word(word_id)
    if not 0 <= index < len(word.text):
        raise HandwritingError("That letter isn't in this word.")
    a, b = int(max(0, word.cuts[index])), int(min(word.w, max(word.cuts[index + 1], word.cuts[index] + 1)))
    alpha = Image.fromarray(np.asarray(hand.ink(word))[:, a:b])
    im = Image.new("RGBA", alpha.size, (0, 0, 0, 0))
    im.putalpha(alpha)
    return _png(im)
