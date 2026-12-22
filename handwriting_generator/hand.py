"""Load, query, and curate a captured "hand pack".

A hand pack is produced by :mod:`.ingest` or :mod:`.photo_ingest`: a directory
of per-glyph / per-ligature coverage images (mode ``L``) plus a ``hand.json``
manifest (v1 or v2).

v2 extends v1 backward-compatibly with:
  * Multi-character ligature entries (e.g. ``"th"``, ``"ing"``, ``"oo"``, ``"ll"``)
    alongside single characters in ``glyphs``.
  * Optional neighbor context metadata on each sample record
    (``prev``, ``next``, ``pos``) so the renderer prefers variants captured in
    biomechanically matching transitions and enforces anti-repeat selection.
"""

from __future__ import annotations

import json
import os
import random
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple, Union

from PIL import Image

from .coarticulation import (
    context_hash,
    entry_class,
    exit_class,
    tokenize_with_ligatures,
    word_position,
)

PathLike = Union[str, Path]


def hands_dir() -> Path:
    """Directory where named hand packs live (``$HANDWRITING_HOME`` overrides)."""
    base = os.environ.get("HANDWRITING_HOME")
    root = Path(base) if base else Path.home() / ".handwriting-generator"
    return root / "hands"


def list_packs() -> List[str]:
    """Return sorted names of installed hand packs under :func:`hands_dir`."""
    hd = hands_dir()
    if not hd.is_dir():
        return []
    return sorted(
        p.name for p in hd.iterdir() if p.is_dir() and (p / "hand.json").is_file()
    )


def resolve_pack(name_or_path: PathLike) -> Path:
    """Resolve a hand pack by direct path or by name under :func:`hands_dir`."""
    p = Path(name_or_path)
    if (p / "hand.json").is_file():
        return p
    named = hands_dir() / str(name_or_path)
    if (named / "hand.json").is_file():
        return named
    raise FileNotFoundError(
        f"hand pack {str(name_or_path)!r} not found (looked in {p} and {named}). "
        "Create one with: handwriting-generator ingest --template FILLED.png "
        "--name NAME (or ingest-photo --photo SCAN.jpg --name NAME)"
    )


class HandPack:
    """A user's captured handwriting: single-char + ligature tiles & metrics."""

    def __init__(self, path: PathLike) -> None:
        self.dir = Path(path)
        meta = json.loads((self.dir / "hand.json").read_text())
        self.version: int = int(meta.get("version", 1))
        self.name: str = meta.get("name", self.dir.name)
        self.cap_px: float = float(meta.get("cap_px", 96))
        self.space_advance: float = float(meta.get("space_advance", 0.5 * self.cap_px))
        self._glyphs: Dict[str, List[dict]] = {
            k: list(v) for k, v in meta.get("glyphs", {}).items() if v
        }
        self._ligatures: Tuple[str, ...] = tuple(
            sorted((k for k in self._glyphs if len(k) > 1), key=len, reverse=True)
        )
        self._cache: Dict[str, Image.Image] = {}

    @classmethod
    def load(cls, name_or_path: PathLike) -> "HandPack":
        return cls(resolve_pack(name_or_path))

    def has(self, token: str) -> bool:
        return bool(self._glyphs.get(token))

    @property
    def covered(self) -> Sequence[str]:
        return tuple(self._glyphs.keys())

    @property
    def ligatures(self) -> Tuple[str, ...]:
        """Multi-character connected tokens present in this pack."""
        return self._ligatures

    def samples_for(self, token: str) -> List[dict]:
        return list(self._glyphs.get(token, ()))

    def tokenize(self, text: str, use_ligatures: bool = True) -> Tuple[str, ...]:
        """Tokenize ``text`` using captured multi-char ligatures when enabled."""
        if not use_ligatures or not self._ligatures:
            return tuple(text)
        return tokenize_with_ligatures(text, self._ligatures)

    def _coverage(self, fname: str) -> Image.Image:
        if fname not in self._cache:
            self._cache[fname] = Image.open(self.dir / fname).convert("L")
        return self._cache[fname]

    def sample(self, ch: str, rng: random.Random) -> Optional[dict]:
        """Pick one glyph variant for ``ch`` (legacy uniform helper)."""
        opts = self._glyphs.get(ch)
        if not opts:
            return None
        if len(opts) == 1:
            return opts[0]
        return opts[rng.randrange(len(opts))]

    def sample_contextual(
        self,
        token: str,
        *,
        prev_ch: str,
        next_ch: str,
        index: int,
        rng: random.Random,
        jitter: float = 1.0,
        recent_idx: Optional[int] = None,
    ) -> Tuple[Optional[dict], Optional[int]]:
        """Pick a glyph variant conditioned on neighbor context + anti-repeat.

        Guarantees:
          * When ``len(opts) >= 2`` and ``recent_idx`` is provided, never picks
            the exact same variant index twice in a row for repeated characters
            (e.g. ``"book"``, ``"letter"``, ``"banana"``).
          * Prefers variants whose captured ``prev`` / ``next`` / ``pos`` match
            the target transition anatomically.
          * When ``jitter == 0.0``, selection is 100% deterministic from
            neighbor context + position (no RNG consumption dependence), keeping
            unseeded ``jitter=0`` renders byte-identical across runs.
        """
        opts = self._glyphs.get(token)
        if not opts:
            return None, None
        if len(opts) == 1:
            # Always draw once from rng so RNG stream stays well-defined.
            rng.random()
            return opts[0], 0

        target_ex = exit_class(prev_ch)
        target_en = entry_class(next_ch)
        target_pos = word_position(prev_ch, next_ch)

        candidates: List[Tuple[int, float]] = []
        for idx, rec in enumerate(opts):
            if recent_idx is not None and idx == recent_idx and len(opts) > 1:
                continue
            score = 1.0
            r_prev = rec.get("prev")
            r_next = rec.get("next")
            r_pos = rec.get("pos")
            if r_prev is not None:
                if r_prev == prev_ch:
                    score += 3.0
                elif exit_class(r_prev) == target_ex:
                    score += 1.4
            if r_next is not None:
                if r_next == next_ch:
                    score += 2.5
                elif entry_class(r_next) == target_en:
                    score += 1.2
            if r_pos is not None and r_pos == target_pos:
                score += 1.0
            candidates.append((idx, score))

        if not candidates:
            candidates = [(0, 1.0)]

        draw = rng.random()
        if jitter <= 0.0:
            # Deterministic context-conditioned choice (with anti-repeat intact).
            h = context_hash(token, prev_ch, next_ch, index)
            # Pick among highest-scoring tier deterministically by context hash.
            best_score = max(s for _, s in candidates)
            top = [i for i, s in candidates if s >= best_score - 1e-6]
            chosen = top[h % len(top)]
            return opts[chosen], chosen

        total = sum(s for _, s in candidates)
        thresh = draw * total
        acc = 0.0
        chosen = candidates[-1][0]
        for idx, s in candidates:
            acc += s
            if thresh <= acc:
                chosen = idx
                break
        return opts[chosen], chosen

    def advance(self, ch: str, rec: Optional[dict], scale: float) -> float:
        if rec is None or not ch.strip():
            return self.space_advance * scale
        return float(rec["advance"]) * scale

    def nominal_advance(self, ch: str, scale: float) -> float:
        """A stable (sample-independent) advance for ``ch`` — for canvas sizing."""
        opts = self._glyphs.get(ch)
        if not opts:
            return self.space_advance * scale
        return max(float(o["advance"]) for o in opts) * scale

    def glyph_tile(
        self, rec: dict, scale: float, color: Tuple[int, int, int]
    ) -> Tuple[Image.Image, float]:
        """Return ``(rgba_tile, baseline_y)`` — the inked glyph tinted to color."""
        cov = self._coverage(rec["file"])
        w = max(1, int(round(rec["w"] * scale)))
        h = max(1, int(round(rec["h"] * scale)))
        cov = cov.resize((w, h), resample=Image.BICUBIC)
        tile = Image.new("RGBA", (w, h), (color[0], color[1], color[2], 0))
        tile.putalpha(cov)
        return tile, float(rec["baseline_off"]) * scale

    def delete_sample(self, token: str, sample_index: int) -> bool:
        """Remove one bad/smudged sample from the pack and persist ``hand.json``."""
        opts = self._glyphs.get(token)
        if not opts or sample_index < 0 or sample_index >= len(opts):
            return False
        removed = opts.pop(sample_index)
        fpath = self.dir / removed["file"]
        if fpath.is_file():
            fpath.unlink()
        self._cache.pop(removed["file"], None)
        if not opts:
            self._glyphs.pop(token, None)
        self._ligatures = tuple(
            sorted((k for k in self._glyphs if len(k) > 1), key=len, reverse=True)
        )
        meta_path = self.dir / "hand.json"
        meta = json.loads(meta_path.read_text())
        meta["glyphs"] = self._glyphs
        meta["glyph_count"] = sum(len(v) for v in self._glyphs.values())
        meta_path.write_text(json.dumps(meta, indent=2))
        return True
