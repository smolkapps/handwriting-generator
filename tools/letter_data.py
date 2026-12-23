"""Training words for the letter model, with every split known exactly.

Two sources, both free of restrictions on the trained model:
  * openly licensed handwriting fonts, rendered glyph by glyph and then bent,
    stretched, thinned and jittered so no two copies match;
  * NIST Special Database 19 letters (EMNIST, public domain), written by
    thousands of people and set side by side into printed words.
"""

from __future__ import annotations

import functools
import gzip
import random
from pathlib import Path

import freetype
import numpy as np
import uharfbuzz as hb
from scipy import ndimage as ndi
from skimage.morphology import skeletonize

from handwriting_generator.hand import CHARSET, DIGITS, LOWER, MARKS, UPPER

UNIT = 10            # pixels per x-height in the model's view of a line
ABOVE, BELOW = 24, 12
ROWS = ABOVE + BELOW
WORK = 32            # pixels per x-height while shaping, before shrinking to UNIT
_FEATURES = {"liga": False, "clig": False, "dlig": False, "calt": True, "kern": True}


@functools.lru_cache(maxsize=None)
def _font(path: str):
    face = hb.Face(hb.Blob.from_file_path(path))
    return hb.Font(face), face.upem, freetype.Face(path)


def _shape(path: str, text: str, px: float):
    font, upem, ft = _font(path)
    ft.set_pixel_sizes(0, max(8, int(px)))
    scale = max(8, int(px)) / upem
    buf = hb.Buffer()
    buf.add_str(text)
    buf.guess_segment_properties()
    hb.shape(font, buf, _FEATURES)
    if len(buf.glyph_infos) != len(text):
        return None
    out, x = [], 0.0
    for info, pos in zip(buf.glyph_infos, buf.glyph_positions):
        if info.codepoint == 0:
            return None
        ft.load_glyph(info.codepoint, freetype.FT_LOAD_RENDER | freetype.FT_LOAD_NO_HINTING)
        bm = ft.glyph.bitmap
        img = np.zeros((0, 0), np.float32)
        if bm.rows and bm.width:
            img = np.array(bm.buffer, np.uint8).reshape(bm.rows, bm.pitch)[:, : bm.width] / 255.0
        out.append((x + pos.x_offset * scale, img, ft.glyph.bitmap_left, ft.glyph.bitmap_top + pos.y_offset * scale))
        x += pos.x_advance * scale
    return out, x


def _affine(img, matrix, offset, shape):
    return ndi.affine_transform(img, matrix, offset, shape, order=1, mode="constant")


def finish(stack, cuts, baseline, xh, slant, rng: random.Random, nrng: np.random.Generator, hard=1.0):
    """Bend, thin, smudge and shrink a word; carry its split positions along.

    ``stack`` holds one ink image per letter. Returns the ROWS-tall image the
    model sees, and the split positions in it.
    """
    n, h, w = stack.shape
    alpha = stack.max(0)
    if rng.random() < 0.65:
        # Fonts swell and thin like a nib. Most people write with a pen of one
        # width, so redraw the word's centre line with a random ordinary pen.
        pen = xh * np.exp(rng.uniform(np.log(0.07), np.log(0.28)))
        away = ndi.distance_transform_edt(~skeletonize(alpha > 0.35))
        alpha = np.clip(pen / 2.0 + 0.5 - away, 0.0, 1.0).astype(np.float32)
    # A smooth random field moves ink the way an unsteady hand would.
    amp = hard * rng.uniform(0.02, 0.15) * xh
    grain = rng.uniform(0.45, 1.3) * xh
    def field():
        coarse = nrng.standard_normal((max(3, int(h / grain) + 3), max(3, int(w / grain) + 3)))
        return ndi.zoom(coarse, (h / coarse.shape[0], w / coarse.shape[1]), order=3, grid_mode=True, mode="nearest")[:h, :w]
    dx, dy = field() * amp, field() * amp * 0.8
    # The model never sees perfect geometry: err the scale, lean and baseline.
    scale = UNIT / xh * np.exp(rng.gauss(0, 0.09 * hard))
    stretch = np.exp(rng.gauss(0, 0.16 * hard))
    lean = slant + rng.gauss(0, 0.07 * hard)
    drop = rng.gauss(0, 0.07 * hard) * UNIT
    tilt = rng.gauss(0, 0.018 * hard)
    wave, phase = rng.gauss(0, 0.05 * hard) * UNIT, rng.uniform(0, 6.28)
    out_w = int(w * scale * stretch) + 24
    fine = 3  # sample finely, then average, as shrinking a real photo does
    oy, ox = (np.mgrid[0: ROWS * fine, 0: out_w * fine].astype(np.float32) + 0.5) / fine - 0.5
    up = (ABOVE + drop + tilt * (ox - out_w / 2) + wave * np.sin(ox / 40.0 + phase) - oy) / scale
    sy = baseline - up
    sx = (ox - 10) / (scale * stretch) + lean * up
    iy, ix = np.clip(sy, 0, h - 1).astype(np.int32), np.clip(sx, 0, w - 1).astype(np.int32)
    sy2, sx2 = sy + dy[iy, ix], sx + dx[iy, ix]
    # Pen weight: soften, then re-threshold at a random level.
    soft = ndi.gaussian_filter(alpha, rng.uniform(0.4, 1.6))
    peak = float(np.percentile(soft[soft > 0.08], 85)) if (soft > 0.08).any() else 1.0
    level = rng.uniform(0.2, 0.5) * peak
    soft = np.clip((soft - level) / max(0.05, 0.6 * level) + 0.5, 0, 1)
    img = ndi.map_coordinates(soft, [sy2, sx2], order=1, mode="constant")
    img = img.reshape(ROWS, fine, out_w, fine).mean((1, 3))
    # Splits ride along: find where each lands on the baseline row.
    track = sx2[ABOVE * fine + fine // 2]
    cut_x = np.interp(cuts, np.maximum.accumulate(track), ox[0] + 0.5)  # pixel edges, not centres
    if rng.random() < 0.5:
        img = img * np.clip(1.0 + 0.35 * ndi.zoom(nrng.standard_normal((4, max(4, out_w // 16))), (ROWS / 4, out_w / max(4, out_w // 16)), order=1)[:ROWS, :out_w], 0.3, 1.25)
    if rng.random() < 0.35:
        img = ndi.gaussian_filter(img, rng.uniform(0.3, 0.7))
    if rng.random() < 0.3:
        img = img + (nrng.random(img.shape) > 0.985) * nrng.random(img.shape) * 0.6
    if rng.random() < 0.25:  # a tail from the line above, or a cap from below
        c = rng.randrange(out_w); r = 0 if rng.random() < 0.6 else ROWS - 1
        blob = np.zeros_like(img); blob[max(0, r - 4): r + 5, max(0, c - 1): c + 2] = 0.9
        img = np.maximum(img, ndi.rotate(blob, rng.uniform(-30, 30), reshape=False, order=1))
    return np.clip(img, 0, 1).astype(np.float32), cut_x.astype(np.float32)


def font_word(font: dict, folder: str, text: str, rng: random.Random, nrng):
    """One rendered word from ``font`` (a row of fonts.json)."""
    xh = float(WORK)
    shaped = _shape(f"{folder}/{font['font']}", text, xh / font["xh"])
    if shaped is None:
        return None
    glyphs, adv = shaped
    joined = font["joined"] > 0.5
    shift, xs = 0.0, []
    spread = rng.gauss(0, 0.05) if joined else rng.uniform(-0.10, 0.28)
    for i, (x, *_rest) in enumerate(glyphs):
        if i and (not joined or rng.random() < 0.08):
            shift += (spread + rng.gauss(0, 0.05)) * xh if not joined else rng.uniform(0, 0.25) * xh
        xs.append(x + shift)
    tops = [t for _, im, _, t in glyphs if im.size] or [xh]
    bots = [im.shape[0] - t for _, im, _, t in glyphs if im.size] or [0]
    lefts = [xs[i] + g[2] for i, g in enumerate(glyphs) if g[1].size] or [0]
    rights = [xs[i] + g[2] + g[1].shape[1] for i, g in enumerate(glyphs) if g[1].size] or [adv]
    pad = int(0.5 * xh)
    up = int(max(max(tops), xh)) + pad
    h = up + int(max(max(bots), 0)) + pad
    left = min(lefts) - pad
    w = int(max(rights) - left) + pad
    if h > 14 * xh or w > 90 * xh:
        return None
    stack = np.zeros((len(text), h, w), np.float32)
    wobble = 0.03 if joined else 0.07
    for i, (_, im, l, t) in enumerate(glyphs):
        if not im.size:
            continue
        if rng.random() < 0.7:
            im, l, t = _vary(im, l, t, 0.5 if joined else 1.0, rng)
        r = int(round(up - t + rng.gauss(0, wobble) * xh))
        c = int(round(xs[i] + l - left))
        im = im[max(0, -r): h - r, max(0, -c): w - c]
        r, c = max(r, 0), max(c, 0)
        stack[i, r: r + im.shape[0], c: c + im.shape[1]] = im
    cuts = [x - left for x in xs] + [adv + shift - left]
    cuts = _between(stack, cuts, up, xh, font["slant"])
    return finish(stack, np.array(cuts, np.float32), float(up), xh, font["slant"], rng, nrng)


def _vary(im, left, top, much, rng):
    """No one writes a letter the same way twice: stretch and tilt this one."""
    sx, sy = np.exp(rng.gauss(0, 0.09 * much)), np.exp(rng.gauss(0, 0.08 * much))
    tilt = rng.gauss(0, 0.09 * much)
    h, w = im.shape
    # Work about the glyph's origin on the baseline so joins stay roughly put.
    xs = np.array([left, left + w]) * sx
    ups = np.array([top, top - h]) * sy
    x0 = int(np.floor(xs.min() + min(tilt * ups.min(), tilt * ups.max()))) - 1
    x1 = int(np.ceil(xs.max() + max(tilt * ups.min(), tilt * ups.max()))) + 1
    y0, y1 = int(np.floor(-ups.max())) - 1, int(np.ceil(-ups.min())) + 1
    # output (row, col) -> baseline coords -> source
    matrix = np.array([[1 / sy, 0.0], [tilt / sx, 1 / sx]])
    offset = np.array([y0 / sy + top, (x0 + tilt * y0) / sx - left])
    out = ndi.affine_transform(im, matrix, offset, (y1 - y0, x1 - x0), order=1, mode="constant")
    return out, x0, -y0


def _between(stack, cuts, baseline, xh, slant):
    """Split halfway through the gap, or through the stroke two letters share."""
    edges, outer = [], []
    for s in stack:
        ys, xs = np.nonzero(s > 0.3)
        if not len(xs):
            edges.append(None)
            continue
        body = (ys > baseline - 1.1 * xh) & (ys < baseline + 0.1 * xh)
        if body.sum() < 5:
            body[:] = True
        flat = xs - slant * (baseline - ys)
        edges.append((flat[body].min(), flat[body].max()))
        near = (ys > baseline - 2.0 * xh) & (ys < baseline + 1.0 * xh)
        outer += [flat[near].min(), flat[near].max()] if near.any() else []
    out = list(cuts)
    for i in range(1, len(stack)):
        if edges[i - 1] and edges[i]:
            out[i] = 0.5 * (edges[i - 1][1] + edges[i][0])
    if outer:
        out[0], out[-1] = min(outer) - 1, max(outer) + 1
    return list(np.maximum.accumulate(out))


# -- NIST letters -----------------------------------------------------------------

_EMNIST = DIGITS + UPPER + LOWER
# Where each letter's top and bottom sit, in x-heights above the baseline.
_TOP = {**dict.fromkeys(LOWER, 1.0), **dict.fromkeys("bdfhkl", 1.85), "t": 1.6, "i": 1.55, "j": 1.55,
        **dict.fromkeys(UPPER, 1.75), **dict.fromkeys(DIGITS, 1.7)}
_BOTTOM = {**dict.fromkeys(LOWER + UPPER + DIGITS, 0.0), **dict.fromkeys("gjpqy", -0.85)}


def load_nist(folder: str, limit_per_class: int = 4000, split: str = "test"):
    """{char: uint8 array [n, 28, 28]} from the EMNIST by-class files.

    The "test" split is 29 MB instead of 173 MB and still has over 100,000
    characters, more than enough here.
    """
    def read(name):
        with gzip.open(Path(folder) / name) as fh:
            raw = fh.read()
        return np.frombuffer(raw, np.uint8, offset=16 if "images" in name else 8)
    images = read(f"emnist-byclass-{split}-images-idx3-ubyte.gz").reshape(-1, 28, 28).transpose(0, 2, 1)
    labels = read(f"emnist-byclass-{split}-labels-idx1-ubyte.gz")
    out = {}
    for k, ch in enumerate(_EMNIST):
        pick = np.nonzero(labels == k)[0][:limit_per_class]
        out[ch] = np.array(images[pick])
    return out


def nist_word(bank, text: str, rng: random.Random, nrng):
    xh = float(WORK)
    pieces, x = [], 0.6 * xh
    gap = rng.uniform(-0.06, 0.30)
    cuts = [x - 0.05 * xh]
    for ch in text:
        im = bank[ch][rng.randrange(len(bank[ch]))].astype(np.float32) / 255.0
        ys, xs = np.nonzero(im > 0.35)
        if len(xs) < 8:
            return None
        im = im[ys.min(): ys.max() + 1, xs.min(): xs.max() + 1]
        top = _TOP[ch] * np.exp(rng.gauss(0, 0.07))
        bottom = _BOTTOM[ch] * np.exp(rng.gauss(0, 0.12)) + rng.gauss(0, 0.05)
        hpx = max(6, (top - bottom) * xh)
        k = hpx / im.shape[0]
        wpx = float(np.clip(im.shape[1] * k * np.exp(rng.gauss(0, 0.1)), 0.12 * xh, 2.4 * xh))
        big = ndi.zoom(im, (hpx / im.shape[0], wpx / im.shape[1]), order=1, grid_mode=True, mode="nearest")
        pieces.append((x, big, top * xh))
        x += big.shape[1] + (gap + rng.gauss(0, 0.05)) * xh
        cuts.append(x - 0.5 * gap * xh)
    up = int(2.6 * xh)
    h, w = up + int(1.7 * xh), int(x + 0.8 * xh)
    stack = np.zeros((len(text), h, w), np.float32)
    for i, (px, im, top) in enumerate(pieces):
        r, c = max(0, int(up - top)), max(0, int(px))
        im = im[: h - r, : w - c]
        stack[i, r: r + im.shape[0], c: c + im.shape[1]] = im
    cuts = _between(stack, cuts, up, xh, 0.0)
    lean = rng.gauss(0.05, 0.12)
    return finish(stack, np.array(cuts, np.float32), float(up), xh, lean, rng, nrng)


# -- what to write ------------------------------------------------------------------


class Texts:
    def __init__(self, words):
        self.words = [w.lower() for w in words if 2 <= len(w) <= 11 and w.isalpha() and w.isascii()]
        self.rare = [w for w in self.words if set(w) & set("jqxzkvwbfgpy")]

    def pick(self, rng: random.Random, letters_only=False) -> str:
        w = rng.choice(self.rare if rng.random() < 0.45 else self.words)
        r = rng.random()
        if r < 0.24:
            w = w.capitalize() if rng.random() < 0.4 else rng.choice(UPPER) + w[1:]
        elif r < 0.31:
            w = w[: rng.randint(1, 6)].upper()
        elif r < 0.42:
            w = "".join(rng.choice(DIGITS) for _ in range(rng.randint(1, 5)))
        elif r < 0.46:
            w = "".join(rng.choice(LOWER + UPPER + DIGITS) for _ in range(rng.randint(1, 4)))
        if letters_only:
            return w
        r = rng.random()
        if r < 0.14:
            w += rng.choice(".,.,!?;:'\"")
        elif r < 0.19:
            w = rng.choice("\"('#$@&") + w + rng.choice("\")'%-")
        elif r < 0.23:
            i = rng.randint(0, len(w))
            w = w[:i] + rng.choice("'-/&.") + w[i:]
        elif r < 0.25:
            w = "".join(rng.choice(MARKS) for _ in range(rng.randint(1, 2)))
        return w


__all__ = ["ABOVE", "BELOW", "CHARSET", "ROWS", "Texts", "UNIT", "font_word", "load_nist", "nist_word"]
