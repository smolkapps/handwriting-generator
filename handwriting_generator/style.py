"""Measure how someone writes, from the words they wrote."""

from __future__ import annotations

from typing import Any, Dict, Optional

import numpy as np

from .hand import LOWER, UPPER, Hand

_LETTERS = set(LOWER + UPPER)


def traits(hand: Hand) -> Optional[Dict[str, Any]]:
    """What the studio shows: joins, lean, proportions, pen. ``None`` if unknown."""
    words = [w for w in hand.words if w.status == "ok"]
    pairs = [j for w in words for a, b, j in zip(w.text, w.text[1:], w.joins) if a in _LETTERS and b in _LETTERS]
    if len(words) < 3 or len(pairs) < 6:
        return None
    joined = float(np.mean([len(j) == 3 for j in pairs]))
    lean = float(np.median([w.slant for w in words]))
    tall = [w.baseline / w.x_height for w in words if set(w.text) & set("bdfhkl" + UPPER)]
    return {
        "joined": round(joined, 3),
        "slant_deg": round(float(np.degrees(np.arctan(lean))), 1),
        "x_height_ratio": round(1.0 / float(np.median(tall)), 3) if tall else None,
        "pen": round(float(np.median([w.pen for w in words])), 3),
        "looks": looks(joined),
    }


def looks(joined: float) -> str:
    return "cursive" if joined >= 0.65 else "print" if joined <= 0.2 else "mixed"


__all__ = ["looks", "traits"]
