"""Paper background synthesis and physical print-page geometry.

Generates ``RGBA`` backgrounds on which rendered handwriting ink is composited,
plus physical 300-DPI page presets for US Letter, A4, 4x6 postcards, and 5x7
greeting cards.

Supported paper styles:
  * ``"blank"`` — warm off-white sheet.
  * ``"cream"`` — rich stationery / greeting-card stock.
  * ``"lined"`` — notebook paper with horizontal rules aligned to baselines and
    a faint vertical margin rule on the left.
  * ``"none"``  — fully transparent (alpha = 0) for compositing onto forms/PDFs.
"""

from __future__ import annotations

from typing import Dict, Tuple

from PIL import Image, ImageDraw

VALID_PAPER_STYLES = ("blank", "cream", "lined", "none")

# Warm off-white reads noticeably less sterile than pure #ffffff.
_PAPER_RGBA = (252, 250, 245, 255)
_CREAM_RGBA = (249, 243, 229, 255)
_RULE_RGBA = (186, 206, 232, 255)  # soft notebook blue
_MARGIN_RULE_RGBA = (232, 176, 176, 255)  # faded red margin line

# Physical page presets at 300 DPI: (width_px, height_px, default_margin_px, default_size_pt)
PAGE_PRESETS: Dict[str, Tuple[int, int, int, int]] = {
    "letter": (2550, 3300, 210, 64),     # 8.5 x 11 in @ 300 DPI
    "a4": (2480, 3508, 200, 64),         # 210 x 297 mm @ 300 DPI
    "card-4x6": (1800, 1200, 120, 56),   # 6 x 4 in landscape postcard @ 300 DPI
    "card-5x7": (1500, 2100, 140, 58),   # 5 x 7 in portrait greeting card @ 300 DPI
    "note": (1200, 1500, 80, 50),        # digital note sheet
}
VALID_PAGE_PRESETS = ("auto",) + tuple(PAGE_PRESETS.keys())


def make_paper(
    size: Tuple[int, int],
    style: str,
    *,
    line_height: float,
    margin: int,
    first_baseline: float,
) -> Image.Image:
    """Create a background image of ``size`` ``(width, height)`` in mode ``RGBA``."""
    if style not in VALID_PAPER_STYLES:
        raise ValueError(
            f"Unknown paper style {style!r}; expected one of {VALID_PAPER_STYLES}"
        )

    width, height = size

    if style == "none":
        return Image.new("RGBA", (width, height), (0, 0, 0, 0))

    bg = _CREAM_RGBA if style == "cream" else _PAPER_RGBA
    img = Image.new("RGBA", (width, height), bg)

    if style == "lined":
        draw = ImageDraw.Draw(img)
        if line_height > 0:
            y = float(first_baseline) + 2.0
            while y < height - margin / 2:
                iy = int(round(y))
                draw.line([(0, iy), (width, iy)], fill=_RULE_RGBA, width=1)
                y += line_height

        margin_x = max(margin - 12, 8)
        if margin_x < width:
            draw.line(
                [(margin_x, 0), (margin_x, height)],
                fill=_MARGIN_RULE_RGBA,
                width=1,
            )

    return img
