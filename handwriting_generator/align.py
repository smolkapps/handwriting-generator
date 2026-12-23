"""Match known text to ink: which stretch of the line is which letter.

This is the forced alignment used in speech recognition, pointed at ink. The
letter model says how much any stretch looks like each letter and how likely a
letter is to end at each point; dynamic programming then finds the one way of
splitting the whole line that explains the text best. Joined writing needs no
gaps between letters for this to work, and one odd letter can't push the rest
out of step because every other letter pulls the splits back into place.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

import numpy as np
from PIL import Image

from .letters import ABOVE, JUNK, LetterModel, ROWS, Reading, UNIT

MAX_LETTER = 3.4 * UNIT
CUT_WEIGHT = 0.8
SKIP_INK = 2.3  # cost per x-height of ink that belongs to no letter
SKIP_LETTER = 2.6  # cost per letter of text that was never written
_BIG = 1e9


@dataclass
class View:
    """A line as the model sees it: upright, level, ``UNIT`` pixels per x-height."""

    image: np.ndarray
    baseline: float  # in source pixels
    x_height: float
    lean: float
    offset: float

    def to_source(self, x: np.ndarray) -> np.ndarray:
        """View position to source x, measured where the baseline is."""
        return (np.asarray(x, np.float64) - self.offset) * self.x_height / UNIT


def look(alpha: np.ndarray, baseline: float, x_height: float, lean: float) -> View:
    """Resample ink into the model's view, averaging rather than skipping pixels."""
    h, w = alpha.shape
    im, kx, ky = Image.fromarray(alpha.astype(np.float32)), 1.0, 1.0
    if x_height > 36:
        size = (max(1, round(w * 32 / x_height)), max(1, round(h * 32 / x_height)))
        im = im.resize(size, Image.BOX)
        kx, ky = size[0] / w, size[1] / h
    s = UNIT / x_height
    level = ABOVE + 0.35
    left = min(0.0, -lean * baseline, lean * (h - baseline))
    right = w + max(0.0, -lean * baseline, lean * (h - baseline))
    offset = 6.0 - left * s
    width = int(np.ceil((right - left) * s)) + 12
    fine = 3
    step = 1.0 / (fine * s)
    matrix = (kx * step, -kx * lean * step, kx * (lean * level / s - offset / s),
              0.0, ky * step, ky * (baseline - level / s))
    big = im.transform((width * fine, ROWS * fine), Image.AFFINE, matrix, Image.BILINEAR)
    img = np.asarray(big).reshape(ROWS, fine, width, fine).mean((1, 3))
    return View(np.clip(img, 0.0, 1.0), baseline, x_height, lean, offset)


@dataclass
class Match:
    """Where one word of the text was found."""

    text: str
    index: int
    cuts: np.ndarray  # len(text) + 1 positions in view pixels
    scores: np.ndarray  # how much each piece looks like its letter, 0..1
    joined: np.ndarray  # log-probability of each interior split
    cost: float


def align(
    reading: Reading, view: np.ndarray, words: Sequence[str], band: Optional[float] = None,
) -> Tuple[List[Optional[Match]], float]:
    """Find each of ``words`` in the line, in order. Missing words give ``None``.

    ``band`` (a share of the whole length) limits how far a word may stray from
    where an even pace would put it, which keeps whole pages quick.
    """
    model = reading.model
    xs, ink = _split_points(reading, view)
    if len(xs) < 2 or not words:
        return [None] * len(words), _BIG
    a, b, starts = _pieces(xs)
    looks = reading.pieces(xs[a], xs[b])
    split = -CUT_WEIGHT * reading.cuts(xs)
    mass = np.interp(xs, np.arange(view.shape[1] + 1), np.concatenate([[0.0], np.cumsum(ink)])) / UNIT
    letter_cost = _letter_costs(model, looks, {c for w in words for c in w})
    split_mid, split_end = split[b], 0.35 * split[b]
    gap_a, gap_b, gap_ink, gap_width, gap_starts = _gaps(xs, mass)
    gap_cost = 6.0 * gap_ink + 2.2 * np.maximum(0.0, 0.55 - gap_width) / 0.55
    lift_cost = 6.0 * gap_ink + 0.3 * gap_width

    n = len(xs)
    total_letters = sum(len(w) + 0.6 for w in words)
    done = 0.0
    window = (0, n)
    # best[j]: cheapest way to have placed every word so far with ink up to xs[j] used.
    best = SKIP_INK * mass
    # How each best way got there, to be followed back from the end.
    before: List[np.ndarray] = []
    inside: List[List[Tuple[np.ndarray, Optional[np.ndarray]]]] = []
    absent: List[np.ndarray] = []
    spaced: List[np.ndarray] = []
    for k, word in enumerate(words):
        if k:
            # Close the previous word: cross a gap in the ink, or drop stray ink.
            over, back = _step(best, gap_a, gap_b, gap_cost, gap_starts, n)
            spaced.append(back)
            entry = np.minimum(over, _BIG)
        else:
            entry = best
            spaced.append(np.arange(n, dtype=np.int32))
        entry_from = np.arange(n, dtype=np.int32)
        running = np.minimum.accumulate(entry - SKIP_INK * mass)
        dropped = running + SKIP_INK * mass + 1.5
        better = dropped < entry - 1e-9
        origin = _running_argmin(entry - SKIP_INK * mass)
        entry = np.where(better, dropped, entry)
        entry_from = np.where(better, origin, entry_from)
        before.append(entry_from)
        cur, steps = entry, []
        if band is not None:
            pace = mass[-1] * done / total_letters
            reach = band * mass[-1] + 25.0
            window = (int(np.searchsorted(mass, pace - reach)), int(np.searchsorted(mass, pace + reach, "right")))
            done += len(word) + 0.6
        for i, ch in enumerate(word):
            lift = None
            if i and not (ch.isalnum() and word[i - 1].isalnum()):
                # A comma may stand well clear of its word.
                cur, lift = _step(cur, gap_a, gap_b, lift_cost, gap_starts, n)
            cost = letter_cost[ch] + (split_mid if i + 1 < len(word) else split_end)
            cur, back = _step(cur, a, b, cost, starts, n, window)
            steps.append((back, lift))
        skipped = entry + SKIP_LETTER * len(word) + 1.0
        absent.append(skipped < cur)
        inside.append(steps)
        best = np.minimum(skipped, cur)
    tail = best + SKIP_INK * (mass[-1] - mass)
    end = int(np.argmin(tail))
    total = float(tail[end])

    found: List[Optional[Match]] = [None] * len(words)
    j = end
    for k in range(len(words) - 1, -1, -1):
        word, steps = words[k], inside[k]
        if absent[k][j]:
            j = int(before[k][j])
        else:
            begins, ends = [], []
            for back, lift in reversed(steps):
                ends.append(j)
                j = int(back[j])
                begins.append(j)
                if lift is not None:
                    j = int(lift[j])
            begin, end = xs[begins[::-1]].astype(np.float64), xs[ends[::-1]].astype(np.float64)
            cuts = np.r_[begin[0], 0.5 * (end[:-1] + begin[1:]), end[-1]]
            scores = model.likeness(reading.pieces(begin, end), word)
            found[k] = Match(word, k, cuts, scores, reading.cuts(cuts[1:-1]) if len(word) > 1 else np.zeros(0),
                             float(-np.log(np.maximum(scores, 1e-6)).mean()))
            j = int(before[k][j])
        if k:
            j = int(spaced[k][j])
    return found, total


def fit_view(
    model: LetterModel, alpha: np.ndarray, lean: float, guesses: Sequence[Tuple[float, float]], enough: float = 0.0,
) -> Tuple[View, Reading, float]:
    """Pick the size and baseline at which the ink looks most like letters at all.

    Needs no text, so it works before we know which words are on which line. Stops
    at the first guess costing no more than ``enough``.
    """
    best = None
    for base, height in guesses:
        view = look(alpha, base, height, lean)
        reading = model.read(view.image)
        cost = _any_letters(reading, view.image)
        if best is None or cost < best[2]:
            best = (view, reading, cost)
        if cost <= enough:
            break
    return best


def _any_letters(reading: Reading, view: np.ndarray) -> float:
    """Average cost per letter of the best reading as *some* string of letters."""
    xs, ink = _split_points(reading, view)
    if len(xs) < 2:
        return _BIG
    a, b, starts = _pieces(xs)
    looks = reading.pieces(xs[a], xs[b])
    letter = np.minimum(-looks[:, :JUNK].max(1), 9.0) - CUT_WEIGHT * reading.cuts(xs)[b]
    mass = np.interp(xs, np.arange(view.shape[1] + 1), np.concatenate([[0.0], np.cumsum(ink)])) / UNIT
    total, count = np.full(len(xs), _BIG), np.zeros(len(xs))
    total[0] = 0.0
    for j in range(1, len(xs)):
        k = slice(starts[j], starts[j + 1])
        if k.stop > k.start:
            v = total[a[k]] + letter[k]
            i = int(np.argmin(v))
            total[j], count[j] = v[i], count[a[k][i]] + 1
        gap = total[j - 1] + SKIP_INK * (mass[j] - mass[j - 1])
        if gap < total[j]:
            total[j], count[j] = gap, count[j - 1]
    return float(total[-1] / max(1.0, count[-1]))


def read_line(
    model: LetterModel, alpha: np.ndarray, words: Sequence[str], lean: float,
    guesses: Sequence[Tuple[float, float]], usual: Optional[float] = None, rounds: int = 3, good: float = 0.75,
) -> Tuple[View, List[Optional[Match]], float]:
    """Align ``words`` to a line whose size and baseline are only roughly known.

    ``guesses`` are possible ``(baseline, x_height)`` pairs; the wrong size makes
    letters unrecognisable, so the cheapest reading wins. The size and baseline are
    then measured from the letters it found, which is far more exact than the score:
    letters are still readable half as big again, but any sound reading, whatever
    size it started from, measures the same. ``usual`` is the size this person tends
    to write at, which settles words like "over" that have no tall letters to go by.

    Returns the view, the matches, and the average cost per letter (under about 1
    is a sound reading).
    """
    letters = max(1, sum(len(w) for w in words))

    def price(view: View, total: float) -> float:
        return total / letters + (0.0 if usual is None else 0.9 * abs(np.log(view.x_height / usual)))

    def read(base: float, height: float) -> Tuple[float, View, List[Optional[Match]]]:
        view = look(alpha, base, height, lean)
        found, total = align(model.read(view.image), view.image, words)
        return price(view, total), view, found

    tried = []
    for base, height in guesses:
        tried.append(read(base, height))
        if tried[-1][0] < good:
            break
    tried.sort(key=lambda t: t[0])
    best = tried[0]
    for start in tried[:2]:
        now = start
        for _ in range(rounds):
            cost, view, found = now
            fixed = _remeasure(model, view, found)
            if fixed is None or (abs(fixed[0] - view.baseline) < 0.03 * view.x_height
                                 and abs(fixed[1] / view.x_height - 1) < 0.03):
                break
            then = read(*fixed)
            if then[0] > cost + 0.35:
                break  # the measurement was off: these aren't the letters it took them for
            now = then
        if now[0] < best[0] + 0.35 and (now is not start or now[0] < best[0]):
            best = now
        if best[0] < good:
            break
    return best[1], best[2], best[0]


def _remeasure(model: LetterModel, view: View, found: Sequence[Optional[Match]]) -> Optional[Tuple[float, float]]:
    """Better ``(baseline, x_height)`` from where recognised letters really sit."""
    rows, where, weight = [], [], []
    for m in found:
        if m is None:
            continue
        for i, ch in enumerate(m.text):
            k = model.index.get(ch)
            a, b = int(round(m.cuts[i])), int(round(m.cuts[i + 1]))
            if k is None or b - a < 2 or m.scores[i] < 0.15:
                continue
            for name in ("top", "bottom"):
                level = view.image[:, a:b].max(1)
                if float(model.w[name + "_spread"][k]) < 0.12:
                    # Letters that always end at the same height say the most about
                    # size, so keep a neighbour's loop out: look down their middle.
                    side = int(round(0.22 * (b - a)))
                    level = view.image[:, a + side: b - side].max(1)
                edge = _ink_edge(level, name == "top")
                if edge is None:
                    continue
                rows.append(ABOVE + 0.35 - edge)
                where.append(float(model.w[name][k]))
                weight.append(m.scores[i] / (0.05 + float(model.w[name + "_spread"][k])) ** 2)
    if len(rows) < 4:
        return None
    y, x, w = np.array(rows), np.array(where), np.array(weight)
    for _ in range(4):
        sw = np.sqrt(w)
        (scale, shift), *_ = np.linalg.lstsq(np.stack([x, np.ones_like(x)], 1) * sw[:, None], y * sw, rcond=None)
        off = np.abs(y - scale * x - shift)
        w = np.array(weight) / (1.0 + (off / 1.0) ** 2)
    if not 0.35 * UNIT < scale < 2.8 * UNIT:
        return None
    k = view.x_height / UNIT
    return view.baseline - shift * k, scale * k


def _ink_edge(level: np.ndarray, top: bool) -> Optional[float]:
    """Row where ink starts from above (or ends below), to a fraction of a pixel."""
    inked = np.nonzero(level > 0.45)[0]
    if len(inked) < 2 or inked[0] == 0 or inked[-1] == ROWS - 1:
        return None
    r = inked[0] if top else inked[-1]
    beyond = level[r - 1] if top else level[r + 1]
    part = (level[r] - 0.45) / max(1e-3, level[r] - beyond)
    return float(r + 0.5 - part if top else r + 0.5 + part)


def _split_points(reading: Reading, view: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """Places worth considering as a split: likely ones, gap edges, and a few between."""
    width = view.shape[1]
    ink = (view[ABOVE - 20: ABOVE + 10] > 0.3).any(0).astype(np.float64)
    inked = np.nonzero(ink)[0]
    if not len(inked):
        return np.zeros(0), ink
    lo, hi = max(0, inked[0] - 1), min(width, inked[-1] + 2)
    grid = np.arange(lo, hi + 1)
    likely = reading.cuts(grid)
    peak = np.r_[True, likely[1:] >= likely[:-1]] & np.r_[likely[:-1] >= likely[1:], True]
    edge = np.zeros(len(grid), bool)
    change = np.nonzero(np.diff(ink))[0] + 1
    edge[np.clip(change - lo, 0, len(grid) - 1)] = True
    blank = np.interp(grid, np.arange(width) + 0.5, ink) < 0.05
    keep = (peak & ~blank) | edge
    keep[[0, -1]] = True
    chosen = [int(grid[0])]
    for x, k in zip(grid[1:], keep[1:]):
        if k or (x - chosen[-1] >= 3 and not blank[x - lo]):
            chosen.append(int(x))
    return np.array(chosen, np.float64), ink


def _pieces(xs: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Every plausible letter-sized stretch, grouped by where it ends."""
    a, b, starts = [], [], np.zeros(len(xs) + 1, np.int64)
    first = 0
    for j in range(len(xs)):
        while xs[j] - xs[first] > MAX_LETTER:
            first += 1
        k = np.arange(first, j)
        k = k[xs[j] - xs[k] >= 1.0]
        a.append(k)
        b.append(np.full(len(k), j))
        starts[j + 1] = starts[j] + len(k)
    return np.concatenate(a).astype(np.int64), np.concatenate(b).astype(np.int64), starts


def _gaps(xs: np.ndarray, mass: np.ndarray):
    """Stretches with little or no ink, with the ink in each and its width."""
    a, b, inks, widths, starts = [], [], [], [], np.zeros(len(xs) + 1, np.int64)
    for j in range(len(xs)):
        k = np.arange(max(0, j - 14), j + 1)
        ink = mass[j] - mass[k]
        wide = (xs[j] - xs[k]) / UNIT
        ok = ink < 0.45
        a.append(k[ok])
        b.append(np.full(len(a[-1]), j))
        inks.append(ink[ok])
        widths.append(wide[ok])
        starts[j + 1] = starts[j] + len(a[-1])
    return np.concatenate(a), np.concatenate(b), np.concatenate(inks), np.concatenate(widths), starts


def _letter_costs(model: LetterModel, looks: np.ndarray, chars):
    junk = -np.log1p(-np.minimum(np.exp(looks[:, JUNK]), 1 - 1e-6)) + 2.0
    out = {}
    for ch in chars:
        out[ch] = np.minimum(-model.looks_like(looks, ch) if ch in model.index else junk, 9.0)
    return out


def _step(best, a, b, cost, starts, n: int, window: Optional[Tuple[int, int]] = None):
    """One dynamic-programming step: cheapest arrival at every split point."""
    lo, hi = window or (0, n)
    out, back = np.full(n, _BIG), np.zeros(n, np.int32)
    s0, s1 = int(starts[lo]), int(starts[hi])
    if s1 <= s0:
        return out, back
    value = best[a[s0:s1]] + cost[s0:s1]
    here = np.arange(lo, hi)
    has = here[starts[lo + 1: hi + 1] > starts[lo:hi]]
    first = starts[has] - s0
    low = np.minimum.reduceat(value, first)
    group = np.repeat(low, np.diff(np.r_[first, s1 - s0]))
    hit = np.nonzero(value == group)[0]
    where, at = np.unique(b[s0:s1][hit], return_index=True)
    out[has] = np.minimum(low, _BIG)
    back[where] = a[s0:s1][hit[at]]
    return out, back


def _running_argmin(v: np.ndarray) -> np.ndarray:
    low = np.minimum.accumulate(v)
    fresh = np.r_[True, v[1:] < low[:-1]]
    return np.maximum.accumulate(np.where(fresh, np.arange(len(v)), 0)).astype(np.int32)


__all__ = ["Match", "View", "align", "fit_view", "look", "read_line"]
