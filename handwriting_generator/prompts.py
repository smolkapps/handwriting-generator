"""Choose what to write next. (Placeholder list; the real engine replaces this.)"""

from __future__ import annotations

from typing import List, Sequence

from .hand import Hand

_WORDS = ("quick", "brown", "jumps", "lazy", "vexed", "good", "write", "about", "think", "Friday", "Alex", "42")


def next_words(hand: Hand, count: int, skip: Sequence[str] = (), max_letters: int = 12) -> List[str]:
    have = {w.text for w in hand.words} | set(skip)
    return [w for w in _WORDS if w not in have and len(w) <= max_letters][:count]


def passage(hand: Hand) -> List[str]:
    return ["The quick brown fox jumps", "over the lazy dog while five", "wizards vex Jack."]
