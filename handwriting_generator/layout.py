"""Text layout: word-wrapping and line breaking against glyph metrics.

This module is pure (no drawing). It turns a block of text into a list of
lines, each fitting within an optional pixel width, measured with either the
active font or a custom line-advance callback (for captured HandPacks).
"""

from __future__ import annotations

from typing import Callable, List, Optional

from PIL import ImageFont

MeasureFn = Callable[[str], float]


def measure_text_width(font: ImageFont.FreeTypeFont, text: str) -> float:
    """Width in pixels of ``text`` rendered with ``font`` (advance width)."""
    if not text:
        return 0.0
    return float(font.getlength(text))


def wrap_text(
    text: str,
    font: ImageFont.FreeTypeFont,
    max_width: Optional[float],
    measure_fn: Optional[MeasureFn] = None,
) -> List[str]:
    """Break ``text`` into lines that each fit within ``max_width`` pixels."""
    hard_lines = text.split("\n")

    if max_width is None or max_width <= 0:
        return hard_lines

    measure: MeasureFn = (
        measure_fn if measure_fn is not None else lambda s: measure_text_width(font, s)
    )

    out: List[str] = []
    for paragraph in hard_lines:
        if paragraph == "":
            out.append("")
            continue

        words = paragraph.split(" ")
        current = ""

        for word in words:
            if word == "":
                continue

            candidate = word if current == "" else f"{current} {word}"
            if measure(candidate) <= max_width:
                current = candidate
                continue

            if current:
                out.append(current)
                current = ""

            if measure(word) <= max_width:
                current = word
            else:
                out.extend(_hard_split_word(word, measure, max_width))
                if out and measure(out[-1]) <= max_width:
                    current = out.pop()
                else:
                    current = ""

        out.append(current)

    return out


def _hard_split_word(
    word: str,
    measure: MeasureFn,
    max_width: float,
) -> List[str]:
    """Split a single over-wide ``word`` into chunks each within ``max_width``."""
    pieces: List[str] = []
    chunk = ""
    for ch in word:
        candidate = chunk + ch
        if chunk and measure(candidate) > max_width:
            pieces.append(chunk)
            chunk = ch
        else:
            chunk = candidate
    if chunk:
        pieces.append(chunk)
    return pieces
