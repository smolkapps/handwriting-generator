"""Turn filled-in capture templates (``grid`` or ``passage``) into a HandPack.

A hand pack is a directory of per-glyph / per-ligature coverage images
(mode ``L``: 0 = no ink, 255 = full ink) plus a ``hand.json`` manifest.

Supports:
  * ``mode="auto"`` (default): inspects the top-center fiducial mark after
    perspective rectification to distinguish a 1-page natural ``passage``
    worksheet from a character ``grid`` worksheet automatically.
  * ``merge=True``: appends newly captured variants into an existing HandPack
    so a user can enrich their pack incrementally with extra sheets or photos.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple, Union

import numpy as np
from PIL import Image, ImageFilter

from . import segment as _seg
from . import template as T

PathLike = Union[str, Path]

INK_THRESHOLD = 128
_ALPHA_DARK = 55.0
_ALPHA_LIGHT = 165.0
MIN_INK_PIXELS = 14
SIDE_BEARING = 0.11


def _to_gray(img: Image.Image) -> np.ndarray:
    return np.asarray(img.convert("L"), dtype=np.uint8)


def _find_marks(
    gray: np.ndarray, page: Tuple[int, int]
) -> Optional[List[Tuple[float, float]]]:
    """Centers of the 4 corner registration marks (TL, TR, BL, BR), or None."""
    h, w = gray.shape
    page_w, page_h = page
    sx, sy = w / float(page_w), h / float(page_h)
    k = max(7, min(15, int(round(min(sx, sy) * T.MARK * 0.4))))
    if k % 2 == 0:
        k += 1
    eroded = np.asarray(
        Image.fromarray(gray).filter(ImageFilter.MaxFilter(k)), dtype=np.uint8
    )
    rh, rw = int(h * 0.28), int(w * 0.28)
    regions = [
        (0, 0, rh, rw),
        (0, w - rw, rh, w),
        (h - rh, 0, h, rw),
        (h - rh, w - rw, h, w),
    ]
    need = max(9, int((T.MARK * T.MARK * sx * sy) // 8))
    centers: List[Tuple[float, float]] = []
    for y0, x0, y1, x1 in regions:
        ys, xs = np.nonzero(eroded[y0:y1, x0:x1] <= 80)
        if len(xs) < need:
            return None
        centers.append((x0 + float(xs.mean()), y0 + float(ys.mean())))
    xs4 = [c[0] for c in centers]
    ys4 = [c[1] for c in centers]
    if (max(xs4) - min(xs4)) < 0.5 * w or (max(ys4) - min(ys4)) < 0.5 * h:
        return None
    return centers


def _perspective_coeffs(
    out_pts: Sequence[Tuple[float, float]], src_pts: Sequence[Tuple[float, float]]
) -> List[float]:
    """8 coeffs mapping OUTPUT (x,y) -> SOURCE for ``Image.PERSPECTIVE``."""
    a = []
    b = []
    for (ox, oy), (sx, sy) in zip(out_pts, src_pts):
        a.append([ox, oy, 1, 0, 0, 0, -sx * ox, -sx * oy])
        b.append(sx)
        a.append([0, 0, 0, ox, oy, 1, -sy * ox, -sy * oy])
        b.append(sy)
    res = np.linalg.solve(np.asarray(a, dtype=float), np.asarray(b, dtype=float))
    return res.tolist()


def _to_canonical(img: Image.Image, page: Tuple[int, int]) -> np.ndarray:
    """Warp/scale ``img`` to canonical template geometry; return grayscale."""
    page_w, page_h = page
    gray_full = _to_gray(img)
    marks = _find_marks(gray_full, page)
    if marks is not None:
        try:
            dst = T.registration_marks(page_w, page_h)
            coeffs = _perspective_coeffs(dst, marks)
            warped = img.convert("RGB").transform(
                (page_w, page_h),
                Image.PERSPECTIVE,
                coeffs,
                resample=Image.BICUBIC,
                fillcolor=(255, 255, 255),
            )
            return _to_gray(warped)
        except Exception:  # pragma: no cover
            pass
    return _to_gray(img.convert("RGB").resize(page, resample=Image.BICUBIC))


def _is_passage_sheet(rectified_gray: np.ndarray, page_w: int) -> bool:
    """Check whether the top-center passage-mode fiducial square is dark."""
    fx, fy = T.passage_fiducial_center(page_w)
    patch = rectified_gray[max(0, fy - 7) : fy + 8, max(0, fx - 7) : fx + 8]
    if patch.size == 0:
        return False
    return int((patch <= 95).sum()) >= 36


def _cell_to_alpha(cell_gray: np.ndarray) -> Optional[np.ndarray]:
    if cell_gray.size == 0:
        return None
    f = cell_gray.astype(np.float32)
    ink = f <= INK_THRESHOLD
    if int(ink.sum()) < MIN_INK_PIXELS:
        return None
    return np.clip(
        (_ALPHA_LIGHT - f) / (_ALPHA_LIGHT - _ALPHA_DARK) * 255.0, 0, 255
    ).astype(np.uint8)


def _extract_glyph(
    gray: np.ndarray, index: int
) -> Optional[Tuple[np.ndarray, float, float]]:
    """Extract ``(coverage, baseline_off, advance)`` from grid write-box ``index``."""
    l, t, r, b = T.writebox(index)
    cell = gray[t:b, l:r]
    alpha_full = _cell_to_alpha(cell)
    if alpha_full is None:
        return None
    ink = cell <= INK_THRESHOLD
    ys, xs = np.nonzero(ink)
    top, bot = int(ys.min()), int(ys.max())
    left, right = int(xs.min()), int(xs.max())

    alpha = alpha_full[top : bot + 1, left : right + 1]
    baseline_off = T.writebox_baseline(index) - top
    advance = (right - left + 1) + 2 * SIDE_BEARING * T.CAP_PX
    return alpha, float(baseline_off), float(advance)


def token_filename_stem(token: str) -> str:
    """Filesystem-safe deterministic stem for a single char or ligature."""
    if len(token) == 1:
        return f"g{ord(token)}"
    codes = "_".join(str(ord(c)) for c in token)
    return f"lig_{codes}"


def save_extracted_tokens(
    tokens: Sequence[_seg.ExtractedToken],
    out_dir: Path,
    glyphs: Dict[str, List[dict]],
    single_advances: List[float],
) -> int:
    """Persist a sequence of :class:`ExtractedToken` crops into ``out_dir``."""
    added = 0
    for tok in tokens:
        existing = glyphs.setdefault(tok.token, [])
        samp_idx = len(existing)
        fname = f"{token_filename_stem(tok.token)}_{samp_idx}.png"
        # Avoid colliding with remaining files if samples were previously deleted.
        while (out_dir / fname).exists():
            samp_idx += 1
            fname = f"{token_filename_stem(tok.token)}_{samp_idx}.png"

        Image.fromarray(tok.coverage, mode="L").save(out_dir / fname)
        rec = {
            "file": fname,
            "w": int(tok.coverage.shape[1]),
            "h": int(tok.coverage.shape[0]),
            "baseline_off": round(tok.baseline_off, 2),
            "advance": round(tok.advance, 2),
            "kind": tok.kind,
        }
        if tok.prev_ch:
            rec["prev"] = tok.prev_ch
        if tok.next_ch:
            rec["next"] = tok.next_ch
        if tok.pos:
            rec["pos"] = tok.pos
        existing.append(rec)
        if len(tok.token) == 1:
            single_advances.append(tok.advance)
        added += 1
    return added


def load_existing_manifest(out_dir: Path) -> Tuple[Dict[str, List[dict]], List[float]]:
    """Load existing ``glyphs`` and single-char advances when ``merge=True``."""
    mpath = out_dir / "hand.json"
    if not mpath.is_file():
        return {}, []
    data = json.loads(mpath.read_text())
    glyphs = {k: list(v) for k, v in data.get("glyphs", {}).items() if v}
    advs = [
        float(rec["advance"])
        for k, recs in glyphs.items()
        if len(k) == 1
        for rec in recs
    ]
    return glyphs, advs


def write_manifest(
    out_dir: Path,
    *,
    name: Optional[str],
    glyphs: Dict[str, List[dict]],
    single_advances: Sequence[float],
) -> dict:
    """Compute pack-level metrics and write ``hand.json``."""
    if single_advances:
        space_advance = round(float(np.median(single_advances)) * 0.6, 1)
    else:
        space_advance = round(0.5 * T.CAP_PX, 1)

    lig_count = sum(len(v) for k, v in glyphs.items() if len(k) > 1)
    meta = {
        "version": 2,
        "name": name or out_dir.name,
        "cap_px": T.CAP_PX,
        "space_advance": space_advance,
        "glyph_count": sum(len(v) for v in glyphs.values()),
        "char_count": sum(1 for k in glyphs if len(k) == 1),
        "ligature_count": lig_count,
        "glyphs": glyphs,
    }
    (out_dir / "hand.json").write_text(json.dumps(meta, indent=2))
    return meta


def _ingest_passage_image(
    im: Image.Image,
    out_dir: Path,
    glyphs: Dict[str, List[dict]],
    single_advances: List[float],
) -> None:
    page, zones = T.passage_layout()
    gray = _to_canonical(im, page)

    # Estimate scale ratio between the user's natural cap height on the ruled
    # lines (~74px guide scale vs CAP_PX=96) so captured sizes normalize cleanly.
    raw_tokens: List[_seg.ExtractedToken] = []
    cap_estimates: List[float] = []

    for z in zones:
        l, t, r, b = z["writebox"]
        cell = gray[t:b, l:r]
        alpha = _cell_to_alpha(cell)
        if alpha is None:
            continue
        b_y = float(z["baseline_in_writebox"])
        txt = z["text"]

        if z["kind"] == "symbol":
            extracted = _seg.segment_word_tokens(
                alpha, txt, baseline_y=b_y, cap_px=float(T.CAP_PX)
            )
            raw_tokens.extend(extracted)
            continue

        # Measure tall/capital word height for optional cap normalization.
        ys, _ = np.nonzero(alpha >= 28)
        if len(ys) > 0 and any(c.isupper() or c in "bdfhklt" for c in txt):
            h_above = b_y - float(ys.min())
            if 24.0 <= h_above <= 135.0:
                cap_estimates.append(h_above)

        est_cap = float(np.median(cap_estimates)) if cap_estimates else 74.0
        extracted = _seg.segment_word_tokens(
            alpha,
            txt,
            baseline_y=b_y,
            cap_px=max(40.0, est_cap),
            max_single_cut_cost=0.17,
            max_ligature_outer_cost=0.15,
            capture_clean_ligatures=True,
        )
        raw_tokens.extend(extracted)

    # Rescale word tokens so median ascender/cap height matches canonical CAP_PX.
    scale = 1.0
    if cap_estimates:
        med_cap = float(np.median(cap_estimates))
        if med_cap > 20.0:
            scale = min(1.65, max(0.70, float(T.CAP_PX) / (med_cap * 1.08)))

    if abs(scale - 1.0) > 0.04:
        scaled_tokens: List[_seg.ExtractedToken] = []
        for tok in raw_tokens:
            nw = max(1, int(round(tok.coverage.shape[1] * scale)))
            nh = max(1, int(round(tok.coverage.shape[0] * scale)))
            cov_im = Image.fromarray(tok.coverage, mode="L").resize(
                (nw, nh), resample=Image.BICUBIC
            )
            scaled_tokens.append(
                _seg.ExtractedToken(
                    token=tok.token,
                    coverage=np.asarray(cov_im, dtype=np.uint8),
                    baseline_off=tok.baseline_off * scale,
                    advance=tok.advance * scale,
                    prev_ch=tok.prev_ch,
                    next_ch=tok.next_ch,
                    pos=tok.pos,
                    kind=tok.kind,
                    cut_cost=tok.cut_cost,
                )
            )
        raw_tokens = scaled_tokens

    save_extracted_tokens(raw_tokens, out_dir, glyphs, single_advances)


def ingest(
    template_paths: Sequence[PathLike],
    out_dir: PathLike,
    *,
    charset: str = T.DEFAULT_CHARSET,
    samples: int = 1,
    ligatures: Sequence[str] = (),
    mode: str = "auto",
    merge: bool = False,
    name: Optional[str] = None,
) -> dict:
    """Build or enrich a HandPack in ``out_dir`` from filled template scan(s)."""
    if mode not in ("auto", "grid", "passage"):
        raise ValueError(f"mode must be 'auto', 'grid', or 'passage', got {mode!r}")

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    slots = T.cell_slots(charset, samples, ligatures=ligatures)
    grid_page = T.page_size(len(slots))
    passage_page, _ = T.passage_layout()

    if merge:
        glyphs, advances = load_existing_manifest(out)
    else:
        glyphs, advances = {}, []

    for tpath in template_paths:
        with Image.open(tpath) as im:
            eff_mode = mode
            if eff_mode == "auto":
                probe = _to_canonical(im, passage_page)
                eff_mode = (
                    "passage"
                    if _is_passage_sheet(probe, passage_page[0])
                    else "grid"
                )

            if eff_mode == "passage":
                _ingest_passage_image(im, out, glyphs, advances)
                continue

            gray = _to_canonical(im, grid_page)
            for i, tok in enumerate(slots):
                if not tok.strip():
                    continue
                rec = _extract_glyph(gray, i)
                if rec is None:
                    continue
                cov, baseline_off, advance = rec
                extracted = _seg.ExtractedToken(
                    token=tok,
                    coverage=cov,
                    baseline_off=baseline_off,
                    advance=advance,
                    kind="ligature" if len(tok) > 1 else "char",
                )
                save_extracted_tokens([extracted], out, glyphs, advances)

    return write_manifest(out, name=name, glyphs=glyphs, single_advances=advances)
