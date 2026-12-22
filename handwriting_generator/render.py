"""Core rendering: text -> natural handwritten PNG or multi-page 300-DPI PDF.

Pipeline:
  1. Load the fallback handwriting font and optional captured :class:`HandPack`.
  2. Resolve page preset (``auto``, ``letter``, ``a4``, ``card-4x6``,
     ``card-5x7``, ``note``) and word-wrap text to column width.
  3. Tokenize each line (matching captured multi-char ligatures like ``th``,
     ``ing``, ``oo``, ``ll`` first when present in the hand pack).
  4. Apply biomechanical coarticulation (contextual pair kerning, entry/exit
     vertical pull, forward slant shear, word-envelope sizing) + autocorrelated
     AR(1) baseline wrist motion + anti-repeat allograph selection.
  5. Transform each glyph in a SINGLE bicubic affine pass around its exact
     baseline origin and modulate alpha via a 256-entry pen-pressure LUT.
  6. Composite ink over the paper background and return/save PNG or PDF.

Everything is deterministic given ``RenderConfig.seed``: the same text, seed and
settings produce byte-identical output. At ``jitter=0``, output is deterministic
even without a seed.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple, Union

from PIL import Image, ImageColor, ImageDraw, ImageFont

from . import coarticulation as _coart
from . import jitter as _jitter
from . import paper as _paper
from .fonts import default_font_path
from .hand import HandPack
from .layout import measure_text_width, wrap_text

PathLike = Union[str, Path]


@dataclass
class RenderConfig:
    """Settings controlling a render.

    Attributes:
        font_path: Path to a ``.ttf``/``.otf`` font, or ``None`` for bundled.
        size: Font size in points (pixels at 72 dpi; scaled automatically when
            a print ``page`` preset is chosen unless explicitly set).
        color: Ink color accepted by :func:`PIL.ImageColor.getrgb`.
        width: Target wrap width in pixels, or ``None`` / ``0`` to disable.
        jitter: Non-negative messiness strength. ``0`` = neat/deterministic.
        line_spacing: Multiplier on natural line height.
        paper: ``"blank"``, ``"cream"``, ``"lined"``, or ``"none"``.
        margin: Padding in pixels around text on all sides.
        seed: RNG seed for reproducible variation.
        hand_path: Name or directory path of a captured :class:`HandPack`.
        coarticulation: Strength of neighbor-conditioned kerning/slant/entry
            adjustments (``0.0`` disables; default ``1.0``).
        ligatures: Whether to use multi-character connected glyphs from a
            captured HandPack when available (default ``True``).
        page: Page preset — ``"auto"`` (tight dynamic height) or one of
            ``"letter"``, ``"a4"``, ``"card-4x6"``, ``"card-5x7"``, ``"note"``.
    """

    font_path: Optional[PathLike] = None
    size: int = 48
    color: str = "#1a1a8a"
    width: Optional[int] = 1000
    jitter: float = 1.0
    line_spacing: float = 1.0
    paper: str = "blank"
    margin: int = 40
    seed: Optional[int] = None
    hand_path: Optional[PathLike] = None
    coarticulation: float = 1.0
    ligatures: bool = True
    page: str = "auto"

    def __post_init__(self) -> None:
        if self.size <= 0:
            raise ValueError(f"size must be positive, got {self.size}")
        if self.jitter < 0:
            raise ValueError(f"jitter must be >= 0, got {self.jitter}")
        if self.line_spacing <= 0:
            raise ValueError(f"line_spacing must be positive, got {self.line_spacing}")
        if self.margin < 0:
            raise ValueError(f"margin must be >= 0, got {self.margin}")
        if self.coarticulation < 0:
            raise ValueError(
                f"coarticulation must be >= 0, got {self.coarticulation}"
            )
        if self.page not in _paper.VALID_PAGE_PRESETS:
            raise ValueError(
                f"page must be one of {_paper.VALID_PAGE_PRESETS}, got {self.page!r}"
            )


def _apply_ink_gain(tile: Image.Image, gain: float) -> Image.Image:
    """Modulate alpha channel of an RGBA tile using a fast 256-entry LUT."""
    if abs(gain - 1.0) < 0.015:
        return tile
    r, g, b, a = tile.split()
    lut = [min(255, max(0, int(round(i * gain)))) for i in range(256)]
    a = a.point(lut)
    return Image.merge("RGBA", (r, g, b, a))


def _affine_transform_tile(
    tile: Image.Image,
    origin_x: float,
    origin_y: float,
    *,
    scale_x: float,
    scale_y: float,
    shear: float,
    rotation_deg: float,
) -> Tuple[Image.Image, float, float]:
    """Transform ``tile`` in ONE bicubic pass around ``(origin_x, origin_y)``.

    Returns ``(transformed_tile, new_origin_x, new_origin_y)`` so the glyph's
    writing baseline origin lands accurately on the target pen position without
    double-resampling blur or ascender/descender pivot shift.
    """
    if (
        abs(scale_x - 1.0) < 1e-5
        and abs(scale_y - 1.0) < 1e-5
        and abs(shear) < 1e-5
        and abs(rotation_deg) < 1e-5
    ):
        return tile, origin_x, origin_y

    theta = math.radians(rotation_deg)
    cos_t = math.cos(theta)
    sin_t = math.sin(theta)

    # Forward matrix F mapping source (x - ox, y - oy) -> canvas (U, V):
    #   [ cos_t   sin_t ] [ sx   -shear * sy ]
    #   [-sin_t   cos_t ] [  0            sy ]
    f00 = scale_x * cos_t
    f01 = scale_y * (sin_t - shear * cos_t)
    f10 = -scale_x * sin_t
    f11 = scale_y * (cos_t + shear * sin_t)

    w, h = float(tile.width), float(tile.height)
    corners = (
        (0.0 - origin_x, 0.0 - origin_y),
        (w - origin_x, 0.0 - origin_y),
        (0.0 - origin_x, h - origin_y),
        (w - origin_x, h - origin_y),
    )
    us = [f00 * du + f01 * dv for du, dv in corners]
    vs = [f10 * du + f11 * dv for du, dv in corners]

    u_min, u_max = min(us), max(us)
    v_min, v_max = min(vs), max(vs)

    pad = 2.0
    out_w = max(1, int(math.ceil(u_max - u_min + 2.0 * pad)))
    out_h = max(1, int(math.ceil(v_max - v_min + 2.0 * pad)))
    new_ox = -u_min + pad
    new_oy = -v_min + pad

    det = scale_x * scale_y
    if abs(det) < 1e-9:
        return tile, origin_x, origin_y

    inv00 = f11 / det
    inv01 = -f01 / det
    inv10 = -f10 / det
    inv11 = f00 / det

    # Source coords (x, y) for output pixel (X, Y):
    #   x = ox + inv00*(X - new_ox) + inv01*(Y - new_oy)
    c = origin_x - inv00 * new_ox - inv01 * new_oy
    f = origin_y - inv10 * new_ox - inv11 * new_oy

    warped = tile.transform(
        (out_w, out_h),
        Image.AFFINE,
        (inv00, inv01, c, inv10, inv11, f),
        resample=Image.BICUBIC,
    )
    return warped, new_ox, new_oy


def _composite_clipped(
    canvas: Image.Image, tile: Image.Image, paste_x: int, paste_y: int
) -> None:
    """Alpha-composite ``tile`` onto ``canvas``, cropping cleanly at negative edges."""
    cw, ch = canvas.size
    tw, th = tile.size
    if paste_x >= cw or paste_y >= ch or paste_x + tw <= 0 or paste_y + th <= 0:
        return
    if paste_x < 0 or paste_y < 0:
        crop_l = max(0, -paste_x)
        crop_t = max(0, -paste_y)
        crop_r = min(tw, cw - paste_x)
        crop_b = min(th, ch - paste_y)
        if crop_r <= crop_l or crop_b <= crop_t:
            return
        tile = tile.crop((crop_l, crop_t, crop_r, crop_b))
        paste_x = max(0, paste_x)
        paste_y = max(0, paste_y)
    canvas.alpha_composite(tile, dest=(paste_x, paste_y))


class HandwritingRenderer:
    """Renders text into natural handwriting :class:`PIL.Image.Image` pages."""

    _GLYPH_PAD_FACTOR = 0.45

    def __init__(self, config: Optional[RenderConfig] = None) -> None:
        self.config = config or RenderConfig()
        self._font = self._load_font(self.config.font_path, self.config.size)
        self._ink = ImageColor.getrgb(self.config.color)
        if self.config.hand_path is not None:
            self._hand: Optional[HandPack] = HandPack.load(str(self.config.hand_path))
            self._hand_scale = self.config.size / self._hand.cap_px
        else:
            self._hand = None
            self._hand_scale = 1.0

    # -- public API ---------------------------------------------------------

    def render(self, text: str) -> Image.Image:
        """Render ``text`` and return an ``RGBA`` :class:`PIL.Image.Image`.

        When a fixed physical ``page`` preset overflows onto multiple pages,
        ``render()`` returns the first page (or vertically stacks only in
        ``page="auto"`` mode); use :meth:`render_pages` for multi-page lists.
        """
        pages = self.render_pages(text)
        return pages[0]

    def render_pages(self, text: str) -> List[Image.Image]:
        """Render ``text`` into one or more ``RGBA`` page images."""
        cfg = self.config
        font = self._font

        ascent, descent = font.getmetrics()
        natural_line_height = ascent + descent
        line_height = natural_line_height * cfg.line_spacing

        if cfg.page != "auto":
            page_w, page_h, preset_margin, _ = _paper.PAGE_PRESETS[cfg.page]
            eff_margin = cfg.margin if cfg.margin != 40 else preset_margin
            wrap_width: Optional[float] = float(max(80, page_w - 2 * eff_margin))
        else:
            page_w, page_h = 0, 0
            eff_margin = cfg.margin
            wrap_width = float(cfg.width) if cfg.width else None

        measure_fn = (
            (lambda s: self._line_advance(s, font))
            if self._hand is not None
            else None
        )
        lines = wrap_text(text, font, wrap_width, measure_fn=measure_fn)
        if not lines:
            lines = [""]

        rng = random.Random(cfg.seed)
        recent_variants: Dict[str, int] = {}

        if cfg.page == "auto":
            canvas_w, canvas_h, _ = self._canvas_size(
                lines, font, line_height, ascent, descent, eff_margin
            )
            return [
                self._render_single_page(
                    lines,
                    font=font,
                    canvas_w=canvas_w,
                    canvas_h=canvas_h,
                    margin=eff_margin,
                    ascent=ascent,
                    line_height=line_height,
                    rng=rng,
                    recent_variants=recent_variants,
                )
            ]

        # Paginate lines across fixed physical pages (e.g. US Letter @ 300 DPI).
        usable_h = max(line_height, page_h - 2 * eff_margin - descent)
        lines_per_page = max(1, int(math.floor((usable_h - ascent) / line_height)) + 1)

        pages: List[Image.Image] = []
        for start in range(0, len(lines), lines_per_page):
            chunk = lines[start : start + lines_per_page]
            pages.append(
                self._render_single_page(
                    chunk,
                    font=font,
                    canvas_w=page_w,
                    canvas_h=page_h,
                    margin=eff_margin,
                    ascent=ascent,
                    line_height=line_height,
                    rng=rng,
                    recent_variants=recent_variants,
                )
            )
        return pages

    def save(self, text: str, path: PathLike) -> Tuple[int, int]:
        """Render ``text`` and write a PNG or multi-page 300-DPI PDF to ``path``.

        Returns ``(width, height)`` of the primary written page.
        """
        out_path = Path(path)
        if out_path.parent and not out_path.parent.exists():
            out_path.parent.mkdir(parents=True, exist_ok=True)

        if out_path.suffix.lower() == ".pdf":
            return self.save_pdf(text, out_path)

        img = self.render(text)
        img.save(out_path, format="PNG")
        return img.size

    def save_pdf(
        self, text: str, path: PathLike, dpi: float = 300.0
    ) -> Tuple[int, int]:
        """Render ``text`` to a single- or multi-page print-ready PDF."""
        out_path = Path(path)
        if out_path.parent and not out_path.parent.exists():
            out_path.parent.mkdir(parents=True, exist_ok=True)

        pages = self.render_pages(text)
        rgb_pages: List[Image.Image] = []
        for p in pages:
            if p.mode == "RGBA":
                white = Image.new("RGB", p.size, (255, 255, 255))
                white.paste(p, mask=p.split()[3])
                rgb_pages.append(white)
            else:
                rgb_pages.append(p.convert("RGB"))

        first, rest = rgb_pages[0], rgb_pages[1:]
        first.save(
            out_path,
            format="PDF",
            resolution=dpi,
            save_all=bool(rest),
            append_images=rest,
        )
        return first.size

    # -- internals ----------------------------------------------------------

    def _render_single_page(
        self,
        lines: Sequence[str],
        *,
        font: ImageFont.FreeTypeFont,
        canvas_w: int,
        canvas_h: int,
        margin: int,
        ascent: int,
        line_height: float,
        rng: random.Random,
        recent_variants: Dict[str, int],
    ) -> Image.Image:
        cfg = self.config
        ink_layer = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
        first_baseline = margin + ascent

        baseline = float(first_baseline)
        for line in lines:
            line_drift = _jitter.line_baseline_offset(rng, cfg.jitter)
            self._draw_line(
                ink_layer,
                line,
                font,
                x0=float(margin),
                baseline=baseline + line_drift,
                rng=rng,
                recent_variants=recent_variants,
            )
            baseline += line_height

        background = _paper.make_paper(
            (canvas_w, canvas_h),
            cfg.paper,
            line_height=line_height,
            margin=margin,
            first_baseline=first_baseline,
        )
        return Image.alpha_composite(background, ink_layer)

    @staticmethod
    def _load_font(font_path: Optional[PathLike], size: int) -> ImageFont.FreeTypeFont:
        path = Path(font_path) if font_path is not None else default_font_path()
        if not path.is_file():
            raise FileNotFoundError(f"Font file not found: {path!s}")
        try:
            return ImageFont.truetype(str(path), size=size)
        except OSError as exc:  # pragma: no cover
            raise OSError(f"Could not load font {path!s}: {exc}") from exc

    def _canvas_size(
        self,
        lines: Sequence[str],
        font: ImageFont.FreeTypeFont,
        line_height: float,
        ascent: int,
        descent: int,
        margin: int,
    ) -> Tuple[int, int, float]:
        cfg = self.config
        max_text_w = 0.0
        for line in lines:
            max_text_w = max(max_text_w, self._line_advance(line, font))

        jitter_pad = cfg.jitter * cfg.size * 0.28

        if cfg.width:
            content_w = max(float(cfg.width), max_text_w)
        else:
            content_w = max_text_w

        width = int(round(content_w + 2 * margin + jitter_pad)) or 1
        n = len(lines)
        content_h = ascent + (n - 1) * line_height + descent
        height = int(round(content_h + 2 * margin + jitter_pad)) or 1
        return max(width, 1), max(height, 1), max_text_w

    def _tokenize(self, line: str) -> Tuple[str, ...]:
        if self._hand is not None and self.config.ligatures:
            return self._hand.tokenize(line, use_ligatures=True)
        return tuple(line)

    def _draw_line(
        self,
        ink_layer: Image.Image,
        line: str,
        font: ImageFont.FreeTypeFont,
        x0: float,
        baseline: float,
        rng: random.Random,
        recent_variants: Dict[str, int],
    ) -> None:
        """Draw one line of tokens onto ``ink_layer`` with coarticulation."""
        cfg = self.config
        pen_x = x0
        pad = int(cfg.size * self._GLYPH_PAD_FACTOR) + 3
        hand = self._hand
        motion = _jitter.LineMotionState(rng, cfg.jitter, font_size=cfg.size)
        tokens = self._tokenize(line)
        n_tok = len(tokens)
        ascent, descent = font.getmetrics()

        for idx, tok in enumerate(tokens):
            prev_ch = tokens[idx - 1][-1] if idx > 0 else ""
            next_ch = tokens[idx + 1][0] if idx + 1 < n_tok else ""

            if tok == " " or not tok.strip():
                motion.on_word_boundary()
                j_space = _jitter.glyph_jitter(rng, cfg.jitter)
                if hand is not None:
                    adv = hand.space_advance * self._hand_scale
                else:
                    adv = font.getlength(tok)
                pen_x += max(2.0, adv + j_space.dx * 0.8)
                continue

            j = motion.next_glyph()
            co = _coart.coarticulate(
                prev_ch, tok, next_ch, strength=cfg.coarticulation
            )

            # Contextual optical kerning before placing this token.
            pen_x += co.kern_em * cfg.size
            eff_dy = j.dy + co.dy_em * cfg.size
            eff_sx = j.scale_x * co.scale_x
            eff_sy = j.scale_y * co.scale_y
            eff_shear = j.shear + co.shear
            eff_ink = j.ink_gain * co.ink_gain

            if hand is not None and hand.has(tok):
                rec, chosen_idx = hand.sample_contextual(
                    tok,
                    prev_ch=prev_ch,
                    next_ch=next_ch,
                    index=idx,
                    rng=rng,
                    jitter=cfg.jitter,
                    recent_idx=recent_variants.get(tok),
                )
                if chosen_idx is not None:
                    recent_variants[tok] = chosen_idx
                self._stamp_hand(
                    ink_layer,
                    hand,
                    rec,
                    pen_x=pen_x,
                    baseline=baseline + eff_dy,
                    scale_x=eff_sx,
                    scale_y=eff_sy,
                    shear=eff_shear,
                    rotation=j.rotation,
                    ink_gain=eff_ink,
                )
                pen_x += hand.advance(tok, rec, self._hand_scale) * co.scale_x + j.dx
                continue

            advance = font.getlength(tok)
            self._stamp_glyph(
                ink_layer,
                tok,
                font,
                ascent=ascent,
                descent=descent,
                pen_x=pen_x,
                baseline=baseline + eff_dy,
                scale_x=eff_sx,
                scale_y=eff_sy,
                shear=eff_shear,
                rotation=j.rotation,
                ink_gain=eff_ink,
                pad=pad,
            )
            pen_x += advance * co.scale_x + j.dx

    def _stamp_glyph(
        self,
        ink_layer: Image.Image,
        tok: str,
        font: ImageFont.FreeTypeFont,
        *,
        ascent: int,
        descent: int,
        pen_x: float,
        baseline: float,
        scale_x: float,
        scale_y: float,
        shear: float,
        rotation: float,
        ink_gain: float,
        pad: int,
    ) -> None:
        adv = max(int(math.ceil(font.getlength(tok))), 1)
        tile_w = adv + 2 * pad
        tile_h = ascent + descent + 2 * pad

        tile = Image.new("RGBA", (tile_w, tile_h), (0, 0, 0, 0))
        tdraw = ImageDraw.Draw(tile)
        tdraw.text((pad, pad), tok, font=font, fill=self._ink + (255,))

        origin_x = float(pad)
        origin_y = float(pad + ascent)

        tile, new_ox, new_oy = _affine_transform_tile(
            tile,
            origin_x,
            origin_y,
            scale_x=scale_x,
            scale_y=scale_y,
            shear=shear,
            rotation_deg=rotation,
        )
        tile = _apply_ink_gain(tile, ink_gain)

        paste_x = int(round(pen_x - new_ox))
        paste_y = int(round(baseline - new_oy))
        _composite_clipped(ink_layer, tile, paste_x, paste_y)

    def _stamp_hand(
        self,
        ink_layer: Image.Image,
        hand: HandPack,
        rec: Optional[dict],
        *,
        pen_x: float,
        baseline: float,
        scale_x: float,
        scale_y: float,
        shear: float,
        rotation: float,
        ink_gain: float,
    ) -> None:
        if rec is None:
            return
        tile, baseline_y = hand.glyph_tile(rec, self._hand_scale, self._ink)
        tile, new_ox, new_oy = _affine_transform_tile(
            tile,
            0.0,
            baseline_y,
            scale_x=scale_x,
            scale_y=scale_y,
            shear=shear,
            rotation_deg=rotation,
        )
        tile = _apply_ink_gain(tile, ink_gain)

        paste_x = int(round(pen_x - new_ox))
        paste_y = int(round(baseline - new_oy))
        _composite_clipped(ink_layer, tile, paste_x, paste_y)

    def _line_advance(self, line: str, font: ImageFont.FreeTypeFont) -> float:
        """Nominal advance width of ``line`` under the active glyph source."""
        if self._hand is None:
            return measure_text_width(font, line)
        total = 0.0
        tokens = self._tokenize(line)
        n_tok = len(tokens)
        for idx, tok in enumerate(tokens):
            prev_ch = tokens[idx - 1][-1] if idx > 0 else ""
            next_ch = tokens[idx + 1][0] if idx + 1 < n_tok else ""
            if tok.strip():
                co = _coart.coarticulate(
                    prev_ch, tok, next_ch, strength=self.config.coarticulation
                )
                total += co.kern_em * self.config.size
            if self._hand.has(tok):
                total += self._hand.nominal_advance(tok, self._hand_scale)
            elif not tok.strip():
                total += self._hand.space_advance * self._hand_scale
            else:
                total += font.getlength(tok)
        return max(0.0, total)


def render_text(
    text: str,
    output_path: Optional[PathLike] = None,
    **config_kwargs,
) -> Union[Image.Image, Tuple[int, int]]:
    """Convenience one-shot helper."""
    renderer = HandwritingRenderer(RenderConfig(**config_kwargs))
    if output_path is not None:
        return renderer.save(text, output_path)
    return renderer.render(text)
