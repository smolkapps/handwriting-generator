"""Extract a personal HandPack directly from arbitrary handwriting photos/scans.

No printed grid or worksheet required: supply 1+ photos of handwritten notes on
blank or lined paper.

Two alignment paths:
  1. **Known / reviewed transcript** (``transcript=...``, most accurate & 100%
     offline pure Python + NumPy):
     - Normalizes lighting/shadows and removes horizontal notebook ruled lines.
     - Auto-deskews the page via coarse-to-fine projection variance search.
     - Segments lines and word blobs, aligns transcript words to ink word blobs
       via proportional-width Needleman-Wunsch dynamic programming, normalizes
       scale to canonical ``CAP_PX``, and runs :func:`segment_word_tokens` to
       extract context-tagged letters + connected multi-letter ligatures.
  2. **Automatic OCR** (when ``transcript`` is omitted):
     - Uses Apple's built-in macOS ``Vision`` framework (compiled once to a
       cached native helper binary for ~120ms execution) or ``tesseract`` TSV
       word boxes on Linux to detect words and bounding boxes automatically.
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple, Union

import numpy as np
from PIL import Image

from . import segment as _seg
from . import template as T
from .coarticulation import expected_word_weight
from .hand import hands_dir
from .ingest import load_existing_manifest, save_extracted_tokens, write_manifest

PathLike = Union[str, Path]


@dataclass
class DetectedWordBox:
    """A localized word crop with its matched transcript string."""

    text: str
    left: int
    top: int
    right: int
    bottom: int
    confidence: float = 1.0


_VISION_SWIFT_SRC = r"""
import Foundation
import Vision
import AppKit

guard CommandLine.arguments.count > 1 else { exit(2) }
let url = URL(fileURLWithPath: CommandLine.arguments[1])
guard let img = NSImage(contentsOf: url),
      let cg = img.cgImage(forProposedRect: nil, context: nil, hints: nil) else {
    fputs("Could not open image\n", stderr)
    exit(1)
}
let w = Double(cg.width)
let h = Double(cg.height)

let req = VNRecognizeTextRequest()
req.recognitionLevel = .accurate
req.usesLanguageCorrection = true

let handler = VNImageRequestHandler(cgImage: cg, options: [:])
try handler.perform([req])

var out: [[String: Any]] = []
for obs in req.results ?? [] {
    guard let top = obs.topCandidates(1).first else { continue }
    let full = top.string
    // Split line into non-whitespace word ranges and query Vision's word boxes.
    var i = full.startIndex
    while i < full.endIndex {
        while i < full.endIndex && full[i].isWhitespace {
            i = full.index(after: i)
        }
        if i >= full.endIndex { break }
        var j = i
        while j < full.endIndex && !full[j].isWhitespace {
            j = full.index(after: j)
        }
        let word = String(full[i..<j])
        if let rectObs = try? top.boundingBox(for: i..<j) {
            let r = rectObs.boundingBox
            // Vision uses bottom-left origin normalized [0..1]; convert to top-left px.
            let left = Int(floor(r.origin.x * w))
            let right = Int(ceil((r.origin.x + r.size.width) * w))
            let topPx = Int(floor((1.0 - r.origin.y - r.size.height) * h))
            let botPx = Int(ceil((1.0 - r.origin.y) * h))
            out.append([
                "text": word,
                "left": max(0, left - 3),
                "top": max(0, topPx - 4),
                "right": min(Int(w), right + 3),
                "bottom": min(Int(h), botPx + 4),
                "confidence": Double(top.confidence)
            ])
        }
        i = j
    }
}
let data = try JSONSerialization.data(withJSONObject: out, options: [])
FileHandle.standardOutput.write(data)
"""


def _ensure_vision_helper() -> Optional[Path]:
    """Compile and cache the macOS Apple Vision word-box helper binary once."""
    if platform.system() != "Darwin" or not shutil.which("swiftc"):
        return None
    cache_dir = hands_dir().parent / ".cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    bin_path = cache_dir / "vision_word_ocr_v1"
    if bin_path.is_file() and os.access(bin_path, os.X_OK):
        return bin_path
    src_path = cache_dir / "vision_word_ocr_v1.swift"
    src_path.write_text(_VISION_SWIFT_SRC, encoding="utf-8")
    res = subprocess.run(
        ["swiftc", "-O", str(src_path), "-o", str(bin_path)],
        capture_output=True,
        text=True,
    )
    if res.returncode == 0 and bin_path.is_file():
        return bin_path
    return None


def ocr_detect_words(image_path: PathLike) -> List[DetectedWordBox]:
    """Detect words and bounding boxes in ``image_path`` via Vision or Tesseract."""
    p = Path(image_path)
    helper = _ensure_vision_helper()
    if helper is not None:
        res = subprocess.run([str(helper), str(p)], capture_output=True, text=True)
        if res.returncode == 0 and res.stdout.strip():
            raw = json.loads(res.stdout)
            # Sort top-to-bottom into lines, then left-to-right.
            boxes = [
                DetectedWordBox(
                    text=str(it["text"]).strip(),
                    left=int(it["left"]),
                    top=int(it["top"]),
                    right=int(it["right"]),
                    bottom=int(it["bottom"]),
                    confidence=float(it.get("confidence", 0.5)),
                )
                for it in raw
                if str(it.get("text", "")).strip()
            ]
            return _sort_reading_order(boxes)

    tess = shutil.which("tesseract")
    if tess is not None:
        res = subprocess.run(
            [tess, str(p), "stdout", "--psm", "6", "tsv"],
            capture_output=True,
            text=True,
        )
        if res.returncode == 0:
            boxes = []
            for idx, ln in enumerate(res.stdout.splitlines()):
                if idx == 0 or not ln.strip():
                    continue
                parts = ln.split("\t")
                if len(parts) < 12:
                    continue
                txt = parts[11].strip()
                try:
                    conf = float(parts[10]) / 100.0
                    l = int(parts[6])
                    t = int(parts[7])
                    w = int(parts[8])
                    h = int(parts[9])
                except ValueError:
                    continue
                if txt and conf >= 0.40 and w > 4 and h > 6:
                    boxes.append(
                        DetectedWordBox(
                            text=txt,
                            left=max(0, l - 2),
                            top=max(0, t - 2),
                            right=l + w + 2,
                            bottom=t + h + 2,
                            confidence=conf,
                        )
                    )
            return _sort_reading_order(boxes)

    return []


def ocr_transcribe_image(image_path: PathLike) -> str:
    """Return a clean human-editable multiline transcript from auto-OCR."""
    words = ocr_detect_words(image_path)
    if not words:
        return ""
    lines: List[List[DetectedWordBox]] = []
    for wb in words:
        cy = 0.5 * (wb.top + wb.bottom)
        wh = max(8.0, float(wb.bottom - wb.top))
        if not lines:
            lines.append([wb])
            continue
        prev_cy = float(np.mean([0.5 * (x.top + x.bottom) for x in lines[-1]]))
        if abs(cy - prev_cy) <= 0.65 * wh:
            lines[-1].append(wb)
        else:
            lines.append([wb])
    return "\n".join(
        " ".join(w.text for w in sorted(ln, key=lambda b: b.left)) for ln in lines
    )


def _sort_reading_order(boxes: List[DetectedWordBox]) -> List[DetectedWordBox]:
    if not boxes:
        return []
    by_y = sorted(boxes, key=lambda b: 0.5 * (b.top + b.bottom))
    lines: List[List[DetectedWordBox]] = []
    for wb in by_y:
        cy = 0.5 * (wb.top + wb.bottom)
        wh = max(8.0, float(wb.bottom - wb.top))
        if not lines:
            lines.append([wb])
            continue
        line_cy = float(np.mean([0.5 * (x.top + x.bottom) for x in lines[-1]]))
        if abs(cy - line_cy) <= 0.6 * wh:
            lines[-1].append(wb)
        else:
            lines.append([wb])
    out: List[DetectedWordBox] = []
    for ln in lines:
        out.extend(sorted(ln, key=lambda b: b.left))
    return out


# --- Pure-NumPy deskew + line & word segmentation for transcript alignment ---


def _estimate_skew_deg(alpha: np.ndarray) -> float:
    """Estimate page skew angle in ``[-5.0, +5.0]`` degrees by projection variance."""
    h, w = alpha.shape
    scale = min(1.0, 700.0 / max(h, w, 1))
    if scale < 1.0:
        small = Image.fromarray(alpha, mode="L").resize(
            (max(16, int(w * scale)), max(16, int(h * scale))),
            resample=Image.BILINEAR,
        )
    else:
        small = Image.fromarray(alpha, mode="L")

    best_ang = 0.0
    best_var = -1.0
    for ang in np.linspace(-4.5, 4.5, 19):
        rot = small.rotate(float(ang), resample=Image.BILINEAR, expand=False)
        arr = (np.asarray(rot, dtype=np.float32) > 36).sum(axis=1)
        v = float(np.var(arr))
        if v > best_var:
            best_var = v
            best_ang = float(ang)
    return best_ang


def _segment_lines_and_words(alpha: np.ndarray) -> List[List[Tuple[int, int, int, int]]]:
    """Find ``lines`` -> list of word ``(left, top, right, bottom)`` bboxes."""
    h, w = alpha.shape
    binary = (alpha >= 32).astype(np.float32)
    row_sum = binary.sum(axis=1)
    if float(row_sum.max()) < 3.0:
        return []

    # Smooth row density slightly to bridge small intra-line gaps (e.g. 'i' dots).
    k = 5
    smooth = np.convolve(row_sum, np.ones(k, dtype=np.float32) / k, mode="same")
    thresh_y = max(2.0, float(np.percentile(smooth[smooth > 0], 18)) * 0.45)

    in_line = False
    y0 = 0
    raw_bands: List[Tuple[int, int]] = []
    for y in range(h):
        if smooth[y] >= thresh_y and not in_line:
            in_line = True
            y0 = y
        elif smooth[y] < thresh_y and in_line:
            in_line = False
            if y - y0 >= 10:
                raw_bands.append((max(0, y0 - 4), min(h, y + 4)))
    if in_line and h - y0 >= 10:
        raw_bands.append((max(0, y0 - 4), h))

    if not raw_bands:
        return []

    # Split accidentally merged double-line bands if >= 1.85x median band height.
    med_h = float(np.median([b - t for t, b in raw_bands]))
    line_bands: List[Tuple[int, int]] = []
    for t, b in raw_bands:
        if med_h >= 16.0 and (b - t) > 1.85 * med_h:
            mid_lo = t + int((b - t) * 0.3)
            mid_hi = t + int((b - t) * 0.7)
            split_y = mid_lo + int(np.argmin(smooth[mid_lo:mid_hi]))
            line_bands.append((t, min(b, split_y + 3)))
            line_bands.append((max(t, split_y - 3), b))
        else:
            line_bands.append((t, b))

    all_lines: List[List[Tuple[int, int, int, int]]] = []
    for t, b in line_bands:
        band = alpha[t:b, :]
        _, est_cap = _seg.estimate_word_baseline(band)
        col_has_ink = (band >= 30).sum(axis=0) > 0
        # Inter-word gap threshold: spaces are wider than intra-word letter gaps.
        min_space_gap = max(7, int(round(0.34 * est_cap)))

        words: List[Tuple[int, int, int, int]] = []
        x = 0
        while x < w:
            while x < w and not col_has_ink[x]:
                x += 1
            if x >= w:
                break
            wx0 = x
            last_ink = x
            while x < w:
                if col_has_ink[x]:
                    last_ink = x
                    x += 1
                else:
                    gap_start = x
                    while x < w and not col_has_ink[x]:
                        x += 1
                    if x - gap_start >= min_space_gap:
                        break
            wx1 = last_ink + 1
            if wx1 - wx0 >= 3 and int((band[:, wx0:wx1] >= 30).sum()) >= 12:
                words.append((wx0, t, wx1, b))
        if words:
            all_lines.append(words)

    return all_lines


def _align_words_to_blobs(
    blobs: Sequence[Tuple[int, int, int, int]],
    words: Sequence[str],
) -> List[DetectedWordBox]:
    """Align transcript ``words`` to ink ``blobs`` via DP on width proportions.

    Handles 1:1 matches as well as 2-blobs->1-word (wide intra-word gap) and
    skip penalties if a stray ink smudge appeared in a margin.
    """
    m = len(blobs)
    n = len(words)
    if m == 0 or n == 0:
        return []

    b_widths = np.array([max(4.0, float(r - l)) for l, _, r, _ in blobs])
    w_weights = np.array([max(0.5, expected_word_weight(w)) for w in words])
    px_per_unit = float(b_widths.sum()) / float(w_weights.sum())

    inf = 1e9
    dp = np.full((m + 1, n + 1), inf, dtype=np.float64)
    move = np.zeros((m + 1, n + 1, 2), dtype=np.int32)
    dp[0, 0] = 0.0

    skip_blob_cost = 1.65
    skip_word_cost = 2.40

    for i in range(m + 1):
        for j in range(n + 1):
            cur = dp[i, j]
            if cur >= inf * 0.5:
                continue
            # Skip stray smudge blob
            if i < m and cur + skip_blob_cost < dp[i + 1, j]:
                dp[i + 1, j] = cur + skip_blob_cost
                move[i + 1, j] = (1, 0)
            # Skip missing word
            if j < n and cur + skip_word_cost < dp[i, j + 1]:
                dp[i, j + 1] = cur + skip_word_cost
                move[i, j + 1] = (0, 1)
            # 1:1 match
            if i < m and j < n:
                exp_px = w_weights[j] * px_per_unit
                ratio = max(b_widths[i], 1.0) / max(exp_px, 1.0)
                err = abs(np.log(max(0.15, min(6.0, ratio))))
                c11 = cur + err * err * 2.2
                if c11 < dp[i + 1, j + 1]:
                    dp[i + 1, j + 1] = c11
                    move[i + 1, j + 1] = (1, 1)
            # 2 blobs -> 1 word (only on the same horizontal line!)
            if i + 1 < m and j < n and blobs[i][1] == blobs[i + 1][1]:
                merged_w = float(blobs[i + 1][2] - blobs[i][0])
                exp_px = w_weights[j] * px_per_unit
                ratio = max(merged_w, 1.0) / max(exp_px, 1.0)
                err = abs(np.log(max(0.15, min(6.0, ratio))))
                c21 = cur + err * err * 2.4 + 0.25
                if c21 < dp[i + 2, j + 1]:
                    dp[i + 2, j + 1] = c21
                    move[i + 2, j + 1] = (2, 1)

    matched: List[DetectedWordBox] = []
    i, j = m, n
    while i > 0 or j > 0:
        di, dj = int(move[i, j, 0]), int(move[i, j, 1])
        if di == 0 and dj == 0:
            break
        if di == 1 and dj == 1:
            l, t, r, b = blobs[i - 1]
            exp_px = w_weights[j - 1] * px_per_unit
            ratio = (r - l) / max(exp_px, 1.0)
            if 0.38 <= ratio <= 2.45:
                matched.append(
                    DetectedWordBox(words[j - 1], l, t, r, b, confidence=0.9)
                )
        elif di == 2 and dj == 1:
            l0, t0, _, b0 = blobs[i - 2]
            _, t1, r1, b1 = blobs[i - 1]
            l, t, r, b = l0, min(t0, t1), r1, max(b0, b1)
            exp_px = w_weights[j - 1] * px_per_unit
            ratio = (r - l) / max(exp_px, 1.0)
            if 0.38 <= ratio <= 2.45:
                matched.append(
                    DetectedWordBox(words[j - 1], l, t, r, b, confidence=0.85)
                )
        i -= di
        j -= dj

    matched.reverse()
    return matched


def ingest_photos(
    photo_paths: Sequence[PathLike],
    out_dir: PathLike,
    *,
    transcripts: Optional[Sequence[Optional[str]]] = None,
    suppress_ruled_lines: bool = True,
    merge: bool = False,
    name: Optional[str] = None,
) -> dict:
    """Build or enrich a HandPack directly from 1+ freeform handwriting photos.

    Args:
        photo_paths: Paths to photos or scans of handwritten pages.
        out_dir: Target HandPack directory.
        transcripts: Optional transcript string per photo (or a single string
            when one photo is passed). If omitted/empty for a photo, automatic
            Apple Vision / Tesseract word-box OCR is attempted.
        suppress_ruled_lines: Strip horizontal notebook lines automatically.
        merge: Merge extracted glyphs into an existing HandPack in ``out_dir``.
        name: Human-readable pack name.
    """
    if not photo_paths:
        raise ValueError("at least one photo path is required")

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    if merge:
        glyphs, advances = load_existing_manifest(out)
    else:
        glyphs, advances = {}, []

    matched_word_total = 0

    for idx, ppath in enumerate(photo_paths):
        p = Path(ppath)
        if not p.is_file():
            raise FileNotFoundError(f"photo not found: {p}")

        tr: Optional[str] = None
        if transcripts is not None and idx < len(transcripts):
            tr = transcripts[idx]

        with Image.open(p) as im:
            gray = np.asarray(im.convert("L"), dtype=np.uint8)

        alpha = _seg.clean_photo_to_ink_alpha(
            gray, suppress_ruled_lines=suppress_ruled_lines
        )

        word_boxes: List[DetectedWordBox] = []
        if tr and tr.strip():
            # Auto-deskew before line/word projection alignment.
            skew = _estimate_skew_deg(alpha)
            if abs(skew) >= 0.45:
                alpha = np.asarray(
                    Image.fromarray(alpha, mode="L").rotate(
                        skew, resample=Image.BICUBIC, expand=True
                    ),
                    dtype=np.uint8,
                )
            detected_lines = _segment_lines_and_words(alpha)
            tr_lines = [ln.strip() for ln in tr.strip().splitlines() if ln.strip()]

            if len(tr_lines) == len(detected_lines) and len(tr_lines) > 1:
                for blobs, tline in zip(detected_lines, tr_lines):
                    word_boxes.extend(_align_words_to_blobs(blobs, tline.split()))
            else:
                flat_blobs = [b for ln in detected_lines for b in ln]
                word_boxes = _align_words_to_blobs(flat_blobs, tr.split())
        else:
            ocr_boxes = ocr_detect_words(p)
            word_boxes = [b for b in ocr_boxes if b.confidence >= 0.45]

        if not word_boxes:
            continue

        matched_word_total += len(word_boxes)

        # Estimate page-wide median cap height across detected words so glyphs
        # normalize cleanly to canonical CAP_PX (96px).
        cap_samples: List[float] = []
        per_word_meta: List[Tuple[np.ndarray, str, float, float]] = []
        h_img, w_img = alpha.shape
        for wb in word_boxes:
            l = max(0, min(w_img - 1, wb.left))
            r = max(l + 1, min(w_img, wb.right))
            t = max(0, min(h_img - 1, wb.top))
            b = max(t + 1, min(h_img, wb.bottom))
            crop = alpha[t:b, l:r]
            if int((crop >= 28).sum()) < _seg.MIN_GLYPH_INK_PIXELS:
                continue
            by, est_cap = _seg.estimate_word_baseline(crop)
            per_word_meta.append((crop, wb.text, by, est_cap))
            if any(c.isupper() or c in "bdfhklt" for c in wb.text):
                cap_samples.append(est_cap)

        page_cap = (
            float(np.median(cap_samples))
            if cap_samples
            else (
                float(np.median([m[3] for m in per_word_meta]))
                if per_word_meta
                else float(T.CAP_PX)
            )
        )
        page_cap = max(18.0, page_cap)
        scale_to_canonical = min(4.0, max(0.35, float(T.CAP_PX) / page_cap))

        page_tokens: List[_seg.ExtractedToken] = []
        for crop, wtext, by, _ in per_word_meta:
            tokens = _seg.segment_word_tokens(
                crop,
                wtext,
                baseline_y=by,
                cap_px=page_cap,
                max_single_cut_cost=0.13,
                max_ligature_outer_cost=0.12,
                capture_clean_ligatures=False,
            )
            for tok in tokens:
                if abs(scale_to_canonical - 1.0) > 0.04:
                    nw = max(1, int(round(tok.coverage.shape[1] * scale_to_canonical)))
                    nh = max(1, int(round(tok.coverage.shape[0] * scale_to_canonical)))
                    cov_im = Image.fromarray(tok.coverage, mode="L").resize(
                        (nw, nh), resample=Image.BICUBIC
                    )
                    cov = np.asarray(cov_im, dtype=np.uint8)
                    boff = tok.baseline_off * scale_to_canonical
                    adv = tok.advance * scale_to_canonical
                else:
                    cov, boff, adv = tok.coverage, tok.baseline_off, tok.advance

                page_tokens.append(
                    _seg.ExtractedToken(
                        token=tok.token,
                        coverage=cov,
                        baseline_off=boff,
                        advance=adv,
                        prev_ch=tok.prev_ch,
                        next_ch=tok.next_ch,
                        pos=tok.pos,
                        kind=tok.kind,
                        cut_cost=tok.cut_cost,
                    )
                )

        save_extracted_tokens(page_tokens, out, glyphs, advances)

    meta = write_manifest(
        out, name=name, glyphs=glyphs, single_advances=advances
    )
    meta["matched_words"] = matched_word_total
    return meta
