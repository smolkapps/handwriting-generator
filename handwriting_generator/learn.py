"""Learn letters from captured writing. (Placeholder splits; the real engine replaces this.)"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence

import numpy as np
from PIL import Image, ImageDraw

from .errors import HandwritingError
from .hand import Hand, NewWord, Word
from .photo import open_photo


@dataclass
class LearnReport:
    added: List[Word] = field(default_factory=list)
    skipped: List[Dict[str, str]] = field(default_factory=list)


def learn_strokes(hand: Hand, words: Sequence[Dict[str, Any]]) -> LearnReport:
    report, new = LearnReport(), []
    for w in words:
        pts = [p for s in w["strokes"] for p in s]
        if len(pts) < 2:
            report.skipped.append({"text": w["text"], "reason": "Nothing was written."})
            continue
        x0, y0 = min(p[0] for p in pts) - 6, min(p[1] for p in pts) - 6
        size = (int(max(p[0] for p in pts) - x0 + 6), int(max(p[1] for p in pts) - y0 + 6))
        im = Image.new("L", size, 0)
        d = ImageDraw.Draw(im)
        for s in w["strokes"]:
            d.line([(p[0] - x0, p[1] - y0) for p in s], fill=255, width=max(2, int(w["pen"])))
        n = len(w["text"])
        new.append(NewWord(
            text=w["text"], ink=np.asarray(im), baseline=w["baseline"] - y0, x_height=w["x_height"],
            slant=0.0, pen=w["pen"] / w["x_height"], cuts=list(np.linspace(0, size[0], n + 1)),
            joins=[[0.3, 0.1, 0.1]] * (n - 1), scores=[0.9] * n, score=0.9,
            status="review" if n > 9 else "ok",
            reason="Check where the letters split." if n > 9 else "",
        ))
    report.added = hand.add_words("screen", new)
    return report


def learn_photo(hand: Hand, image: bytes, text: str, *, crop=None, turn: int = 0) -> LearnReport:
    im = open_photo(image, crop=crop, turn=turn)
    words = text.split()
    if not words:
        raise HandwritingError("Type what the page says so each letter can be matched.")
    im.thumbnail((900, 900))
    ink = 255 - np.asarray(im)
    n = len(words[0])
    return LearnReport(added=hand.add_words("photo", [NewWord(
        text=words[0], ink=ink, baseline=ink.shape[0] * 0.7, x_height=ink.shape[0] * 0.3, slant=0.0,
        pen=0.1, cuts=list(np.linspace(0, ink.shape[1], n + 1)), joins=[[0.3, 0.1, 0.1]] * (n - 1),
        scores=[0.9] * n, score=0.9)]))


def learn_sheet(hand: Hand, image: bytes) -> LearnReport:
    return learn_photo(hand, image, "sheet")


def edit_word(hand: Hand, word_id: str, *, cuts: Optional[Sequence[float]] = None,
              text: Optional[str] = None) -> Word:
    word = hand.word(word_id)
    if text is not None:
        word.text = text.strip()
        word.cuts = list(np.linspace(0, word.w, len(word.text) + 1))
    if cuts is not None:
        word.cuts = [float(c) for c in cuts]
    word.joins, word.scores, word.status, word.reason = [], [], "ok", ""
    return hand.replace_word(word)
