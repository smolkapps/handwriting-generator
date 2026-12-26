"""Get clean ink out of a photo, and the lines of writing out of the ink.

Everything here works on plain arrays. ``alpha`` always means ink coverage:
0.0 is bare paper, 1.0 is solid ink, whatever pen, paper or light was used.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Tuple

import numpy as np
from PIL import Image
from scipy import ndimage as ndi

from .errors import UnreadableImage

_PITCH = 110.0


def ink_from_photo(gray: np.ndarray) -> np.ndarray:
    """Turn an unevenly lit greyscale photo into ink coverage in ``[0, 1]``."""
    darkness = _remove_lighting(gray)
    solid, faint = _ink_levels(darkness)
    alpha = np.clip((darkness - faint) / (solid - faint), 0.0, 1.0).astype(np.float32)
    alpha = _drop_ruling(alpha, darkness, faint, solid)
    return _drop_specks_and_edges(alpha)


def pen_width(alpha: np.ndarray) -> float:
    """Typical stroke width in pixels, from the widest point across each stroke."""
    mask = alpha > 0.5
    if not mask.any():
        return 0.0
    depth = ndi.distance_transform_edt(np.pad(mask, 1))
    ridge = depth[(depth >= ndi.maximum_filter(depth, 3)) & (depth > 0)]
    return float(2.0 * np.median(ridge)) if ridge.size else 1.0


def lean(alpha: np.ndarray, low: float = -0.5, high: float = 1.3) -> float:
    """How far the writing leans: pixels right per pixel up (0 is upright).

    Undoing the right amount of lean stacks the downstrokes into sharp columns,
    so the answer is the shear that makes the column totals most uneven.
    """
    ys, xs = np.nonzero(alpha > 0.4)
    if len(xs) < 30:
        return 0.0
    if len(xs) > 60_000:
        keep = np.linspace(0, len(xs) - 1, 60_000).astype(int)
        ys, xs = ys[keep], xs[keep]
    up = (alpha.shape[0] - ys).astype(np.float32)
    h = alpha.shape[0]

    def sharpness(shear: float) -> float:
        cols = (xs - shear * up + 1.5 * h).astype(np.int64)
        counts = ndi.gaussian_filter1d(np.bincount(np.maximum(cols, 0)).astype(np.float32), 0.7)
        return float((counts**2).sum())

    grid = np.arange(low, high + 1e-6, 0.05)
    coarse = np.array([sharpness(s) for s in grid])
    # Mild preference for ordinary slants, so a few odd strokes can't win.
    coarse *= 1.0 - 0.06 * np.abs(grid - 0.25)
    best = float(grid[int(np.argmax(coarse))])
    fine = np.arange(best - 0.05, best + 0.051, 0.01)
    return float(fine[int(np.argmax([sharpness(s) for s in fine]))])


def shear(alpha: np.ndarray, amount: float, baseline: float) -> Tuple[np.ndarray, float]:
    """Stand leaning writing upright (or lean it) about its baseline.

    A point on the baseline stays put; one ``k`` pixels above it moves left by
    ``amount * k``. Returns the new image and how far x coordinates shifted.
    """
    h, w = alpha.shape
    if abs(amount) < 1e-4:
        return alpha, 0.0
    moves = amount * (np.array([0.0, float(h)]) - baseline)
    left = int(np.ceil(max(0.0, -moves.min()))) + 1
    right = int(np.ceil(max(0.0, moves.max()))) + 1
    out_w = w + left + right
    # Pillow's affine maps output pixel centres back to the source.
    matrix = (1.0, -amount, -left + amount * baseline, 0.0, 1.0, 0.0)
    im = Image.fromarray(alpha.astype(np.float32))
    return np.asarray(im.transform((out_w, h), Image.AFFINE, matrix, Image.BILINEAR)), float(left)


# -- light, levels, ruling, specks ----------------------------------------------


def _remove_lighting(gray: np.ndarray) -> np.ndarray:
    """Darkness relative to the paper around each pixel, so shadows vanish."""
    h, w = gray.shape
    if min(h, w) < 16:
        raise UnreadableImage("That photo is too small to contain writing.")
    step = max(1, int(round(max(h, w) / 700)))
    small = np.asarray(
        Image.fromarray(gray).resize((max(8, w // step), max(8, h // step)), Image.BOX),
        dtype=np.float32,
    )
    # Closing with a window wider than any pen stroke replaces ink with the
    # paper next to it; the median keeps glare and grain from setting the level.
    size = max(5, min(small.shape) // 18) | 1
    paper = ndi.grey_closing(ndi.median_filter(small, 3), size=(size, size))
    paper = ndi.gaussian_filter(paper, size / 2.0)
    paper = np.asarray(Image.fromarray(paper).resize((w, h), Image.BICUBIC))
    return np.clip(1.0 - gray.astype(np.float32) / np.maximum(paper, 24.0), 0.0, 1.0)


def _ink_levels(darkness: np.ndarray) -> Tuple[float, float]:
    """Darkness of solid ink and of the faintest thing worth calling ink."""
    grain = darkness[:: max(1, darkness.shape[0] // 900), :: max(1, darkness.shape[1] // 900)]
    centre = float(np.median(grain))
    spread = float(np.median(np.abs(grain - centre))) * 1.4826
    noise = centre + max(0.03, 5.0 * spread)
    marks = grain[grain > noise]
    if marks.size < 40:
        raise UnreadableImage("No writing was found. Use a dark pen and even light.")
    hist, edges = np.histogram(marks, bins=128, range=(noise, 1.0))
    split = edges[_otsu(hist)]
    solid = float(np.median(marks[marks >= split])) if (marks >= split).any() else float(marks.max())
    if solid < 0.12:
        raise UnreadableImage("The writing is too faint to read. Use a darker pen or better light.")
    return 0.85 * solid, max(noise, 0.28 * solid)


def _otsu(hist: np.ndarray) -> int:
    p = hist.astype(np.float64) / max(1, hist.sum())
    x = np.arange(len(p))
    w0 = np.cumsum(p)
    m0 = np.cumsum(p * x)
    with np.errstate(divide="ignore", invalid="ignore"):
        between = (m0[-1] * w0 - m0) ** 2 / (w0 * (1.0 - w0))
    return int(np.nanargmax(np.where(np.isfinite(between), between, 0.0)))


def _drop_ruling(alpha: np.ndarray, darkness: np.ndarray, faint: float, solid: float) -> np.ndarray:
    """Take out notebook lines without taking the letters that sit on them.

    Printed lines are nearly always paler than a pen. So each line is removed at
    its own darkness: anything clearly darker along it is handwriting and stays.
    Where the two are equally dark, only strokes that carry on past the line do.
    """
    h, w = alpha.shape
    anything = darkness > 0.6 * faint
    out = alpha
    for axis, extent in ((1, w), (0, h)):
        run = max(40, extent // 36)
        # Bridge small breaks, then keep only what runs on for a good distance.
        long = ndi.minimum_filter1d(ndi.maximum_filter1d(anything, 7, axis), 7, axis)
        long = ndi.maximum_filter1d(ndi.minimum_filter1d(long, run, axis), run, axis)
        labels, count = ndi.label(long, np.ones((3, 3)))
        if not count:
            continue
        level = np.zeros(count + 1, np.float32)
        thick = 1.0
        # Long for the picture isn't enough: in a photo of one line of writing the
        # stems of "h" and "l" are too. It must also be long next to the writing.
        longest_stroke = 4.0 * _writing_height((alpha > 0.4) & ~long)
        for i, box in enumerate(ndi.find_objects(labels), start=1):
            length = box[axis].stop - box[axis].start
            if length < max(0.25 * extent, longest_stroke):
                continue
            piece = labels[box] == i
            deep = piece.sum() / length
            # A ruled line crosses much of the page and stays thin all the way.
            if deep < max(6.0, 0.008 * max(h, w)):
                level[i] = max(1e-3, float(np.percentile(darkness[box][piece], 40)))
                thick = max(thick, deep)
        if not level.any():
            continue
        depth = int(np.ceil(thick)) + 2
        mask = level[labels]
        mask = ndi.maximum_filter1d(mask, 3, 0) if axis == 1 else ndi.maximum_filter1d(mask, 3, 1)
        ruled = mask > 0
        floor = mask + 0.3 * np.maximum(solid - mask, 0.0)
        with np.errstate(divide="ignore", invalid="ignore"):
            above_line = np.clip((darkness - floor) / np.maximum(solid - floor, 0.02), 0.0, 1.0)
        bare = np.where(ruled, 0.0, out)
        size = (depth + 3, 1) if axis == 1 else (1, depth + 3)
        crossing = ndi.grey_closing(bare, size=size)
        paler = mask < 0.75 * solid
        kept = np.where(paler, np.maximum(above_line, np.minimum(crossing, out) * (out > 0.35)), np.minimum(crossing, out))
        out = np.where(ruled, kept, out).astype(np.float32)
        # What's left lying entirely along a line is the line, not writing.
        labels, count = ndi.label(out > 0.12, np.ones((3, 3)))
        if count:
            area = np.bincount(labels.ravel(), minlength=count + 1)
            along = np.bincount(labels.ravel(), weights=ruled.ravel(), minlength=count + 1)
            doomed = along > 0.75 * area
            doomed[0] = False
            for i, box in enumerate(ndi.find_objects(labels), start=1):
                if doomed[i] and box[1 - axis].stop - box[1 - axis].start > 2.5 * depth:
                    doomed[i] = False  # too tall to be a line
            out[doomed[labels]] = 0.0
    return out


def _writing_height(mask: np.ndarray) -> float:
    """Height of the shape that holds the middle bit of ink."""
    labels, count = ndi.label(mask, np.ones((3, 3)))
    if not count:
        return 0.0
    area = np.bincount(labels.ravel(), minlength=count + 1)[1:]
    height = np.array([box[0].stop - box[0].start for box in ndi.find_objects(labels)])
    order = np.argsort(height)
    return float(height[order][np.searchsorted(np.cumsum(area[order]), area.sum() / 2)])


def _drop_specks_and_edges(alpha: np.ndarray) -> np.ndarray:
    """Remove paper grain, and page edges or fingers that touch the border."""
    h, w = alpha.shape
    labels, count = ndi.label(alpha > 0.25, np.ones((3, 3)))
    if not count:
        raise UnreadableImage("No writing was found. Use a dark pen and even light.")
    areas = np.bincount(labels.ravel(), minlength=count + 1).astype(np.float64)
    peaks = ndi.maximum(alpha, labels, np.arange(count + 1))
    pen = max(1.5, pen_width(alpha))
    keep = (areas >= 0.45 * pen * pen) & (peaks > 0.5)
    for i, box in enumerate(ndi.find_objects(labels), start=1):
        ys, xs = box
        touches = ys.start == 0 or xs.start == 0 or ys.stop == h or xs.stop == w
        big = (ys.stop - ys.start) > 0.25 * h or (xs.stop - xs.start) > 0.4 * w
        solid = areas[i] > 0.35 * (ys.stop - ys.start) * (xs.stop - xs.start) and areas[i] > 60 * pen * pen
        if touches and (big or solid):
            keep[i] = False
    keep[0] = False
    if not keep.any():
        raise UnreadableImage("No writing was found. Use a dark pen and even light.")
    # Keep the soft edge around surviving strokes, not just their hard core.
    near = ndi.binary_dilation(keep[labels], iterations=2)
    return np.where(near, alpha, 0.0).astype(np.float32)


# -- lines of writing ------------------------------------------------------------


@dataclass
class Line:
    """One line of writing, straightened so its baseline is a level row."""

    alpha: np.ndarray
    baseline: float
    x_height: float


def comfortable_size(gray: np.ndarray) -> np.ndarray:
    """Shrink a photo so lines are about ``_PITCH`` pixels apart.

    That keeps letters around 30 pixels tall, plenty for a 300 dpi print, and
    makes a 12 megapixel photo of large writing as quick as a small one.
    """
    h, w = gray.shape
    k = min(1.0, 1300.0 / max(h, w))
    small = np.asarray(Image.fromarray(gray).resize((max(16, round(w * k)), max(16, round(h * k))), Image.BOX))
    pitch = _line_pitch(_deskew(ink_from_photo(small)) > 0.4) / k
    shrink = min(_PITCH / pitch, 3000.0 / max(h, w))
    if shrink > 0.87:
        return gray
    return np.asarray(Image.fromarray(gray).resize((max(16, round(w * shrink)), max(16, round(h * shrink))), Image.BOX))


def find_lines(alpha: np.ndarray) -> List[Line]:
    """Split a page of ink into straightened lines, top to bottom."""
    page = _deskew(alpha)
    mask = page > 0.4
    if not mask.any():
        return []
    pitch = _line_pitch(mask)
    tracks = _track_lines(page, pitch)
    if not tracks:
        return []
    if len(tracks) < 5:
        tracks = _rejoin(page, tracks, pitch)
        height = np.ptp(np.nonzero(mask.any(1))[0]) + 1
        pitch = max(pitch, 1.15 * height if len(tracks) == 1 else float(np.median(np.diff([t.mean() for t in tracks]))))
    owner = _assign_ink(page, tracks, pitch)
    lines = []
    for i, track in enumerate(tracks, start=1):
        a = max(0, int(track.min() - 1.3 * pitch))
        b = min(len(page), int(track.max() + 1.2 * pitch) + 1)
        line = _straighten(np.where(owner[a:b] == i, page[a:b], 0.0), track - a, pitch)
        if line is not None:
            lines.append(line)
    if not lines:
        return []
    typical = float(np.median([ln.x_height for ln in lines]))
    ink = np.array([ln.alpha.sum() for ln in lines])
    # Stray marks between lines can masquerade as a line of their own.
    least = min(2.0 * typical * max(1.5, 0.1 * typical), 0.3 * ink.max())
    return [ln for ln, mass in zip(lines, ink) if mass > least]


def _deskew(alpha: np.ndarray) -> np.ndarray:
    ys, xs = np.nonzero(alpha > 0.4)
    if len(xs) < 50:
        return alpha
    if len(xs) > 50_000:
        keep = np.linspace(0, len(xs) - 1, 50_000).astype(int)
        ys, xs = ys[keep], xs[keep]
    ys, xs = ys.astype(np.float32), xs - xs.mean(dtype=np.float32)

    def sharpness(degrees: float) -> float:
        rows = ys - np.tan(np.radians(degrees)) * xs
        return float((np.bincount((rows - rows.min()).astype(np.int64)).astype(np.float64) ** 2).sum())

    grid = np.arange(-8.0, 8.01, 0.5)
    best = float(grid[int(np.argmax([sharpness(a) for a in grid]))])
    fine = np.arange(best - 0.5, best + 0.51, 0.1)
    angle = float(fine[int(np.argmax([sharpness(a) for a in fine]))])
    if abs(angle) < 0.15:
        return alpha
    turned = Image.fromarray(alpha.astype(np.float32)).rotate(angle, Image.BICUBIC, expand=True)
    return np.clip(np.asarray(turned), 0.0, 1.0)


def _line_pitch(mask: np.ndarray) -> float:
    """Distance between lines, from how the row totals repeat down the page.

    Measured in upright strips, because writing drifts up or down across a page
    and would blur totals taken over its full width. Loops that touch the next
    line don't matter here, as they would if we measured connected shapes.

    In a list, only the strips on the left cross every line, and the rest see every
    second or third one. So a distance is judged by the two strips that show it best.
    A little too small does no harm, but twice too large reads two lines as one.
    """
    rows, cols = np.nonzero(mask.any(1))[0], np.nonzero(mask.any(0))[0]
    mask = mask[rows[0]: rows[-1] + 1, cols[0]: cols[-1] + 1]
    h, w = mask.shape
    shortest = max(10, int(7 * pen_width(mask[:, :: max(1, w // 1500)].astype(np.float32))))
    # Fill the letters in, or the tops and the feet of round ones pass for two lines.
    mask = np.pad(mask.astype(np.uint8), ((shortest, shortest), (0, 0)))
    mask = ndi.grey_closing(mask, size=(shortest, 1))[shortest:-shortest]
    repeats = []
    for strip in np.array_split(np.arange(w), 8):
        line = mask[:, strip].sum(1).astype(np.float64)
        if line.sum() < 40:
            continue
        line = ndi.gaussian_filter1d(line, max(1.0, 0.12 * shortest))
        line -= ndi.uniform_filter1d(line, min(h, 12 * shortest))
        padded = np.fft.rfft(line, 2 * h)
        match = np.fft.irfft(padded * np.conj(padded))[:h]
        if match[0] > 0:
            repeats.append(match / match[0])
    lags = np.arange(shortest, max(shortest + 1, int(0.75 * h)))
    lags = lags[lags < h - 2]
    if len(lags) > 3 and repeats:
        fair = np.sort(repeats, 0)[-2:].mean(0) * h / np.maximum(h - np.arange(h), 0.4 * h)
        peaks = [k for k in lags if fair[k] >= fair[k - 1] and fair[k] >= fair[k + 1] and fair[k] > 0.12]
        if peaks:
            best = max(fair[k] for k in peaks)
            return float(next(k for k in peaks if fair[k] > best / 3))
    return float(max(1.15 * h, 2.0 * shortest))  # a single line


def _track_lines(page: np.ndarray, pitch: float) -> List[np.ndarray]:
    """Follow the dense middle of each line across the page, allowing drift."""
    h, w = page.shape
    step = max(1, int(pitch / 24))
    small = np.asarray(
        Image.fromarray(page).resize((max(4, w // step), max(4, h // step)), Image.BOX)
    )
    p = pitch / step
    density = ndi.gaussian_filter(small, (0.17 * p, 1.6 * p), mode=("constant", "nearest"))
    sh, sw = density.shape
    total = ndi.gaussian_filter1d(density.sum(1), 0.08 * p)
    slope = np.diff(total, prepend=0.0, append=0.0)
    peaks = [y for y in range(sh) if slope[y] > 0 >= slope[y + 1] and total[y] > 0.06 * total.max()]

    def stands_out(y: int) -> bool:
        """Whether a peak is a line, however short, and not a row of tails under a fuller one."""
        for other in peaks:
            if total[other] > total[y] and abs(other - y) < 1.6 * p:
                dip = total[min(other, y): max(other, y)].min()
                if abs(other - y) <= 0.42 * p or dip > 0.9 * total[y]:
                    return False
        return True

    tracks = []
    for y0 in filter(stands_out, peaks):
        col = int(np.argmax(density[max(0, y0 - 2): y0 + 3].sum(0)))
        path = np.full(sw, float(y0), np.float32)
        for direction in (1, -1):
            y = float(y0)
            for x in range(col, sw if direction > 0 else -1, direction):
                lo, hi = int(max(0, y - 0.22 * p)), int(min(sh, y + 0.22 * p + 1))
                window = density[lo:hi, x]
                mass = float(window.sum())
                # Past the end of a short line there is only the slope of its neighbour.
                if mass > 1e-3 and 0 < int(window.argmax()) < len(window) - 1:
                    target = float((window * np.arange(lo, hi)).sum() / mass)
                    y += 0.25 * (target - y)
                path[x] = y
        track = ndi.gaussian_filter1d(path, 1.2 * p, mode="nearest")
        tracks.append(np.interp(np.arange(w), (np.arange(sw) + 0.5) * step, (track + 0.5) * step))
    tracks.sort(key=lambda t: float(t.mean()))
    merged: List[np.ndarray] = []
    for t in tracks:
        if merged and float((t - merged[-1]).mean()) < 0.45 * pitch:
            continue
        merged.append(t)
    return merged


def _rejoin(page: np.ndarray, tracks: List[np.ndarray], pitch: float) -> List[np.ndarray]:
    """On a short note, put back together a line that was taken for two, one above the other.

    Capitals and figures have bars at several heights, which can look like lines. But
    hardly a letter reaches into two real lines, and nearly every one into both halves of one.
    """
    labels, count = ndi.label(page > 0.12, np.ones((3, 3)))
    ys, xs = np.nonzero(labels)
    piece, ink = labels[ys, xs], page[ys, xs]
    near = [np.bincount(piece, weights=ink * (np.abs(ys - t[xs]) < 0.24 * pitch), minlength=count + 1) for t in tracks]
    whole = [[tracks[0]]]
    for track, a, b in zip(tracks[1:], near, near[1:]):
        both = np.minimum(a, b) > 0.05 * (a + b)
        if (a + b)[both].sum() > 0.7 * (a + b).sum():
            whole[-1].append(track)
        else:
            whole.append([track])
    return [np.mean(parts, 0) for parts in whole]


def _assign_ink(page: np.ndarray, tracks: List[np.ndarray], pitch: float) -> np.ndarray:
    """Give every bit of ink to a line. Tails and loops stay with their letter."""
    centres = np.stack(tracks).astype(np.float32)
    n = len(tracks)
    labels, count = ndi.label(page > 0.12, np.ones((3, 3)))
    out = np.zeros(page.shape, np.int16)
    if not count:
        return out
    ys, xs = np.nonzero(labels)
    piece, ink = labels[ys, xs], page[ys, xs]
    # Dots hang far above their own line, further than a comma drops below its line.
    dot = np.array([False] + [max(b.stop - b.start for b in box) < 0.2 * pitch for box in ndi.find_objects(labels)])[piece]
    nearest = np.ones(len(ys), np.int16)
    near = np.zeros((count + 1, n + 1))
    for i in range(n):
        middle = centres[i, xs]
        # Closeness to a line's middle decides: a loop reaching into the next line
        # still has its body on its own.
        body = np.abs(ys - middle) < 0.24 * pitch
        near[:, i + 1] = np.bincount(piece, weights=ink * body, minlength=count + 1)
        if i + 1 < n:
            # Loops hang further below a line than capitals rise above the next.
            gap = centres[i + 1, xs] - middle
            nearest += ys > middle + np.where(dot, 0.4 * gap, 0.45 * gap + 0.12 * pitch)
    cells = piece.astype(np.int64) * (n + 1) + nearest
    weight = np.bincount(cells, weights=ink, minlength=(count + 1) * (n + 1)).reshape(count + 1, n + 1)
    score = near + 0.25 * weight
    share = score.max(1) / np.maximum(score.sum(1), 1e-6)
    # Two lines really touching: divide that piece where the lines divide.
    shared = share < 0.72
    out[ys, xs] = np.where(shared[piece], nearest, score.argmax(1)[piece])
    _return_ends(out, page, centres, pitch, shared[labels] & (labels > 0))
    return out


def _return_ends(out: np.ndarray, page: np.ndarray, centres: np.ndarray, pitch: float, shared: np.ndarray) -> None:
    """Give the end of a tail or loop, cut off where two lines divide, back to its line."""
    for odd in (0, 1):  # neighbouring lines take turns, so their pieces stay apart
        labels, count = ndi.label(shared & (out > 0) & (out % 2 == odd), np.ones((3, 3)))
        if not count:
            continue
        ys, xs = np.nonzero(labels)
        piece, line, ink = labels[ys, xs], out[ys, xs].astype(np.int64), page[ys, xs]
        body = np.abs(ys - centres[line - 1, xs]) < 0.24 * pitch
        total = np.bincount(piece, weights=ink, minlength=count + 1)
        inside = np.bincount(piece, weights=ink * body, minlength=count + 1)
        around = np.pad(out, ((1, 1), (0, 0)))
        above, below = (np.bincount(piece[(beside == line + step) & (beside > 0)], minlength=count + 1)
                        for step, beside in ((-1, around[ys, xs]), (1, around[ys + 2, xs])))
        step = np.where(above >= below, -1, 1) * ((inside < 0.15 * total) & (above + below > 0))
        out[ys, xs] = line + step[piece]


def _straighten(ink: np.ndarray, track: np.ndarray, pitch: float) -> Optional[Line]:
    cols = np.nonzero(ink.max(0) > 0.4)[0]
    if len(cols) < 4:
        return None
    x0, x1 = max(0, int(cols[0]) - 4), min(ink.shape[1], int(cols[-1]) + 5)
    up, down = int(1.25 * pitch), int(1.15 * pitch)
    level = track[x0:x1]
    rows = np.arange(-up, down, dtype=np.float32)[:, None] + level[None, :].astype(np.float32)
    xs = np.broadcast_to(np.arange(x0, x1, dtype=np.float32)[None, :], rows.shape)
    flat = ndi.map_coordinates(ink, [rows, xs], order=1, mode="constant")
    if float(flat.max()) < 0.4:
        return None
    base, x_height = body_guesses(flat)[0]
    inked = np.nonzero(flat.max(1) > 0.2)[0]
    top, bottom = max(0, inked[0] - 3), min(len(flat), inked[-1] + 4)
    return Line(flat[top:bottom], base - top, x_height)


def body_guesses(alpha: np.ndarray) -> List[Tuple[float, float]]:
    """Likely ``(baseline, x_height)`` pairs, best first.

    Most ink lies between the baseline and the tops of letters like "a" and "n",
    so that band stands out in the row totals. Big loops can hide it, which is
    why this offers several readings for the aligner to choose between.
    """
    rows = ndi.gaussian_filter1d((alpha > 0.4).sum(1).astype(np.float64), 0.8)
    inked = np.nonzero(rows > 0)[0]
    if len(inked) < 4:
        return [(float(alpha.shape[0]) * 0.7, max(4.0, float(alpha.shape[0]) * 0.4))]
    lo, hi = int(inked[0]), int(inked[-1]) + 1
    peak = int(np.argmax(rows))
    bands = [_contrast_band(rows, lo, hi)]
    for share in (0.5, 0.35, 0.7):
        top, bottom = peak, peak
        while top > lo and rows[top - 1] >= share * rows[peak]:
            top -= 1
        while bottom < hi - 1 and rows[bottom + 1] >= share * rows[peak]:
            bottom += 1
        bands.append((top, bottom + 1))
    guesses: List[Tuple[float, float]] = []
    for top, bottom in bands:
        height = float(max(4, bottom - top))
        for size in (1.0, 0.75, 1.35):
            guess = (float(bottom), height * size)
            if all(abs(guess[0] - b) > 0.12 * h or abs(guess[1] / h - 1) > 0.1 for b, h in guesses):
                guesses.append(guess)
    # Plain readings first, stretched ones after.
    plain = {(float(b), float(max(4, b - t))) for t, b in bands}
    return sorted(guesses, key=lambda g: g not in plain)


def _contrast_band(rows: np.ndarray, lo: int, hi: int) -> Tuple[int, int]:
    """The rows whose average most exceeds the average of the rest."""
    cum = np.concatenate([[0.0], np.cumsum(rows)])
    span = hi - lo
    tops = np.arange(lo, hi - 2)[:, None]
    bottoms = np.arange(lo + 1, hi + 1)[None, :]
    size = bottoms - tops
    ok = size >= max(3, span // 6)
    safe = np.maximum(size, 1)
    inside = (cum[bottoms] - cum[tops]) / safe
    outside = (cum[hi] - cum[bottoms] + cum[tops] - cum[lo]) / np.maximum(1, span - safe)
    gain = np.where(ok, (inside - outside) * np.sqrt(safe), -np.inf)
    i, j = np.unravel_index(int(np.argmax(gain)), gain.shape)
    return int(tops[i, 0]), int(bottoms[0, j])
