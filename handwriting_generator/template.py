"""Generate printable capture templates for a user's handwriting.

Supports two capture modes:

  1. ``"passage"`` (recommended for humans — ~2 minutes, natural flow):
     A 1-page sheet of short pangram sentences, capitalized names (covering all
     A-Z naturally at word starts), double-letter/ligature words, and a compact
     digits/punctuation strip. Each word sits in a wide ruled word-zone so the
     writer writes whole words naturally while ``ingest`` knows every word's
     exact spelling, bounding box, and baseline without OCR errors.

  2. ``"grid"`` (classic character-box sheet, backward-compatible):
     One cell per character (times ``samples``), plus optional ``ligatures``
     cells for multi-character combinations like ``th``, ``ing``, ``oo``.

Both modes print 4 solid black corner registration marks so phone photos can be
perspective-rectified automatically. ``passage`` sheets also print a top-center
fiducial square so ``ingest --mode auto`` detects the layout automatically.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple, Union

from PIL import Image, ImageDraw, ImageFont

from .coarticulation import expected_word_weight
from .fonts import default_font_path

PathLike = Union[str, Path]

DEFAULT_CHARSET = (
    "abcdefghijklmnopqrstuvwxyz"
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    "0123456789"
    ".,!?'\"-:;()&@#/$%"
)

DEFAULT_GRID_LIGATURES: Tuple[str, ...] = (
    "th",
    "he",
    "in",
    "er",
    "an",
    "ed",
    "ing",
    "ch",
    "sh",
    "wh",
    "ou",
    "ea",
    "oo",
    "ee",
    "ll",
    "ss",
    "tt",
    "ff",
    "st",
    "qu",
)

# --- Grid geometry (canonical pixels; ~200 dpi -> comfortable print boxes) ---
COLS = 8
CELL_W = 190
CELL_H = 210
LABEL_H = 34
GRID_MARGIN = 80
MARK = 22
BASELINE_IN_CELL = 150
CAP_PX = 96

# --- Passage worksheet content & geometry ------------------------------------
# Covers:
#   * Every lowercase a-z 3..12x across varied (prev, next, word_pos) contexts
#   * Every uppercase A-Z in natural word-initial motion
#   * Top English digraphs, trigraphs, and double letters (th, wh, ch, sh, qu,
#     ck, ng, ing, er, ed, ou, ea, oo, ee, ll, ss, ff, tt, st, an, in, on)
PASSAGE_LINES: Tuple[Tuple[str, ...], ...] = (
    ("Pack", "my", "box", "with", "five", "dozen", "liquor", "jugs."),
    ("Sphinx", "of", "black", "quartz,", "judge", "my", "vow!"),
    ("How", "vexingly", "quick", "daft", "zebras", "jump?"),
    ("good", "book", "feel", "tree", "tell", "glass", "stuff", "fishing"),
    ("Alex", "Ben", "Carl", "Dan", "Eva", "Fran", "Greg", "Ian", "Jack", "Kim"),
    ("Leo", "Max", "Nina", "Omar", "Quinn", "Rob", "Tom", "Uma", "Val"),
    ("Will", "Xena", "Yael", "Zack", "chewed", "fresh", "oats", "today"),
)

PASSAGE_SYMBOLS: str = "0123456789.,!?'\"-:;()&@#/$%"

PASSAGE_PAGE_W = 2200
PASSAGE_ROW_H = 205
PASSAGE_HEADER_H = 86
PASSAGE_SYM_COLS = 14
PASSAGE_SYM_CELL_H = 175

_GUIDE_GREY = (198, 198, 198)
_BASELINE_GREY = (150, 175, 210)
_BORDER_GREY = (205, 205, 205)
_SUBTLE_TICK_GREY = (214, 220, 230)
_LABEL_RGB = (45, 45, 45)
_HEADER_RGB = (65, 65, 65)
_MARK_RGB = (0, 0, 0)


def grid_dims(n_cells: int) -> Tuple[int, int]:
    """Return ``(cols, rows)`` needed to hold ``n_cells`` write-boxes."""
    rows = max(1, math.ceil(n_cells / COLS))
    return COLS, rows


def page_size(n_cells: int) -> Tuple[int, int]:
    """Return the ``(width, height)`` of the grid template page for ``n_cells``."""
    cols, rows = grid_dims(n_cells)
    return 2 * GRID_MARGIN + cols * CELL_W, 2 * GRID_MARGIN + rows * CELL_H


def registration_marks(page_w: int, page_h: int) -> List[Tuple[int, int]]:
    """Canonical centers of the four corner registration marks (TL,TR,BL,BR)."""
    off = GRID_MARGIN // 2
    return [
        (off, off),
        (page_w - off, off),
        (off, page_h - off),
        (page_w - off, page_h - off),
    ]


def passage_fiducial_center(page_w: int) -> Tuple[int, int]:
    """Top-center marker square distinguishing a ``passage`` sheet from ``grid``."""
    return (page_w // 2, GRID_MARGIN // 2)


def cell_origin(index: int) -> Tuple[int, int]:
    """Top-left ``(x, y)`` of the cell at layout position ``index``."""
    col = index % COLS
    row = index // COLS
    return GRID_MARGIN + col * CELL_W, GRID_MARGIN + row * CELL_H


def writebox(index: int) -> Tuple[int, int, int, int]:
    """Crop rectangle ``(left, top, right, bottom)`` of a cell's writing area."""
    ox, oy = cell_origin(index)
    return ox + 2, oy + LABEL_H + 1, ox + CELL_W - 2, oy + CELL_H - 2


def writebox_baseline(index: int) -> float:
    """Y of the writing baseline relative to this cell's write-box top."""
    return float(BASELINE_IN_CELL - LABEL_H - 1)


def cell_slots(
    charset: str,
    samples: int,
    ligatures: Sequence[str] = (),
) -> List[str]:
    """Flat list mapping each layout slot to its character or ligature token."""
    slots: List[str] = []
    for ch in charset:
        slots.extend([ch] * samples)
    for lig in ligatures:
        if lig and lig.strip():
            slots.extend([lig] * samples)
    return slots


# --- Passage worksheet layout math ------------------------------------------


def passage_layout(
    lines: Sequence[Sequence[str]] = PASSAGE_LINES,
    symbols: str = PASSAGE_SYMBOLS,
) -> Tuple[Tuple[int, int], List[dict]]:
    """Compute canonical ``((page_w, page_h), zones)`` for the passage sheet.

    Each zone dict has:
      ``{"kind": "word" | "symbol", "text": str, "box": (l, t, r, b),
         "writebox": (l, t, r, b), "baseline_in_writebox": float}``
    """
    page_w = PASSAGE_PAGE_W
    inner_w = page_w - 2 * GRID_MARGIN
    zones: List[dict] = []

    y = GRID_MARGIN + PASSAGE_HEADER_H
    for words in lines:
        weights = [max(1.8, expected_word_weight(w) + 0.85) for w in words]
        total_w = sum(weights)
        x_cursor = float(GRID_MARGIN)
        for idx, (word, wt) in enumerate(zip(words, weights)):
            w_px = inner_w * (wt / total_w)
            l = int(round(x_cursor))
            r = (
                GRID_MARGIN + inner_w
                if idx == len(words) - 1
                else int(round(x_cursor + w_px))
            )
            t = y
            b = y + PASSAGE_ROW_H
            wb_t = t + 36
            wb_b = b - 4
            baseline_abs = t + 148
            zones.append(
                {
                    "kind": "word",
                    "text": word,
                    "box": (l, t, r, b),
                    "writebox": (l + 4, wb_t, r - 4, wb_b),
                    "baseline_abs": baseline_abs,
                    "baseline_in_writebox": float(baseline_abs - wb_t),
                }
            )
            x_cursor += w_px
        y += PASSAGE_ROW_H

    if symbols:
        y += 18
        sym_rows = math.ceil(len(symbols) / PASSAGE_SYM_COLS)
        sym_w = inner_w / float(PASSAGE_SYM_COLS)
        for s_idx, ch in enumerate(symbols):
            col = s_idx % PASSAGE_SYM_COLS
            row = s_idx // PASSAGE_SYM_COLS
            l = int(round(GRID_MARGIN + col * sym_w))
            r = int(round(GRID_MARGIN + (col + 1) * sym_w))
            t = y + row * PASSAGE_SYM_CELL_H
            b = t + PASSAGE_SYM_CELL_H
            wb_t = t + 30
            wb_b = b - 3
            baseline_abs = t + 126
            zones.append(
                {
                    "kind": "symbol",
                    "text": ch,
                    "box": (l, t, r, b),
                    "writebox": (l + 3, wb_t, r - 3, wb_b),
                    "baseline_abs": baseline_abs,
                    "baseline_in_writebox": float(baseline_abs - wb_t),
                }
            )
        y += sym_rows * PASSAGE_SYM_CELL_H

    page_h = y + GRID_MARGIN
    return (page_w, page_h), zones


def build_passage_template(
    guide_font_path: Optional[PathLike] = None,
    *,
    lines: Sequence[Sequence[str]] = PASSAGE_LINES,
    symbols: str = PASSAGE_SYMBOLS,
    faint_guides: bool = False,
) -> Image.Image:
    """Render the 1-page natural-writing passage worksheet as an ``RGB`` image.

    Unlike the grid template, ``faint_guides`` defaults to ``False`` so the
    writer writes naturally in their own proportions underneath each word prompt
    instead of tracing another font's shapes.
    """
    (page_w, page_h), zones = passage_layout(lines=lines, symbols=symbols)
    img = Image.new("RGB", (page_w, page_h), (255, 255, 255))
    draw = ImageDraw.Draw(img)

    # 4 corner registration marks + top-center passage-mode fiducial square.
    for mx, my in registration_marks(page_w, page_h):
        draw.rectangle(
            [mx - MARK // 2, my - MARK // 2, mx + MARK // 2, my + MARK // 2],
            fill=_MARK_RGB,
        )
    fx, fy = passage_fiducial_center(page_w)
    fhalf = 8
    draw.rectangle([fx - fhalf, fy - fhalf, fx + fhalf, fy + fhalf], fill=_MARK_RGB)

    font_path = Path(guide_font_path) if guide_font_path else default_font_path()
    header_font = ImageFont.truetype(str(font_path), size=28)
    label_font = ImageFont.truetype(str(font_path), size=24)
    guide_font = ImageFont.truetype(str(font_path), size=74)

    draw.text(
        (GRID_MARGIN, GRID_MARGIN + 18),
        "Write each word naturally on the blue baseline inside its column using a dark pen.",
        font=header_font,
        fill=_HEADER_RGB,
    )

    for z in zones:
        l, t, r, b = z["box"]
        by = z["baseline_abs"]
        txt = z["text"]
        if z["kind"] == "word":
            # Subtle open ruled-line feel: top rule + soft vertical column divider + blue baseline.
            draw.rectangle([l, t, r - 1, b - 1], outline=_SUBTLE_TICK_GREY)
            draw.line([(l + 6, by), (r - 6, by)], fill=_BASELINE_GREY, width=2)
            draw.text((l + 10, t + 5), txt, font=label_font, fill=_LABEL_RGB)
            if faint_guides:
                asc, _ = guide_font.getmetrics()
                gl = guide_font.getlength(txt)
                gx = l + max(10.0, (r - l - gl) / 2.0)
                draw.text((gx, by - asc), txt, font=guide_font, fill=_GUIDE_GREY)
        else:
            draw.rectangle([l, t, r - 1, b - 1], outline=_BORDER_GREY)
            draw.line([(l, t + 29), (r - 1, t + 29)], fill=_BORDER_GREY)
            draw.text((l + 7, t + 3), txt, font=label_font, fill=_LABEL_RGB)
            draw.line([(l + 5, by), (r - 5, by)], fill=_BASELINE_GREY, width=1)
            if faint_guides:
                asc, _ = guide_font.getmetrics()
                gl = guide_font.getlength(txt)
                gx = l + (r - l - gl) / 2.0
                draw.text((gx, by - asc), txt, font=guide_font, fill=_GUIDE_GREY)

    return img


def build_template(
    charset: str = DEFAULT_CHARSET,
    samples: int = 1,
    guide_font_path: Optional[PathLike] = None,
    *,
    ligatures: Sequence[str] = (),
    mode: str = "grid",
) -> Image.Image:
    """Render a blank capture template (``grid`` or ``passage`` mode)."""
    if mode == "passage":
        return build_passage_template(guide_font_path=guide_font_path)
    if mode != "grid":
        raise ValueError(f"Unknown template mode {mode!r}; expected 'grid' or 'passage'")
    if samples < 1:
        raise ValueError("samples must be >= 1")
    if not charset and not ligatures:
        raise ValueError("charset or ligatures must not be empty")

    slots = cell_slots(charset, samples, ligatures=ligatures)
    page_w, page_h = page_size(len(slots))

    img = Image.new("RGB", (page_w, page_h), (255, 255, 255))
    draw = ImageDraw.Draw(img)

    for mx, my in registration_marks(page_w, page_h):
        draw.rectangle(
            [mx - MARK // 2, my - MARK // 2, mx + MARK // 2, my + MARK // 2],
            fill=_MARK_RGB,
        )

    font_path = Path(guide_font_path) if guide_font_path else default_font_path()
    guide_font = ImageFont.truetype(str(font_path), size=CAP_PX)
    lig_guide_font = ImageFont.truetype(str(font_path), size=int(CAP_PX * 0.72))
    label_font = ImageFont.truetype(str(font_path), size=22)

    for i, tok in enumerate(slots):
        ox, oy = cell_origin(i)
        draw.rectangle([ox, oy, ox + CELL_W - 1, oy + CELL_H - 1], outline=_BORDER_GREY)
        draw.line(
            [(ox, oy + LABEL_H), (ox + CELL_W - 1, oy + LABEL_H)], fill=_BORDER_GREY
        )
        label = tok if tok.strip() else "(space)"
        draw.text((ox + 8, oy + 6), label, font=label_font, fill=_LABEL_RGB)

        by = oy + BASELINE_IN_CELL
        draw.line([(ox + 6, by), (ox + CELL_W - 6, by)], fill=_BASELINE_GREY)

        if tok.strip():
            try:
                gf = lig_guide_font if len(tok) > 1 else guide_font
                gl = gf.getlength(tok)
                asc, _desc = gf.getmetrics()
                gx = ox + (CELL_W - gl) / 2
                draw.text((gx, by - asc), tok, font=gf, fill=_GUIDE_GREY)
            except Exception:  # pragma: no cover
                pass

    return img


def save_template(
    path: PathLike,
    charset: str = DEFAULT_CHARSET,
    samples: int = 1,
    guide_font_path: Optional[PathLike] = None,
    *,
    ligatures: Sequence[str] = (),
    mode: str = "grid",
) -> Tuple[int, int]:
    """Build the template and write it to ``path`` (PNG or PDF)."""
    img = build_template(
        charset,
        samples,
        guide_font_path,
        ligatures=ligatures,
        mode=mode,
    )
    out = Path(path)
    if out.parent and not out.parent.exists():
        out.parent.mkdir(parents=True, exist_ok=True)
    if out.suffix.lower() == ".pdf":
        img.save(out, format="PDF", resolution=200.0)
    else:
        img.save(out, format="PNG")
    return img.size
