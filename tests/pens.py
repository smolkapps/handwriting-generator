"""Someone writing: pen strokes for any text, joined or printed, as the canvas records them."""

from __future__ import annotations

import functools
import io
import random
from pathlib import Path
from typing import List, Tuple

import numpy as np
from PIL import Image

from handwriting_generator.learn import _draw_strokes

_DATA = Path(__file__).with_name("data")
_FILES = {"cursive": "hershey-script.jhf", "print": "hershey-print.jhf"}
_BASE, _X_HEIGHT = 9.0, {"cursive": 9.0, "print": 14.0}

PANGRAMS = [
    "the quick brown fox jumps over",
    "lazy dogs while five boxing",
    "wizards make toxic brew for",
    "the evil queen and jack",
]


@functools.lru_cache(maxsize=None)
def _glyphs(style: str):
    out = {}
    for code, row in enumerate((_DATA / _FILES[style]).read_text().splitlines(), start=32):
        pairs = [(ord(a) - 82, ord(b) - 82) for a, b in zip(row[8::2], row[9::2])]
        strokes, now = [], []
        for x, y in pairs[1:]:
            if x == ord(" ") - 82 and y == 0:
                strokes.append(now)
                now = []
            else:
                now.append((x, y))
        strokes.append(now)
        out[chr(code)] = (pairs[0], [np.array(s, float) for s in strokes if s])
    return out


def write(
    text: str, style: str = "cursive", *, x_height: float = 64.0, baseline: float = 210.0, left: float = 60.0,
    lean: float = 0.0, unsteady: float = 0.03, seed: int = 0,
) -> List[List[List[float]]]:
    """Strokes ``[[x, y, milliseconds, pressure], ...]`` for ``text``."""
    rng, glyphs, k = random.Random(f"{seed}{text}"), _glyphs(style), x_height / _X_HEIGHT[style]
    out, x, clock = [], left, 0.0
    sway = [rng.uniform(0, 6.28) for _ in range(4)]
    for ch in text:
        (lo, hi), strokes = glyphs[ch]
        grow = 1.0 + rng.gauss(0, unsteady)
        for s in strokes:
            # Follow the straight segments finely, rounding their corners.
            t = np.linspace(0, len(s) - 1, max(2, int(6 * (len(s) - 1)) + 1))
            px = np.interp(t, np.arange(len(s)), s[:, 0])
            py = np.interp(t, np.arange(len(s)), s[:, 1])
            if len(px) > 6:
                for v in (px, py):
                    v[1:-1] = np.convolve(np.pad(v, 2, mode="edge"), np.ones(5) / 5, "valid")[1:-1]
            up = (_BASE - py) * k * grow
            across = x + (px - lo) * k + lean * up
            across = across + unsteady * x_height * np.sin(up / x_height * 2.0 + across / x_height + sway[0])
            up = up + unsteady * x_height * np.sin(across / x_height * 1.7 + sway[1])
            stroke = []
            for a, u in zip(across, up):
                clock += 6
                stroke.append([round(float(a), 2), round(float(baseline - u), 2), round(clock), 0.5])
            out.append(stroke)
            clock += 90
        x += (hi - lo) * k
    return out


def splits(text: str, style: str = "cursive", lean: float = 0.0) -> np.ndarray:
    """Where each letter of a word really starts and ends, in x-heights.

    A split is halfway between one letter's ink and the next one's, looking only
    at the height of an "x", with the writing stood upright by ``lean``.
    """
    unit, x, spans = _X_HEIGHT[style], 0.0, []
    for ch in text:
        (lo, hi), strokes = _glyphs(style)[ch]
        points = np.concatenate([np.stack([np.interp(np.linspace(0, len(s) - 1, 12 * len(s)), np.arange(len(s)), s[:, k])
                                           for k in (0, 1)], 1) for s in strokes])
        up = (_BASE - points[:, 1]) / unit
        across = x + (points[:, 0] - lo) / unit - lean * up
        body = (up > -0.1) & (up < 1.1)
        spans.append((across[body].min(), across[body].max()) if body.any() else (across.min(), across.max()))
        x += (hi - lo) / unit
    inner = [0.5 * (a[1] + b[0]) for a, b in zip(spans, spans[1:])]
    return np.array([spans[0][0], *inner, spans[-1][1]])


def entry(text: str, style: str = "cursive", **kw) -> dict:
    """One word as ``POST /api/hands/{id}/strokes`` expects it."""
    x_height, baseline = kw.setdefault("x_height", 64.0), kw.setdefault("baseline", 210.0)
    return {"text": text, "baseline": baseline, "x_height": x_height, "pen": 0.1 * x_height, "strokes": write(text, style, **kw)}


def page(lines, style: str = "cursive", *, x_height: float = 34.0, **kw) -> Image.Image:
    """The same writing as a scanned page."""
    pitch, strokes = 3.6 * x_height, []
    for i, line in enumerate(lines):
        strokes += write(line, style, x_height=x_height, baseline=pitch * (i + 1), left=2.0 * x_height, seed=i, **kw)
    return scan(strokes, x_height)


def scan(strokes, x_height: float) -> Image.Image:
    """Dark ink on off-white paper."""
    ink, _, _ = _draw_strokes({"strokes": strokes, "x_height": x_height, "baseline": 0.0, "pen": 0.12 * x_height})
    paper = np.full((ink.shape[0] + 160, ink.shape[1] + 160), 247.0)
    paper[80:-80, 80:-80] -= 215.0 * ink
    return Image.fromarray(paper.astype(np.uint8))


def photo(lines, style: str = "cursive", fmt: str = "PNG", **kw) -> bytes:
    return saved(page(lines, style, **kw), fmt)


def saved(image: Image.Image, fmt: str = "PNG") -> bytes:
    buf = io.BytesIO()
    image.save(buf, format=fmt)
    return buf.getvalue()


__all__: Tuple[str, ...] = ("PANGRAMS", "entry", "page", "photo", "saved", "scan", "splits", "write")
