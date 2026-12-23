"""Measure how someone writes. (Placeholder; the real engine replaces this.)"""

from __future__ import annotations

from typing import Any, Dict, Optional

from .hand import Hand


def traits(hand: Hand) -> Optional[Dict[str, Any]]:
    if sum(w.status == "ok" for w in hand.words) < 3:
        return None
    return {"joined": 0.5, "slant_deg": 5.0, "x_height_ratio": 0.5, "pen": 0.1, "looks": "mixed"}
