"""Pure-NumPy illumination cleanup & DP valley character/ligature segmentation.

Shared computer-vision primitives used by both:
  * ``passage`` mode in :mod:`.ingest` (natural pangram & word worksheet), and
  * :mod:`.photo_ingest` (arbitrary photos/scans of handwritten notes).

All heavy operations are vectorized 1D cumulative-sum box filters and bounded
Dynamic Programming over word widths (< 10 ms per page, zero OpenCV/SciPy deps).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Sequence, Set, Tuple

import numpy as np

from .coarticulation import COMMON_LIGATURES, expected_char_weight, word_position

MIN_GLYPH_INK_PIXELS = 12
SIDE_BEARING = 0.10  # per-side advance padding as fraction of cap_px
_DOTTED_CHARS = frozenset("ij!?:;\"'")
_LIGATURE_SET: Set[str] = set(COMMON_LIGATURES)


@dataclass
class ExtractedToken:
    """A single character or connected multi-char ligature cropped from a word."""

    token: str
    coverage: np.ndarray  # uint8 mode-L alpha crop (0 = background, 255 = full ink)
    baseline_off: float   # y of writing baseline relative to top of coverage crop
    advance: float        # horizontal pen advance at canonical cap_px scale
    prev_ch: str = ""
    next_ch: str = ""
    pos: str = "solo"
    kind: str = "char"    # "char" or "ligature"
    cut_cost: float = 0.0


def box_blur_2d(arr: np.ndarray, radius: int) -> np.ndarray:
    """Fast O(W*H) separable 2D box filter via cumulative sums."""
    if radius <= 0:
        return arr.astype(np.float32, copy=True)
    f = arr.astype(np.float32)
    k = 2 * radius + 1

    # Horizontal pass
    pad_x = np.pad(f, ((0, 0), (radius + 1, radius)), mode="edge")
    pad_x[:, 0] = 0.0
    cs_x = np.cumsum(pad_x, axis=1)
    hx = (cs_x[:, k:] - cs_x[:, :-k]) / float(k)

    # Vertical pass
    pad_y = np.pad(hx, ((radius + 1, radius), (0, 0)), mode="edge")
    pad_y[0, :] = 0.0
    cs_y = np.cumsum(pad_y, axis=0)
    return (cs_y[k:, :] - cs_y[:-k, :]) / float(k)


def clean_photo_to_ink_alpha(
    gray: np.ndarray,
    *,
    suppress_ruled_lines: bool = True,
) -> np.ndarray:
    """Convert an unevenly lit grayscale handwriting photo into clean ink alpha.

    1. Estimates local paper brightness with a large box blur so phone camera
       vignetting and shadows disappear.
    2. Optionally detects and subtracts wide horizontal notebook rules without
       severing vertical/diagonal pen strokes.
    3. Maps ink darkness smoothly into ``uint8`` coverage ``[0..255]``.
    """
    h, w = gray.shape
    radius = max(18, min(h, w) // 24)
    bg = np.maximum(box_blur_2d(gray, radius), 35.0)
    # Normalized darkness: 0.0 on paper background, positive on dark ink strokes.
    darkness = np.clip((bg - gray.astype(np.float32)) / bg, 0.0, 1.0)

    if suppress_ruled_lines and w >= 64:
        # A ruled line has sustained darkness across a wide horizontal window
        # while being thin vertically. Subtract the wide horizontal running mean
        # where vertical contrast is rule-like.
        h_rad = max(25, w // 18)
        pad = np.pad(darkness, ((0, 0), (h_rad + 1, h_rad)), mode="edge")
        pad[:, 0] = 0.0
        cs = np.cumsum(pad, axis=1)
        k = 2 * h_rad + 1
        horiz_band = (cs[:, k:] - cs[:, :-k]) / float(k)
        # Vertical thickness check: real text rows vary across x; a rule line has
        # uniform floor darkness. Subtract gentle rule baseline floor.
        rule_est = np.minimum(darkness, horiz_band * 1.15)
        # Only suppress where horiz_band is narrow vertically (not a thick header bar).
        v_pad = np.pad(horiz_band, ((4, 3), (0, 0)), mode="edge")
        v_pad[0, :] = 0.0
        v_cs = np.cumsum(v_pad, axis=0)
        v_blur = (v_cs[7:, :] - v_cs[:-7, :]) / 7.0
        rule_mask = np.clip((horiz_band - v_blur * 0.75) * 4.0, 0.0, 1.0)
        darkness = np.clip(darkness - rule_est * np.maximum(0.55, rule_mask), 0.0, 1.0)

    # Adaptive contrast floor: reject paper grain below ~0.13 local contrast.
    low = 0.14
    high = 0.44
    alpha = np.clip((darkness - low) / (high - low) * 255.0, 0.0, 255.0)
    return alpha.astype(np.uint8)


def estimate_word_baseline(alpha: np.ndarray) -> Tuple[float, float]:
    """Estimate ``(baseline_y, est_x_height)`` from a word or line alpha crop.

    Uses horizontal ink-mass cumulative distribution: the writing baseline sits
    at the lower edge of the dense x-height body (~78th-82nd percentile of row
    ink mass), robust against isolated descender loops.
    """
    h, _w = alpha.shape
    if h <= 2:
        return float(h), max(12.0, float(h))
    row_mass = (alpha > 36).sum(axis=1).astype(np.float32)
    total = float(row_mass.sum())
    if total < 4.0:
        return float(h * 0.75), max(12.0, float(h * 0.5))

    active = np.nonzero(row_mass > max(1.0, row_mass.max() * 0.08))[0]
    top_y = float(active[0]) if len(active) else 0.0

    cdf = np.cumsum(row_mass) / total
    # Peak body density row + lower body shoulder
    peak_y = float(np.argmax(row_mass))
    q80_idx = int(np.searchsorted(cdf, 0.82))
    baseline_y = max(peak_y + 2.0, float(min(h - 1, q80_idx)))
    est_cap = max(16.0, (baseline_y - top_y) * 1.28)
    return baseline_y, est_cap


def _clean_crop_and_metric(
    sub_alpha: np.ndarray,
    baseline_in_word: float,
    cap_px: float,
) -> Optional[Tuple[np.ndarray, float, float]]:
    """Tightly crop ``sub_alpha`` to active ink and compute metrics."""
    mask = sub_alpha >= 28
    if int(mask.sum()) < MIN_GLYPH_INK_PIXELS:
        return None
    ys, xs = np.nonzero(mask)
    top, bot = int(ys.min()), int(ys.max())
    left, right = int(xs.min()), int(xs.max())
    crop = sub_alpha[top : bot + 1, left : right + 1].copy()
    baseline_off = float(baseline_in_word - top)
    advance = float((right - left + 1) + 2.0 * SIDE_BEARING * cap_px)
    return crop, baseline_off, advance


def _column_cut_cost(
    alpha: np.ndarray, baseline_y: float, cap_px: float
) -> np.ndarray:
    """Compute per-column normalized ink cut cost in ``[0, 1]`` across width.

    Focuses 75% weight on the x-height core band near the baseline so floating
    ``i``/``j`` dots, wide ``t`` crossbars, and sweeping ``y``/``g`` descender
    loops don't disguise genuine inter-letter gaps. Also allows a 1px diagonal
    jog (minimum in a 3px sliding window at top vs bottom of x-height) to
    accommodate slanted handwriting cleanly.
    """
    h, w = alpha.shape
    norm = max(16.0, cap_px) * 255.0
    core_top = max(0, int(round(baseline_y - 0.52 * cap_px)))
    core_bot = min(h, max(core_top + 2, int(round(baseline_y + 0.06 * cap_px))))

    f = alpha.astype(np.float32)
    full_col = f.sum(axis=0) / norm
    core_col = f[core_top:core_bot, :].sum(axis=0) / (0.58 * norm)

    raw = 0.76 * core_col + 0.24 * full_col
    if w >= 3:
        # Slight local minimum across [x-1, x, x+1] accounts for italic slant.
        slanted = np.minimum(
            raw,
            0.5 * (np.roll(raw, 1) + np.roll(raw, -1)),
        )
        slanted[0] = raw[0]
        slanted[-1] = raw[-1]
        raw = 0.7 * raw + 0.3 * slanted
    return np.clip(raw, 0.0, 1.5)


def segment_word_tokens(
    word_alpha: np.ndarray,
    word_text: str,
    *,
    baseline_y: float,
    cap_px: float,
    max_single_cut_cost: float = 0.16,
    max_ligature_outer_cost: float = 0.14,
    capture_clean_ligatures: bool = True,
) -> List[ExtractedToken]:
    """Segment a single word's ink alpha crop given its known ``word_text``.

    Returns high-confidence single-character crops (annotated with ``prev_ch``,
    ``next_ch``, ``pos``) AND connected/common multi-character ligatures from
    :data:`COMMON_LIGATURES`. Rejects ambiguous mid-stroke cuts instead of
    emitting mangled partial letters.
    """
    text = word_text.strip()
    if not text or word_alpha.size == 0:
        return []

    # Tight horizontal trim to inked word bounds first.
    active_cols = np.nonzero((word_alpha >= 28).sum(axis=0) > 0)[0]
    if len(active_cols) == 0:
        return []
    x_left, x_right = int(active_cols[0]), int(active_cols[-1]) + 1
    alpha = word_alpha[:, x_left:x_right]
    h, w = alpha.shape
    n = len(text)

    if n == 1:
        res = _clean_crop_and_metric(alpha, baseline_y, cap_px)
        if res is None:
            return []
        crop, boff, adv = res
        return [
            ExtractedToken(
                token=text,
                coverage=crop,
                baseline_off=boff,
                advance=adv,
                prev_ch="",
                next_ch="",
                pos="solo",
                kind="char",
                cut_cost=0.0,
            )
        ]

    if w < n * 3:
        return []

    weights = np.array([expected_char_weight(c) for c in text], dtype=np.float32)
    total_wt = float(weights.sum())
    exp_widths = weights / total_wt * float(w)
    cum_targets = np.cumsum(exp_widths)  # cum_targets[k] = target x after char k

    cut_cost = _column_cut_cost(alpha, baseline_y, cap_px)

    # Dynamic Programming for n - 1 internal cut positions 0 < c_1 < ... < c_{n-1} < w.
    min_step = max(2, int(round(0.22 * float(w) / n)))
    inf = 1e9
    dp = np.full((n, w), inf, dtype=np.float64)
    back = np.zeros((n, w), dtype=np.int32)

    # Base case: k = 1 (cut after text[0])
    xs = np.arange(w, dtype=np.float64)
    ew0 = max(float(exp_widths[0]), 5.0)
    valid0 = (xs >= min_step) & (xs <= w - (n - 1) * min_step)
    dp[1, valid0] = (
        5.8 * cut_cost[valid0]
        + 2.2 * ((xs[valid0] - exp_widths[0]) / ew0) ** 2
    )

    for k in range(2, n):
        ew = max(float(exp_widths[k - 1]), 5.0)
        target = float(cum_targets[k - 1])
        lo = k * min_step
        hi = w - (n - k) * min_step
        if lo > hi:
            return []
        for x in range(lo, hi + 1):
            p_lo = max((k - 1) * min_step, int(round(x - 2.4 * ew)))
            p_hi = min(x - min_step, int(round(x - 0.22 * ew)))
            if p_lo > p_hi:
                p_lo = (k - 1) * min_step
                p_hi = x - min_step
            if p_lo > p_hi:
                continue
            prev_xs = np.arange(p_lo, p_hi + 1, dtype=np.float64)
            step_Costs = dp[k - 1, p_lo : p_hi + 1] + 2.2 * (
                ((x - prev_xs) - ew) / ew
            ) ** 2
            best_rel = int(np.argmin(step_Costs))
            dp[k, x] = (
                step_Costs[best_rel]
                + 5.8 * float(cut_cost[x])
                + 1.5 * ((x - target) / max(ew, 7.0)) ** 2
            )
            back[k, x] = p_lo + best_rel

    # Final char k = n - 1 ends at w.
    ew_last = max(float(exp_widths[-1]), 5.0)
    last_lo = (n - 1) * min_step
    last_hi = w - min_step
    if last_lo > last_hi:
        return []
    cand_xs = np.arange(last_lo, last_hi + 1, dtype=np.float64)
    final_scores = dp[n - 1, last_lo : last_hi + 1] + 2.2 * (
        ((w - cand_xs) - ew_last) / ew_last
    ) ** 2
    best_last = last_lo + int(np.argmin(final_scores))
    if final_scores.min() >= inf * 0.5:
        return []

    cuts = [0] * (n + 1)
    cuts[0] = 0
    cuts[n] = w
    cur = best_last
    for k in range(n - 1, 0, -1):
        cuts[k] = int(cur)
        cur = int(back[k, cur])

    out: List[ExtractedToken] = []
    upper_dot_band = max(0, int(round(baseline_y - 0.54 * cap_px)))

    # 1. Extract single characters that pass the boundary cleanliness gate.
    for i, ch in enumerate(text):
        c_l, c_r = cuts[i], cuts[i + 1]
        cost_l = 0.0 if i == 0 else float(cut_cost[c_l])
        cost_r = 0.0 if i + 1 == n else float(cut_cost[c_r])
        worst = max(cost_l, cost_r)
        if worst > max_single_cut_cost:
            continue

        # Widen upper dot zone slightly for dotted chars (i, j, !, ?) so a
        # slightly right-drifted tittle isn't shaved off.
        if ch in _DOTTED_CHARS and upper_dot_band > 0:
            pad_dot = min(6, max(2, int(round(0.08 * cap_px))))
            dl = max(0, c_l - pad_dot)
            dr = min(w, c_r + pad_dot)
            canvas_ch = np.zeros((h, dr - dl), dtype=np.uint8)
            canvas_ch[:upper_dot_band, :] = alpha[:upper_dot_band, dl:dr]
            canvas_ch[upper_dot_band:, (c_l - dl) : (c_r - dl)] = alpha[
                upper_dot_band:, c_l:c_r
            ]
            sub = canvas_ch
        else:
            sub = alpha[:, c_l:c_r]

        res = _clean_crop_and_metric(sub, baseline_y, cap_px)
        if res is None:
            continue
        crop, boff, adv = res
        # Sanity aspect guard: reject wildly wide merged blobs masquerading as 1 char.
        if crop.shape[1] > 2.35 * cap_px and ch not in "mwMW@%":
            continue

        prev_c = text[i - 1] if i > 0 else ""
        next_c = text[i + 1] if i + 1 < n else ""
        out.append(
            ExtractedToken(
                token=ch,
                coverage=crop,
                baseline_off=boff,
                advance=adv,
                prev_ch=prev_c,
                next_ch=next_c,
                pos=word_position(prev_c, next_c),
                kind="char",
                cut_cost=round(worst, 4),
            )
        )

    # 2. Extract intact multi-letter ligatures (2..4 chars in COMMON_LIGATURES).
    for span in (4, 3, 2):
        if n < span:
            continue
        for i in range(0, n - span + 1):
            sub_str = text[i : i + span]
            if sub_str not in _LIGATURE_SET:
                continue
            c_l, c_r = cuts[i], cuts[i + span]
            cost_l = 0.0 if i == 0 else float(cut_cost[c_l])
            cost_r = 0.0 if i + span == n else float(cut_cost[c_r])
            outer_worst = max(cost_l, cost_r)
            if outer_worst > max_ligature_outer_cost:
                continue
            internal_max = max(float(cut_cost[cuts[j]]) for j in range(i + 1, i + span))
            # Keep ligature if strokes actually connect/kiss OR worksheet explicitly asks.
            if not capture_clean_ligatures and internal_max < 0.035:
                continue
            res = _clean_crop_and_metric(alpha[:, c_l:c_r], baseline_y, cap_px)
            if res is None:
                continue
            crop, boff, adv = res
            prev_c = text[i - 1] if i > 0 else ""
            next_c = text[i + span] if i + span < n else ""
            out.append(
                ExtractedToken(
                    token=sub_str,
                    coverage=crop,
                    baseline_off=boff,
                    advance=adv,
                    prev_ch=prev_c,
                    next_ch=next_c,
                    pos=word_position(prev_c, next_c),
                    kind="ligature",
                    cut_cost=round(outer_worst, 4),
                )
            )

    return out
