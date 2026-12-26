"""Write words the way a person does: strokes for a canvas, pages for a camera."""

from __future__ import annotations

import io
from functools import lru_cache
from typing import List, Sequence, Tuple

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from handwriting_generator.fonts import default_font_path
from handwriting_generator.hand import HandStore, NewWord

SIZE = 90
Point = Tuple[float, float]


def _font(size: int = SIZE) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(default_font_path()), size)


def x_height(size: int = SIZE) -> float:
    return float(-_font(size).getbbox("x", anchor="ls")[1])


@lru_cache(maxsize=256)
def strokes(text: str) -> Tuple[Tuple[Point, ...], ...]:
    """Pen paths for ``text`` in x-heights, from its left edge and baseline."""
    font, pad = _font(), 12
    left, top, right, bottom = font.getbbox(text, anchor="ls")
    page = Image.new("L", (right - left + 2 * pad, bottom - top + 2 * pad), 0)
    ImageDraw.Draw(page).text((pad - left, pad - top), text, font=font, fill=255, anchor="ls")
    unit, base = x_height(), pad - top
    paths = _trace(_thin(np.asarray(page) > 110))
    return tuple(tuple(((x - pad) / unit, (y - base) / unit) for x, y in path) for path in paths)


def _thin(ink: np.ndarray) -> np.ndarray:
    """Zhang-Suen thinning: wear filled letters down to the line a pen would follow."""
    ink = np.pad(ink, 1).astype(np.uint8)
    while True:
        worn = 0
        for step in (0, 1):
            p = [np.roll(ink, shift, (0, 1)) for shift in
                 ((1, 0), (1, -1), (0, -1), (-1, -1), (-1, 0), (-1, 1), (0, 1), (1, 1))]
            near = sum(p)
            turns = sum((p[i] == 0) & (p[(i + 1) % 8] == 1) for i in range(8))
            a, b = ((p[0] * p[2] * p[4], p[2] * p[4] * p[6]), (p[0] * p[2] * p[6], p[0] * p[4] * p[6]))[step]
            gone = (ink == 1) & (near >= 2) & (near <= 6) & (turns == 1) & (a == 0) & (b == 0)
            worn += int(gone.sum())
            ink = np.where(gone, 0, ink).astype(np.uint8)
        if not worn:
            return ink[1:-1, 1:-1]


def _trace(line: np.ndarray) -> List[List[Point]]:
    """Follow one-pixel lines from end to end, left to right."""
    left = {(int(x), int(y)) for y, x in np.argwhere(line)}

    def around(p: Point) -> List[Point]:
        x, y = p
        return [q for q in ((x + 1, y), (x, y + 1), (x - 1, y), (x, y - 1),
                            (x + 1, y + 1), (x - 1, y + 1), (x - 1, y - 1), (x + 1, y - 1)) if q in left]

    paths = []
    while left:
        ends = [p for p in left if len(around(p)) <= 1]
        at = min(ends or left)
        path = [at]
        left.discard(at)
        while True:
            onward = around(at)
            if not onward:
                break
            at = onward[0]
            left.discard(at)
            path.append(at)
        if len(path) > 3 or len(paths) == 0 or not ends:
            paths.append(path[::2] + path[-1:])
    return sorted(paths, key=lambda p: min(x for x, _ in p))


def new_word(text: str, status: str = "ok", reason: str = "") -> NewWord:
    font, pad = _font(), 4
    left, top, right, bottom = font.getbbox(text, anchor="ls")
    page = Image.new("L", (right - left + 2 * pad, bottom - top + 2 * pad), 0)
    ImageDraw.Draw(page).text((pad - left, pad - top), text, font=font, fill=255, anchor="ls")
    cuts = [pad - left + font.getlength(text[:i]) for i in range(len(text) + 1)]
    cuts[0], cuts[-1] = 0.0, float(page.width)
    n = len(text)
    return NewWord(
        text=text, ink=np.asarray(page), baseline=pad - top, x_height=x_height(), slant=0.0, pen=0.1, cuts=cuts,
        joins=[[0.2]] * (n - 1), scores=[0.9] * n, score=0.9, status=status, reason=reason,
    )


def exported_hand(folder, name: str, words: Sequence[str], to_check: Sequence[str] = (), **info: str) -> bytes:
    """A handwriting as an importable file, so any studio can be given known words."""
    hand = HandStore(folder).create(name, **info)
    hand.add_words("photo", [new_word(w) for w in words])
    hand.add_words("photo", [new_word(w, "review", "Check where the letters split.") for w in to_check])
    return hand.export()


def photographed(lines: Sequence[str], *, sideways: bool = False) -> bytes:
    """A photo of a handwritten page: grey paper, a dark table around it, uneven light."""
    font = _font(64)
    wide = int(max(font.getlength(line) for line in lines)) + 160
    tall = 120 * len(lines) + 160
    page = Image.new("L", (wide, tall), 226)
    draw = ImageDraw.Draw(page)
    for i, line in enumerate(lines):
        draw.text((80, 150 + 120 * i), line, font=font, fill=38, anchor="ls")
    table = Image.new("L", (wide + 240, tall + 200), 92)
    table.paste(page, (120, 100))
    light = np.linspace(1.0, 0.86, table.width)[None, :]
    photo = Image.fromarray((np.asarray(table) * light).astype(np.uint8))
    if sideways:
        photo = photo.rotate(90, expand=True)
    out = io.BytesIO()
    photo.save(out, "JPEG", quality=88)
    return out.getvalue()
