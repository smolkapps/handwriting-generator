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
_TALL = frozenset("bdfhklt" "ABCDEFGHIJKLMNOPQRSTUVWXYZ" "0123456789" "!?()&@#/$%'\"")
_TAILED = frozenset("fgjpqyz" "GJQYZ" ",;()&@#/$%")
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
    _return_fragments(out, n)
    for i, ch in enumerate(text):
        if not ch.isalnum() and ch != "\0":
            _set_apart(out, ink, i, x_height)
    return out


def _set_apart(out: np.ndarray, ink: np.ndarray, mark: int, x_height: float) -> None:
    """Punctuation is made with the pen lifted, so a mark owns whole specks of ink.

    The last stroke of a word often hangs over the comma after it. No split can
    part them, but only one of the two is connected to the word.
    """
    cols = np.nonzero((out == mark).any(0))[0]
    if not len(cols):
        return
    margin = int(2 * x_height)
    window = (slice(None), slice(max(0, cols[0] - margin), cols[-1] + margin))
    here = out[window]
    cell = here == mark
    for least in (0.35, 0.6):  # the second try sees past a trace of ruling between them
        solid = ink[window] > least
        specks, count = ndi.label(solid, _EIGHT)
        inside = np.bincount(specks[cell], minlength=count + 1)
        inside[0] = 0
        share = inside / np.bincount(specks.ravel(), minlength=count + 1)
        # One tucked right under a tail has only a sliver of its own column.
        small = np.array([False] + [max(b.stop - b.start for b in box) < 0.75 * x_height
                                    for box in ndi.find_objects(specks)])
        whole = (share > 0.5) | (small & (share > 0.1))
        if whole.any():
            break
    else:
        return  # it runs into a letter after all; the split is the best guess
    for k in np.nonzero(inside)[0]:
        speck = specks == k
        if whole[k]:
            here[speck] = mark
        else:
            here[speck & cell] = np.bincount(here[speck & ~cell]).argmax()
    # Its soft edge stays with it, except where that would bridge to the letter.
    edge = ndi.binary_dilation(whole[specks], _EIGHT)
    letters = ndi.binary_dilation((here != mark) & (here != NOBODY), _EIGHT)
    here[cell & ~solid & (letters | ~edge)] = NOBODY


def touches(owner: np.ndarray, i: int, j: int) -> bool:
    """Whether two letters' ink is connected."""
    return bool((ndi.binary_dilation(owner == i, _EIGHT) & (owner == j)).any())


def _roots(piece: np.ndarray, rooted, allowed: np.ndarray, box, inner: int) -> np.ndarray:
    """Mark where each allowed letter's body runs into a piece (letter + 1, else 0)."""
    marks = np.zeros(piece.shape, np.int32)
    for x, letter in rooted:
        marks[inner, x - box[1].start] = letter + 1 if letter in allowed else 0
    return marks


def _reach(piece: np.ndarray, marks: np.ndarray) -> np.ndarray:
    """Give each pixel to the mark it is reached from first, staying on the ink."""
    marks = np.where(piece, marks, 0)
    while True:
        grown = np.where(piece & (marks == 0), ndi.maximum_filter(marks, 3), marks)
        if np.array_equal(grown, marks):
            return np.maximum(grown - 1, 0).astype(np.uint8)
        marks = grown


def _return_fragments(out: np.ndarray, n: int) -> None:
    """Give bits cut off from their letter to the neighbour they're still part of.

    A steep connecting stroke runs nearly along the split and can cross it more
    than once, which leaves slivers of one letter filed under the other.
    """
    for i, box in enumerate(ndi.find_objects((out + 1).astype(np.int32) * (out != NOBODY), n)):
        if box is None:
            continue
        rows = slice(max(0, box[0].start - 1), box[0].stop + 1)
        cols = slice(max(0, box[1].start - 1), box[1].stop + 1)
        here = out[rows, cols]
        labels, count = ndi.label(here == i, _EIGHT)
        if count < 2:
            continue
        sizes = np.bincount(labels.ravel(), minlength=count + 1)
        sizes[0] = 0
        for k in np.nonzero((sizes > 0) & (sizes < 0.4 * sizes.max()))[0]:
            piece = labels == k
            around = here[ndi.binary_dilation(piece, _EIGHT) & ~piece]
            around = around[(around != NOBODY) & (around != i)]
            if len(around):
                here[piece] = np.bincount(around).argmax()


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
    voters: dict = {}
    rooted: dict = {}
    for x in touching:
        near = body[max(0, x - 1): x + 2]
        near = near[near != NOBODY]
        if len(near):
            letter = int(np.bincount(near).argmax())
            voters.setdefault(int(roots[x]), []).append(letter)
            rooted.setdefault(int(roots[x]), []).append((int(x), letter))
    for i, box in enumerate(ndi.find_objects(labels), start=1):
        piece = labels[box] == i
        here = owned[box]
        votes = voters.get(i)
        if votes:
            share = np.bincount(votes, minlength=len(text)).astype(float)
            fits = _TALL if above else _TAILED
            likely = [i for i in np.nonzero(share)[0] if text[i] in fits]
            allowed = np.array(likely or np.nonzero(share)[0])
            tip = box[0].start + start if above else box[0].stop + start
            if not likely and abs(baseline - tip) > (1.75 if above else 0.6) * x_height:
                here[piece] = NOBODY  # a loop from the next line, touching this one
                continue
            if len(allowed) == 1:
                # Only one of them is a letter that reaches up (or down) here.
                here[piece] = allowed[0]
            else:
                # Several do, as when a crossbar touches the next loop. Follow the
                # strokes out from each letter's own body to see whose is whose.
                here[piece] = _reach(piece, _roots(piece, rooted.get(i, ()), allowed, box, inner))[piece]
            continue
        ys, xs = np.nonzero(piece)
        y, x = ys.mean() + box[0].start + start, xs.mean() + box[1].start
        upright = x - lean * (baseline - y)
        far = np.abs(centres - upright) / x_height
        if above:
            # A dot or bar that floats free belongs to a letter that has one.
            far = far - np.array([0.35 * _FLOATS.get(c, 0.0) for c in text])
        nearest = int(np.argmin(far))
        reaches = text[nearest] in _FLOATS or text[nearest] in _TALL if above else text[nearest] in _TAILED
        here[piece] = nearest if reaches else NOBODY


_PARTS = frozenset("ij!?:;%\"=")  # letters made of pieces that don't touch


def drop_crumbs(owner: np.ndarray, text: str, baseline: float, x_height: float, pen: float) -> None:
    """Disown bits that can't belong to their letter: tails from the line above,
    stray dots, leftovers of ruling. Strokes that nearly touch are kept.
    """
    near = max(1, int(round(0.16 * x_height)))
    top, bottom = baseline - 1.2 * x_height, baseline + 0.15 * x_height
    for i, box in enumerate(ndi.find_objects((owner + 1).astype(np.int32) * (owner != NOBODY), len(text))):
        if box is None or text[i] == "\0":
            continue
        here = owner[box]
        labels, count = ndi.label(here == i, _EIGHT)
        if count < 2:
            continue
        sizes = np.bincount(labels.ravel(), minlength=count + 1)
        on_line = labels[max(0, int(top) - box[0].start): max(0, int(bottom) - box[0].start)]
        body = np.bincount(on_line.ravel(), minlength=count + 1)
        sizes[0] = body[0] = 0
        # The letter is what sits on the line, however big a stranger's loop is.
        most = int(np.argmax(body if body.any() else sizes))
        close = ndi.binary_dilation(labels == most, _EIGHT, iterations=near)
        for k in range(1, count + 1):
            if k == most:
                continue
            piece = labels == k
            rows, cols = np.nonzero(piece.any(1))[0], np.nonzero(piece.any(0))[0]
            up = (baseline - (rows.mean() + box[0].start)) / x_height
            if text[i] in _PARTS:
                if -0.6 < up < 2.6:
                    continue
            elif (piece & close).any():
                speck = sizes[k] < 0.5 * pen * pen
                rule = rows[-1] - rows[0] + 1 < 0.6 * pen and cols[-1] - cols[0] > 3 * pen
                below = rows[0] + box[0].start > baseline and text[i] not in _TAILED
                if not (speck or below or (rule and text[i].isalnum())):
                    continue
            here[piece] = NOBODY


def shape(ink: np.ndarray, baseline: float, x_height: float, lean: float) -> List[float]:
    """Eight numbers that sum up one letter's form, upright and size-independent."""
    ys, xs = np.nonzero(ink > 0.3)
    if not len(xs):
        return [0.0] * 8
    up = (baseline - ys - 0.5) / x_height
    across = (xs + 0.5) / x_height - lean * up
    left, wide = across.min(), max(1e-3, float(np.ptp(across)))
    return [wide, float(up.max()), float(up.min()), len(xs) / x_height**2 * 10.0,
            float((across.mean() - left) / wide), float(up.mean()), float(across.std()), float(up.std())]


def settle_cuts(
    ink: np.ndarray, cuts: Sequence[float], baseline: float, x_height: float, lean: float,
) -> List[float]:
    """Nudge each split to the cleanest place nearby, usually mid-connector.

    Cleanest means crossing one thin stroke, or none. Crossing two would slice
    into a letter, such as the left side of an "a" or "e".
    """
    cuts = [float(c) for c in cuts]
    if len(cuts) < 3:
        return cuts
    amount, strokes, left = _upright_columns(ink, baseline, x_height, lean)
    reach, out = 0.3 * x_height, list(cuts)
    for i in range(1, len(cuts) - 1):
        lo = max(cuts[i] - reach, out[i - 1] + 0.15 * x_height)
        hi = min(cuts[i] + reach, cuts[i + 1] - 0.15 * x_height)
        if hi <= lo:
            continue
        spots = np.arange(lo, hi, max(0.5, x_height / 60))
        at = np.clip(np.round(spots - left - 0.5).astype(np.int64), 0, len(amount) - 1)
        away = (spots - cuts[i]) / reach
        price = amount[at] / x_height + 0.12 * np.maximum(strokes[at] - 1.0, 0.0) + 0.16 * away**2
        out[i] = float(spots[int(np.argmin(price))])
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
    """For each upright column of the body: ink, strokes crossed, and column 0's x."""
    a, b = max(0, int(baseline - 1.3 * x_height)), min(ink.shape[0], int(baseline + 0.3 * x_height) + 1)
    body_ink = ink[a:b]
    up = baseline - np.arange(a, b) - 0.5
    moves = lean * up
    left = -int(np.ceil(max(0.0, moves.max(initial=0.0)))) - 1
    width = ink.shape[1] + int(np.ceil(np.abs(moves).max(initial=0.0))) * 2 + 3
    upright = np.zeros((b - a, width), np.float32)
    at = np.arange(ink.shape[1])
    for r in range(b - a):
        x = np.round(at - moves[r]).astype(np.int64) - left
        ok = (x >= 0) & (x < width)
        upright[r, x[ok]] = body_ink[r, ok]
    on = upright > 0.35
    strokes = (on[1:] & ~on[:-1]).sum(0) + on[0]
    return ndi.gaussian_filter1d(upright.sum(0), 0.6), ndi.maximum_filter1d(strokes, 3).astype(float), float(left)


def _runs(on: np.ndarray):
    edge = np.diff(np.r_[0, on.astype(np.int8), 0])
    return list(zip(np.nonzero(edge == 1)[0], np.nonzero(edge == -1)[0]))


__all__ = ["BODY", "NOBODY", "body", "clearance", "describe_joins", "drop_crumbs", "owners", "profile", "settle_cuts", "shape", "touches"]
