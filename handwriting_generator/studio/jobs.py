"""The engine calls that run in worker processes.

Each takes a store that was built for the signed-in account, never a path, and
returns bytes or JSON-ready values.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
from collections import Counter, OrderedDict
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
from PIL import Image

from .. import learn, photo, prompts, render, sheet, style
from ..errors import HandwritingError
from ..hand import Hand, HandStore, Word
from ..render import MAX_PAGES
from .photos import PhotoBox

__all__ = ["MAX_PAGES"]

_recent: "OrderedDict[Tuple[Any, ...], Hand]" = OrderedDict()
_overviews: "OrderedDict[Tuple[str, int, int], Dict[str, Any]]" = OrderedDict()


def ready() -> None:
    """Does nothing. Calling it makes a new worker import the engine."""


def summary(store: HandStore, hand: Hand) -> Dict[str, Any]:
    return {**hand.summary(), "revision": revision(store, hand)}


def revision(store: HandStore, hand: Hand) -> int:
    """A revision no other hand shares.

    Images are cached for a year under this number. Counting from 1 would let a
    browser show a deleted hand's writing for a new hand of the same name, or
    one account's writing to the next person who signs in on that computer.
    """
    seed = f"{store.root}|{hand.id}|{hand.created}".encode()
    return (int.from_bytes(hashlib.sha256(seed).digest()[:4], "big") << 20) + hand.revision


def word_item(w: Word) -> Dict[str, Any]:
    return {
        "id": w.id, "text": w.text, "status": w.status, "reason": w.reason, "score": w.score,
        "source": w.source, "w": w.w, "h": w.h, "baseline": w.baseline, "x_height": w.x_height,
        "slant": w.slant, "cuts": w.cuts, "scores": w.scores,
    }


def summaries(store: HandStore) -> List[Dict[str, Any]]:
    """Every readable hand, most recently changed first."""
    found = []
    for hand_id in store.ids():
        with contextlib.suppress(HandwritingError, OSError):
            found.append(_overview(store, hand_id))
    return sorted(found, key=lambda h: h["updated"], reverse=True)


def _overview(store: HandStore, hand_id: str) -> Dict[str, Any]:
    """A hand's summary, kept until its file changes: reading one can mean 5,000 words."""
    path = store.hands_dir / hand_id / "hand.json"
    now = path.stat()
    key = (str(path), now.st_ino, now.st_mtime_ns)
    if key not in _overviews:
        _overviews[key] = summary(store, store.open(hand_id))
        while len(_overviews) > 2000:
            _overviews.popitem(last=False)
    _overviews.move_to_end(key)
    return _overviews[key]


def storage_used(store: HandStore) -> int:
    return store.usage_bytes()


def detail(store: HandStore, hand_id: str) -> Dict[str, Any]:
    hand = _open(store, hand_id)
    best: Dict[str, Tuple[float, str, int]] = {}
    for w in hand.words:
        if w.status == "ok":
            for i, ch in enumerate(w.text):
                score = w.scores[i] if w.scores else w.score
                if w.inked(i) and (ch not in best or score > best[ch][0]):
                    best[ch] = (score, w.id, i)
    coverage = []
    for ch, count in hand.coverage().items():
        item: Dict[str, Any] = {"char": ch, "count": count}
        if ch in best:
            item["word"], item["index"] = best[ch][1:]
        coverage.append(item)
    per_source = Counter(w.source for w in hand.words)
    return {
        **summary(store, hand),
        "coverage": coverage,
        "traits": style.traits(hand),
        "sources": [
            {"id": sid, "kind": str(s.get("kind", "")), "label": str(s.get("label", "")),
             "words": per_source[sid], "added": str(s.get("added", ""))}
            for sid, s in hand.sources.items() if isinstance(s, dict)
        ],
    }


def words(
    store: HandStore, hand_id: str, status: str, letter: str, offset: int, limit: int,
) -> Dict[str, Any]:
    found = _open(store, hand_id).words_with(letter, status)
    found.sort(key=lambda w: w.status != "review")
    return {"words": [word_item(w) for w in found[offset:offset + limit]], "total": len(found)}


def next_words(store: HandStore, hand_id: str, count: int, skip: Sequence[str], max_letters: int) -> List[str]:
    return prompts.next_words(_open(store, hand_id), count, skip, max_letters)


def passage(store: HandStore, hand_id: str) -> List[str]:
    return prompts.passage(_open(store, hand_id))


def sheet_pdf(sheet_style: str) -> bytes:
    return sheet.sheet_pdf(sheet_style)


def photo_preview(image: bytes) -> Tuple[bytes, int, int]:
    return photo.preview(image)


def photo_text(photos: PhotoBox, photo_id: str, crop: Optional[List[float]], turn: int) -> str:
    return photo.read_text(photos.original(photo_id), crop=crop, turn=turn)


def learn_strokes(
    store: HandStore, hand_id: str, words: List[Dict[str, Any]], source: Optional[str],
) -> Dict[str, Any]:
    hand = store.open(hand_id)
    return _learned(store, hand, learn.learn_strokes(hand, words, source))


def learn_photo(
    store: HandStore, photos: PhotoBox, hand_id: str, photo_id: str, text: str,
    crop: Optional[List[float]], turn: int,
) -> Dict[str, Any]:
    hand = store.open(hand_id)
    report = learn.learn_photo(hand, photos.original(photo_id), text, crop=crop, turn=turn)
    return _learned(store, hand, report)


def learn_sheet(store: HandStore, photos: PhotoBox, hand_id: str, photo_id: str) -> Dict[str, Any]:
    hand = store.open(hand_id)
    return _learned(store, hand, learn.learn_sheet(hand, photos.original(photo_id)))


def edit_word(
    store: HandStore, hand_id: str, word_id: str, cuts: Optional[List[float]], text: Optional[str],
) -> Dict[str, Any]:
    return word_item(learn.edit_word(store.open(hand_id), word_id, cuts=cuts, text=text))


def import_hand(store: HandStore, data: bytes) -> Dict[str, Any]:
    return summary(store, store.import_hand(data))


def export_hand(store: HandStore, hand_id: str) -> bytes:
    return store.open(hand_id).export()


def specimen(store: HandStore, hand_id: str, text: str, height: int, ink: str) -> Tuple[bytes, int]:
    hand = _open(store, hand_id)
    return render.specimen_png(hand, text, height, ink), revision(store, hand)


def letter(store: HandStore, hand_id: str, word_id: str, index: int) -> Tuple[bytes, int]:
    hand = _open(store, hand_id)
    return render.letter_png(hand, word_id, index), revision(store, hand)


def word_ink(store: HandStore, hand_id: str, word_id: str) -> bytes:
    hand = _open(store, hand_id)
    alpha = hand.ink(hand.word(word_id))
    ink = np.zeros((*alpha.shape, 2), np.uint8)
    ink[..., 1] = alpha
    buf = io.BytesIO()
    Image.fromarray(ink).save(buf, format="PNG", compress_level=1)
    return buf.getvalue()


def preview(
    store: HandStore, hand_id: Optional[str], text: str, options: Dict[str, Any], page: int,
) -> Tuple[bytes, int]:
    hand = None if hand_id is None else _open(store, hand_id)
    return render.preview_png(hand, text, render.RenderOptions(**options), page)


def export(
    store: HandStore, hand_id: Optional[str], text: str, options: Dict[str, Any], fmt: str, page: int,
) -> bytes:
    hand = None if hand_id is None else _open(store, hand_id)
    return render.export_file(hand, text, render.RenderOptions(**options), fmt, page)


def _learned(store: HandStore, hand: Hand, report: learn.LearnReport) -> Dict[str, Any]:
    return {
        "added": [word_item(w) for w in report.added],
        "skipped": [{"text": s["text"], "reason": s["reason"]} for s in report.skipped],
        "hand": summary(store, hand),
    }


def _open(store: HandStore, hand_id: str) -> Hand:
    """Open a hand for reading, reusing the last ones with their ink already loaded.

    A page of the app asks for dozens of small images from the same hand. Saving
    a hand always replaces hand.json, so an unchanged file means an unchanged hand.
    """
    if hand_id not in store.ids():
        return store.open(hand_id)  # raises the usual error
    path = store.hands_dir / hand_id / "hand.json"
    try:
        st = path.stat()
    except FileNotFoundError:
        return store.open(hand_id)
    key = (str(path), st.st_ino, st.st_mtime_ns, st.st_size)
    if key not in _recent:
        _recent[key] = store.open(hand_id)
        while len(_recent) > 2:
            _recent.popitem(last=False)
    _recent.move_to_end(key)
    return _recent[key]
