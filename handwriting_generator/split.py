"""Lift single letters out of a joined word, and describe the joins between them.

A straight cut would slice through crossbars, the tail of a "y" sweeping under
its neighbour, or an i-dot that drifted right. So only the body of the word is
divided at the cuts. Whatever rises above it or hangs below it goes, whole, to
the letter it grows out of.
"""

from __future__ import annotations

from typing import List, Optional, Sequence, Tuple

import numpy as np
from scipy import ndimage as ndi

NOBODY = 255
_INK = 0.12
_EIGHT = np.ones((3, 3), bool)
_FLOATS = {"i": 3.0, "j": 3.0, "!": 2.0, "?": 2.0, ";": 2.0, ":": 2.0, '"': 2.0, "%": 2.0, "t": 1.5, "T": 1.2, "f": 1.2}


def owners(
    ink: np.ndarray, text: str, cuts: Sequence[float], baseline: float, x_height: float, lean: float,
) -> np.ndarray:
    """For every pixel, the index of the letter its ink belongs to (or ``NOBODY``).

    ``ink`` is coverage in ``[0, 1]``; ``cuts`` are positions on the baseline of
    lines that lean with the writing.
    """
    h, w = ink.shape
    n = len(text)
    out = np.full((h, w), NOBODY, np.uint8)
    mask = ink > _INK
    ys, xs = np.nonzero(mask)
    if not len(xs):
        return out
    upright = xs + 0.5 - lean * (baseline - ys - 0.5)
    column = np.clip(np.searchsorted(np.asarray(cuts[1:-1], np.float64), upright, side="right"), 0, n - 1)
    out[ys, xs] = column
    if n == 1:
        return out
    top = int(round(baseline - 1.15 * x_height))
    bottom = int(round(baseline + 0.15 * x_height))
    centres = 0.5 * (np.asarray(cuts[:-1]) + np.asarray(cuts[1:]))
    if top > 0:
        _claim(out, mask, 0, top, top, text, centres, baseline, x_height, lean, above=True)
    if bottom < h:
        _claim(out, mask, bottom, h, bottom - 1, text, centres, baseline, x_height, lean, above=False)
    return out


def _claim(out, mask, start, stop, edge, text, centres, baseline, x_height, lean, above) -> None:
    """Give each connected piece above (or below) the body to the letter it grows from."""
    zone = mask[start:stop]
    labels, count = ndi.label(zone, _EIGHT)
    if not count:
        return
    owned = out[start:stop]
    # A piece's root is where it meets the body: the body row next to the zone.
    inner = -1 if above else 0
    roots = labels[inner]
    body = out[edge] if 0 <= edge < len(out) else np.full(out.shape[1], NOBODY, np.uint8)
    touching = np.where((roots > 0) & (ndi.maximum_filter1d((body != NOBODY).astype(np.uint8), 3) > 0))[0]
    voters = {}
    for x in touching:
        near = body[max(0, x - 1): x + 2]
        near = near[near != NOBODY]
        if len(near):
            voters.setdefault(int(roots[x]), []).append(int(np.bincount(near).argmax()))
    for i, box in enumerate(ndi.find_objects(labels), start=1):
        piece = labels[box] == i
        here = owned[box]
        votes = voters.get(i)
        if votes:
            letters = sorted(set(votes))
            share = np.bincount(votes, minlength=len(text))
            main = int(share.argmax())
            if len(letters) == 1 or share[main] >= 0.8 * share.sum():
                here[piece] = main
            else:
                # Grows from several letters (touching ascenders): divide by column,
                # but only among those letters.
                allowed = np.array(letters)
                here[piece] = allowed[np.abs(here[piece][:, None].astype(int) - allowed[None]).argmin(1)]
            continue
        ys, xs = np.nonzero(piece)
        y, x = ys.mean() + box[0].start + start, xs.mean() + box[1].start
        upright = x - lean * (baseline - y)
        far = np.abs(centres - upright) / x_height
        if above:
            # A dot or bar that floats free belongs to a letter that has one.
            far = far - np.array([0.35 * _FLOATS.get(c, 0.0) for c in text])
        here[piece] = int(np.argmin(far))


def settle_cuts(
    ink: np.ndarray, cuts: Sequence[float], baseline: float, x_height: float, lean: float,
) -> List[float]:
    """Nudge each split to the thinnest place nearby, usually mid-connector."""
    cuts = [float(c) for c in cuts]
    if len(cuts) < 3:
        return cuts
    cols, left = _upright_columns(ink, baseline, x_height, lean)
    reach = 0.16 * x_height
    out = list(cuts)
    for i in range(1, len(cuts) - 1):
        lo = max(cuts[i] - reach, out[i - 1] + 0.15 * x_height)
        hi = min(cuts[i] + reach, cuts[i + 1] - 0.15 * x_height)
        if hi <= lo:
            continue
        spots = np.arange(lo, hi, max(0.5, x_height / 60))
        amount = np.interp(spots - left, np.arange(len(cols)) + 0.5, cols) / x_height
        away = (spots - cuts[i]) / reach
        out[i] = float(spots[int(np.argmin(amount + 0.12 * away**2))])
    return out


def describe_joins(
    ink: np.ndarray, owner: np.ndarray, cuts: Sequence[float], baseline: float, x_height: float, lean: float,
) -> List[List[float]]:
    """How each letter meets the next: ``[height, slope, thickness]`` or ``[gap]``.

    Two letters are joined when their ink touches. The gap between letters that
    don't is the narrowest space between their outlines, as an eye judges it, so
    an "o" tucked under a "T" counts as close.
    """
    joins: List[List[float]] = []
    sides = [profile(owner == i, baseline, x_height, lean) for i in range(len(cuts) - 1)]
    for i in range(1, len(cuts) - 1):
        left, right = owner == i - 1, owner == i
        ys, xs = np.nonzero(left & ndi.binary_dilation(right, _EIGHT))
        if not len(xs):
            gap = clearance(sides[i - 1][1], sides[i][0])
            joins.append([round(float(np.clip(gap, -0.5, 1.5)), 3)])
            continue
        up = (baseline - ys - 0.5) / x_height
        across = (xs + 0.5 - lean * (baseline - ys - 0.5) - cuts[i]) / x_height
        # Letters may touch twice; the join is the touch nearest the split.
        order = np.argsort(up)
        groups = np.split(order, np.nonzero(np.diff(up[order]) > 0.12)[0] + 1)
        best = min(groups, key=lambda g: abs(float(across[g].mean())) + 0.35 * abs(float(up[g].mean()) - 0.4) - 0.01 * len(g))
        height = float(up[best].mean())
        step = 0.13 * x_height
        before = _centre(ink * left, cuts[i] - step, height, baseline, x_height, lean)
        after = _centre(ink * right, cuts[i] + step, height, baseline, x_height, lean)
        slope = 0.0
        if before is not None and after is not None:
            slope = float(np.clip((after[0] - before[0]) * x_height / (2 * step), -3.0, 3.0))
        spans = [side[1] for side in (before, after) if side is not None]
        thick = min(spans) / np.sqrt(1.0 + slope * slope) if spans else 0.1
        joins.append([round(height, 3), round(slope, 3), round(float(np.clip(thick, 0.02, 1.0)), 3)])
    return joins


# Outline profiles sample the letter's edge every tenth of an x-height.
PROFILE_TOP, PROFILE_ROWS = 2.6, 40


def profile(mask: np.ndarray, baseline: float, x_height: float, lean: float) -> Tuple[np.ndarray, np.ndarray]:
    """Leftmost and rightmost ink at each height, upright, in x-heights.

    Rows without ink are ``+inf`` on the left side and ``-inf`` on the right, so
    they never limit how close two letters may sit.
    """
    left = np.full(PROFILE_ROWS, np.inf)
    right = np.full(PROFILE_ROWS, -np.inf)
    ys, xs = np.nonzero(mask)
    if len(xs):
        up = baseline - ys - 0.5
        row = np.floor((PROFILE_TOP - up / x_height) * 10).astype(np.int64)
        ok = (row >= 0) & (row < PROFILE_ROWS)
        upright = (xs + 0.5 - lean * up) / x_height
        np.minimum.at(left, row[ok], upright[ok])
        np.maximum.at(right, row[ok], upright[ok])
    return left, right


def body(left: np.ndarray, right: np.ndarray) -> Tuple[float, float]:
    """Left and right edge between the baseline and the top of an "x".

    Word spacing is judged here; a swooping tail or a leaning "l" doesn't count.
    """
    a, b = float(left[BODY].min()), float(right[BODY].max())
    return (a, b) if np.isfinite(a) and np.isfinite(b) else (float(left.min()), float(right.max()))


BODY = slice(15, 27)  # profile rows between the baseline and the top of an "x"


def clearance(right_of_first: np.ndarray, left_of_second: np.ndarray, rows: slice = slice(None)) -> float:
    """Narrowest space between two outlines given in the same coordinates."""
    if rows != slice(None):
        a, b = right_of_first[rows], left_of_second[rows]
        if np.isfinite(a).any() and np.isfinite(b).any():
            right_of_first, left_of_second = a, b
    # Strokes a little above or below each other still crowd one another.
    near = ndi.maximum_filter1d(right_of_first, 5, mode="nearest")
    gap = left_of_second - near
    gap = gap[np.isfinite(gap)]
    if len(gap):
        return float(gap.min())
    a, b = right_of_first[np.isfinite(right_of_first)], left_of_second[np.isfinite(left_of_second)]
    return float(b.min() - a.max()) if len(a) and len(b) else 0.2


def _centre(ink, x, height, baseline, x_height, lean) -> Optional[Tuple[float, float]]:
    """Height and vertical extent of the stroke at upright position ``x``."""
    rows = np.arange(ink.shape[0], dtype=np.float64)
    up = baseline - rows - 0.5
    near = np.abs(up / x_height - height) < 0.55
    if not near.any():
        return None
    col = ndi.map_coordinates(ink, [rows[near], x + lean * up[near] - 0.5], order=1, mode="constant")
    best = None
    for a, b in _runs(col > 0.35):
        level = float(up[near][a:b].mean()) / x_height
        if best is None or abs(level - height) < abs(best[0] - height):
            best = (level, (b - a) / x_height)
    return best


def _upright_columns(ink: np.ndarray, baseline: float, x_height: float, lean: float):
    """Ink per column of the word's body after undoing the lean; and column 0's x."""
    h, w = ink.shape
    a, b = max(0, int(baseline - 1.3 * x_height)), min(h, int(baseline + 0.3 * x_height) + 1)
    ys, xs = np.nonzero(ink[a:b] > _INK)
    if not len(xs):
        return np.zeros(w), 0.0
    at = xs + 0.5 - lean * (baseline - (ys + a) - 0.5)
    left = float(np.floor(at.min())) - 2
    cols = np.bincount((at - left).astype(np.int64), weights=ink[a:b][ys, xs])
    return ndi.gaussian_filter1d(cols, 0.6), left


def _runs(on: np.ndarray):
    edge = np.diff(np.r_[0, on.astype(np.int8), 0])
    return list(zip(np.nonzero(edge == 1)[0], np.nonzero(edge == -1)[0]))


__all__ = ["BODY", "NOBODY", "body", "clearance", "describe_joins", "owners", "profile", "settle_cuts"]
