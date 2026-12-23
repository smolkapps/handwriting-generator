"""A learned handwriting, stored as the words someone actually wrote.

Each word keeps its ink plus the places where one letter ends and the next
begins. Keeping whole words rather than a box of loose letters is what lets the
renderer reuse real joins: the "th" written in "math" goes into "meth" intact.

On disk a hand is one self-contained folder::

    hands/<id>/hand.json        everything except the ink
    hands/<id>/ink/<word>.png   one greyscale image per word (0 paper, 255 ink)

Several processes may touch the same hand at once (studio workers, the CLI), so
every change runs under a file lock, re-reads the manifest, and replaces it
atomically.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import secrets
import shutil
import threading
import time
import zipfile
from collections import OrderedDict
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple, Union

import numpy as np
from PIL import Image

from .errors import HandwritingError, LimitReached, NotFound, UnreadableImage

PathLike = Union[str, Path]

FORMAT = 3
LOWER = "abcdefghijklmnopqrstuvwxyz"
UPPER = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
DIGITS = "0123456789"
MARKS = ".,!?'\"-:;()&@#/$%"
CHARSET = LOWER + UPPER + DIGITS + MARKS

SIDES = ("", "right", "left")
STYLES = ("", "print", "cursive", "mixed")
STATUSES = ("ok", "review")

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_WORD_ID_RE = re.compile(r"^[a-z0-9]{4,32}$")
_INK_NAME_RE = re.compile(r"^(ink/)?[A-Za-z0-9_-]{1,80}\.png$")

MAX_NAME = 80
MAX_WORD_LETTERS = 40
MAX_INK_SIDE = 4096


@dataclass(frozen=True)
class Limits:
    """How much one account may store. ``None`` means unlimited."""

    hands: Optional[int] = None
    words_per_hand: Optional[int] = None
    total_bytes: Optional[int] = None


@dataclass
class Word:
    """One written word (or a lone character) and where its letters split.

    ``cuts`` has ``len(text) + 1`` entries: letter ``i`` spans ``cuts[i]`` to
    ``cuts[i + 1]``. Each cut is the x position where a line leaning with the
    writing (``slant`` = pixels right per pixel up) crosses the baseline.

    ``joins`` describes each interior cut as ``[height, slope, thickness]`` of
    the stroke crossing it, or ``[gap]`` when the pen was lifted there. ``pen`` is
    the stroke width and ``space`` the gap to the next word. ``shapes`` sums up
    each letter's form so odd ones stand out (see ``split.shape``). All are in
    x-heights, so they compare across pages and pens.
    """

    id: str
    text: str
    ink: str
    w: int
    h: int
    baseline: float
    x_height: float
    slant: float = 0.0
    pen: float = 0.0
    cuts: List[float] = field(default_factory=list)
    joins: List[List[float]] = field(default_factory=list)
    scores: List[float] = field(default_factory=list)
    shapes: List[List[float]] = field(default_factory=list)
    score: float = 1.0
    status: str = "ok"
    reason: str = ""
    source: str = ""
    line: int = 0
    space: float = 0.0

    @classmethod
    def from_json(cls, raw: Dict[str, Any]) -> "Word":
        """Build from untrusted JSON, keeping only known, well-typed fields."""
        text = raw.get("text")
        if not isinstance(text, str) or not text or len(text) > MAX_WORD_LETTERS:
            raise HandwritingError("A word in this handwriting has no readable text.")
        ink = raw.get("ink")
        if not isinstance(ink, str) or not _INK_NAME_RE.match(ink):
            raise HandwritingError("A word in this handwriting has no ink image.")
        wid = raw.get("id")
        if not isinstance(wid, str) or not _WORD_ID_RE.match(wid):
            raise HandwritingError("A word in this handwriting has a bad id.")
        cuts = _floats(raw.get("cuts"))
        if len(cuts) != len(text) + 1 or any(b < a for a, b in zip(cuts, cuts[1:])):
            raise HandwritingError(f"The letter splits for {text!r} are damaged.")
        joins = [_floats(j)[:3] for j in raw.get("joins") or [] if isinstance(j, list)]
        if len(joins) != len(text) - 1:
            joins = []
        scores = _floats(raw.get("scores"))
        shapes = [_floats(v)[:8] for v in raw.get("shapes") or [] if isinstance(v, list)]
        if len(shapes) != len(text) or any(len(v) != 8 for v in shapes):
            shapes = []
        status = raw.get("status")
        x_height = _number(raw.get("x_height"), 0.0)
        if not 2.0 <= x_height <= MAX_INK_SIDE:
            raise HandwritingError(f"The size of {text!r} is damaged.")
        return cls(
            id=wid,
            text=text,
            ink=ink,
            w=int(_number(raw.get("w"), 0)),
            h=int(_number(raw.get("h"), 0)),
            baseline=_number(raw.get("baseline"), 0.0),
            x_height=x_height,
            slant=max(-1.5, min(1.5, _number(raw.get("slant"), 0.0))),
            pen=_number(raw.get("pen"), 0.0),
            cuts=cuts,
            joins=joins,
            scores=scores if len(scores) == len(text) else [],
            shapes=shapes,
            score=_number(raw.get("score"), 1.0),
            status=status if status in STATUSES else "review",
            reason=str(raw.get("reason") or "")[:200],
            source=str(raw.get("source") or "")[:32],
            line=int(_number(raw.get("line"), 0)),
            space=_number(raw.get("space"), 0.0),
        )


@dataclass
class NewWord:
    """What a capture path hands over for storage; the hand assigns the id."""

    text: str
    ink: np.ndarray
    baseline: float
    x_height: float
    slant: float
    pen: float
    cuts: List[float]
    joins: List[List[float]]
    scores: List[float]
    score: float
    shapes: List[List[float]] = field(default_factory=list)
    status: str = "ok"
    reason: str = ""
    line: int = 0
    space: float = 0.0


def trusted(scores: Sequence[float]) -> List[bool]:
    """Which samples of one character can be used, from how recognisable each is.

    One that looks nothing like its letter is probably the wrong stretch of ink. It
    counts once there are three, because then it may be how this person writes it.
    """
    return [score >= 0.02 or len(scores) >= 3 for score in scores]


def default_home() -> Path:
    """Where hands live unless told otherwise (``$HANDWRITING_HOME`` overrides)."""
    base = os.environ.get("HANDWRITING_HOME")
    return Path(base).expanduser() if base else Path.home() / ".handwriting-generator"


class HandStore:
    """All the handwritings belonging to one account.

    A store only ever resolves names inside its own folder. The studio gives
    each account its own store, so one account has no way to name another's.
    """

    def __init__(self, root: Optional[PathLike] = None, limits: Limits = Limits()) -> None:
        self.root = Path(root) if root is not None else default_home()
        self.limits = limits

    @property
    def hands_dir(self) -> Path:
        return self.root / "hands"

    def ids(self) -> List[str]:
        if not self.hands_dir.is_dir():
            return []
        return sorted(
            p.name
            for p in self.hands_dir.iterdir()
            if _ID_RE.match(p.name) and (p / "hand.json").is_file()
        )

    def all(self) -> List["Hand"]:
        """Every readable hand, most recently changed first."""
        hands = []
        for hid in self.ids():
            with contextlib.suppress(HandwritingError):
                hands.append(self.open(hid))
        return sorted(hands, key=lambda h: h.updated, reverse=True)

    def open(self, hand_id: str) -> "Hand":
        if not isinstance(hand_id, str) or not _ID_RE.match(hand_id):
            raise NotFound("That handwriting doesn't exist.")
        path = self.hands_dir / hand_id
        if not (path / "hand.json").is_file():
            raise NotFound("That handwriting doesn't exist.")
        return Hand(path, limits=self.limits)

    def create(
        self, name: str, *, writer: str = "", side: str = "", style: str = "",
        hand_id: Optional[str] = None,
    ) -> "Hand":
        info = _clean_info(name=name, writer=writer, side=side, style=style)
        self._check_count()
        self.hands_dir.mkdir(parents=True, exist_ok=True)
        base = hand_id or _slug(info["name"])
        if not _ID_RE.match(base):
            raise HandwritingError("Use letters, numbers, dots, dashes or underscores.")
        if hand_id and (self.hands_dir / hand_id).exists():
            raise HandwritingError(f"A handwriting called {hand_id!r} already exists.")
        for path in self._free_paths(base):
            try:
                path.mkdir()
            except FileExistsError:
                continue  # someone else just took that name
            now = _now()
            _write_json(
                path / "hand.json",
                {"format": FORMAT, **info, "created": now, "updated": now,
                 "revision": 1, "sources": {}, "words": []},
            )
            return Hand(path, limits=self.limits)
        raise HandwritingError("Too many handwritings share that name.")

    def open_or_create(self, hand_id: str, **info: str) -> "Hand":
        try:
            return self.open(hand_id)
        except NotFound:
            return self.create(info.pop("name", hand_id), hand_id=hand_id, **info)

    def delete(self, hand_id: str) -> None:
        path = self.open(hand_id).path
        # Rename first so a half-finished delete never looks like a usable hand.
        doomed = self.hands_dir / f".deleting-{hand_id}-{secrets.token_hex(4)}"
        path.rename(doomed)
        shutil.rmtree(doomed, ignore_errors=True)

    def usage_bytes(self) -> int:
        return _tree_bytes(self.hands_dir)

    def sweep(self) -> None:
        """Clear away imports and deletes that were stopped halfway, long ago."""
        with contextlib.suppress(OSError):
            for entry in os.scandir(self.hands_dir):
                if entry.name.startswith((".importing-", ".deleting-")) and entry.stat().st_mtime < time.time() - 3600:
                    shutil.rmtree(entry.path, ignore_errors=True)

    def import_hand(self, data: bytes, *, name: Optional[str] = None) -> "Hand":
        """Rebuild a hand from an exported file, trusting nothing inside it.

        It is put together out of sight and only then given its name, so stopping
        halfway never leaves half a handwriting in the list.
        """
        meta, inks = _read_archive(data, self.limits)
        info = _clean_info(
            name=name or meta["name"], writer=meta["writer"], side=meta["side"], style=meta["style"])
        self._check_count()
        room = self.limits.total_bytes
        if room is not None and self.usage_bytes() + sum(map(len, inks.values())) > room:
            raise LimitReached("That handwriting doesn't fit in your remaining storage.")
        self.hands_dir.mkdir(parents=True, exist_ok=True)
        draft = self.hands_dir / f".importing-{secrets.token_hex(6)}"
        draft.mkdir()
        try:
            _unpack(draft, info, meta, inks)
            for path in self._free_paths(_slug(info["name"])):
                with contextlib.suppress(OSError):  # someone else just took that name
                    draft.rename(path)
                    return Hand(path, limits=self.limits)
            raise HandwritingError("Too many handwritings share that name.")
        finally:
            shutil.rmtree(draft, ignore_errors=True)

    def _check_count(self) -> None:
        if self.limits.hands is not None and len(self.ids()) >= self.limits.hands:
            raise LimitReached(
                f"You can keep up to {self.limits.hands} handwritings. Delete one to add another."
            )

    def _free_paths(self, base: str) -> Iterator[Path]:
        for attempt in range(1, 1000):
            path = self.hands_dir / (base if attempt == 1 else f"{base[:58]}-{attempt}")
            if not path.exists():
                yield path


class Hand:
    """One person's writing in one style: "my cursive", "left hand", "Dana"."""

    def __init__(self, path: PathLike, *, limits: Limits = Limits()) -> None:
        self.path = Path(path)
        self.id = self.path.name
        self._limits = limits
        self._ink: "OrderedDict[str, np.ndarray]" = OrderedDict()
        self._ink_lock = threading.Lock()
        self._load(self._read())

    @classmethod
    def load(cls, name_or_path: PathLike, home: Optional[PathLike] = None) -> "Hand":
        """Open by folder path, or by name inside the default home."""
        direct = Path(name_or_path)
        if (direct / "hand.json").is_file():
            return cls(direct)
        try:
            return HandStore(home).open(str(name_or_path))
        except NotFound:
            raise NotFound(
                f"There is no handwriting called {str(name_or_path)!r}. "
                "See what you have with: handwrite hands"
            ) from None

    # -- reading ---------------------------------------------------------------

    def words_with(self, letter: str = "", status: str = "") -> List[Word]:
        """Words filtered by a letter they contain and/or review status."""
        return [
            w for w in self.words
            if (not letter or letter in w.text) and (not status or w.status == status)
        ]

    def word(self, word_id: str) -> Word:
        for w in self.words:
            if w.id == word_id:
                return w
        raise NotFound("That word is no longer in this handwriting.")

    def ink(self, word: Word) -> np.ndarray:
        """The word's ink as a read-only uint8 array (0 paper, 255 full ink)."""
        with self._ink_lock:
            if word.id in self._ink:
                self._ink.move_to_end(word.id)
                return self._ink[word.id]
        try:
            with Image.open(self.path / word.ink) as im:
                arr = np.asarray(im.convert("L"), dtype=np.uint8)
        except (OSError, ValueError) as exc:
            raise UnreadableImage(f"The ink for {word.text!r} is missing or damaged.") from exc
        arr.flags.writeable = False
        with self._ink_lock:
            self._ink[word.id] = arr
            while len(self._ink) > 1500:
                self._ink.popitem(last=False)
        return arr

    def coverage(self) -> Dict[str, int]:
        """How many trusted samples there are of each character."""
        scores: Dict[str, List[float]] = {ch: [] for ch in CHARSET}
        for w in self.words:
            if w.status == "ok":
                for i, ch in enumerate(w.text):
                    scores.setdefault(ch, []).append(w.scores[i] if w.scores else 1.0)
        return {ch: sum(trusted(seen)) for ch, seen in scores.items()}

    def summary(self) -> Dict[str, Any]:
        """JSON-ready overview used by the studio's lists and the CLI."""
        counts = self.coverage()
        basics = LOWER + UPPER + DIGITS
        return {
            "id": self.id,
            "name": self.name,
            "writer": self.writer,
            "side": self.side,
            "style": self.style,
            "words": sum(1 for w in self.words if w.status == "ok"),
            "needs_review": sum(1 for w in self.words if w.status == "review"),
            "letters_learned": sum(1 for c in basics if counts[c]),
            "letters_total": len(basics),
            "missing": "".join(c for c in CHARSET if not counts[c]),
            "revision": self.revision,
            "created": self.created,
            "updated": self.updated,
        }

    # -- changing --------------------------------------------------------------

    def update_info(
        self, *, name: Optional[str] = None, writer: Optional[str] = None,
        side: Optional[str] = None, style: Optional[str] = None,
    ) -> None:
        with self._edit() as meta:
            meta.update(_clean_info(
                name=meta["name"] if name is None else name,
                writer=meta["writer"] if writer is None else writer,
                side=meta["side"] if side is None else side,
                style=meta["style"] if style is None else style,
            ))

    def add_words(
        self, kind: str, new: Sequence[NewWord], label: str = "", source: Optional[str] = None,
    ) -> List[Word]:
        """Store freshly captured words as one source, so they can be undone together.

        ``source`` adds to an earlier one, so a session of writing on screen,
        saved word by word, still counts as one thing.
        """
        if not new:
            return []
        if self.sources.get(source or "", {}).get("kind") != kind:
            source = secrets.token_hex(4)
        encoded = [(secrets.token_hex(6), n, _encode_ink(n.ink)) for n in new]
        self._check_room(len(new), sum(len(png) for _, _, png in encoded))
        (self.path / "ink").mkdir(exist_ok=True)
        added: List[Word] = []
        try:
            for wid, n, png in encoded:
                (self.path / "ink" / f"{wid}.png").write_bytes(png)
                added.append(Word(
                    id=wid, text=n.text, ink=f"ink/{wid}.png",
                    w=int(n.ink.shape[1]), h=int(n.ink.shape[0]),
                    baseline=round(float(n.baseline), 2), x_height=round(float(n.x_height), 2),
                    slant=round(float(n.slant), 4), pen=round(float(n.pen), 3),
                    cuts=[round(float(c), 2) for c in n.cuts],
                    joins=[[round(float(v), 3) for v in j] for j in n.joins],
                    scores=[round(float(s), 3) for s in n.scores],
                    shapes=[[round(float(v), 2) for v in s] for s in n.shapes],
                    score=round(float(n.score), 3), status=n.status, reason=n.reason,
                    source=source, line=int(n.line), space=round(float(n.space), 3),
                ))
            with self._edit() as meta:
                known = meta["sources"].setdefault(
                    source, {"kind": kind, "label": label[:MAX_NAME], "added": _now(), "words": 0})
                known["words"] = int(_number(known.get("words"), 0)) + len(added)
                meta["words"].extend(asdict(w) for w in added)
                self._sweep_ink({raw["ink"] for raw in meta["words"]})
        except BaseException:
            for wid, _, _ in encoded:
                (self.path / "ink" / f"{wid}.png").unlink(missing_ok=True)
            raise
        return added

    def _sweep_ink(self, wanted: set) -> None:
        """Remove ink left behind by a save that was stopped partway, long ago."""
        with contextlib.suppress(OSError):
            for entry in os.scandir(self.path / "ink"):
                if f"ink/{entry.name}" not in wanted and entry.stat().st_mtime < time.time() - 3600:
                    os.unlink(entry.path)

    def replace_word(self, word: Word) -> Word:
        """Save an edited word (moved splits, corrected text, confirmed status)."""
        checked = Word.from_json(asdict(word))
        with self._edit() as meta:
            for i, raw in enumerate(meta["words"]):
                if raw["id"] == checked.id:
                    meta["words"][i] = asdict(checked)
                    break
            else:
                raise NotFound("That word is no longer in this handwriting.")
        return self.word(checked.id)

    def remove_word(self, word_id: str) -> None:
        self._remove(lambda raw: raw["id"] == word_id)

    def remove_source(self, source_id: str) -> int:
        """Undo a whole page or writing session. Returns how many words went."""
        return self._remove(lambda raw: raw.get("source") == source_id)

    def _remove(self, doomed: Any) -> int:
        with self._edit() as meta:
            gone = [raw for raw in meta["words"] if doomed(raw)]
            if not gone:
                raise NotFound("That word is no longer in this handwriting.")
            meta["words"] = [raw for raw in meta["words"] if not doomed(raw)]
            left = {raw.get("source") for raw in meta["words"]}
            meta["sources"] = {k: v for k, v in meta["sources"].items() if k in left}
        for raw in gone:
            if _INK_NAME_RE.match(raw["ink"]):
                (self.path / raw["ink"]).unlink(missing_ok=True)
            with self._ink_lock:
                self._ink.pop(raw["id"], None)
        return len(gone)

    def export(self) -> bytes:
        """The whole hand as one ``.zip`` that :meth:`HandStore.import_hand` accepts."""
        buf = io.BytesIO()
        with self._lock(), zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            meta = self._read()
            zf.writestr("hand.json", json.dumps(meta, ensure_ascii=False))
            for raw in meta["words"]:
                ink = self.path / raw["ink"]
                if ink.is_file():
                    zf.write(ink, raw["ink"], compress_type=zipfile.ZIP_STORED)
        return buf.getvalue()

    # -- internals -------------------------------------------------------------

    def _load(self, meta: Dict[str, Any]) -> None:
        self.name: str = meta["name"]
        self.writer: str = meta["writer"]
        self.side: str = meta["side"]
        self.style: str = meta["style"]
        self.created: str = meta["created"]
        self.updated: str = meta["updated"]
        self.revision: int = meta["revision"]
        self.sources: Dict[str, Dict[str, Any]] = meta["sources"]
        self.words: List[Word] = []
        for raw in meta["words"]:
            with contextlib.suppress(HandwritingError):
                self.words.append(Word.from_json(raw))

    def _read(self) -> Dict[str, Any]:
        try:
            meta = json.loads((self.path / "hand.json").read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise NotFound("That handwriting doesn't exist.") from None
        except (OSError, ValueError) as exc:
            raise HandwritingError(f"The handwriting {self.path.name!r} is damaged.") from exc
        if not isinstance(meta, dict):
            raise HandwritingError(f"The handwriting {self.path.name!r} is damaged.")
        if "glyphs" in meta:
            meta = _upgrade_glyph_pack(meta, self.path)
        return _normalise_meta(meta, self.path.name)

    @contextlib.contextmanager
    def _edit(self) -> Iterator[Dict[str, Any]]:
        with self._lock():
            meta = self._read()
            yield meta
            meta["format"] = FORMAT
            meta["revision"] = int(meta["revision"]) + 1
            meta["updated"] = _now()
            _write_json(self.path / "hand.json", meta)
        self._load(meta)

    @contextlib.contextmanager
    def _lock(self) -> Iterator[None]:
        with _file_lock(self.path / ".lock"):
            yield

    def _check_room(self, words: int, new_bytes: int) -> None:
        cap = self._limits.words_per_hand
        if cap is not None and len(self.words) + words > cap:
            raise LimitReached(f"A handwriting can hold up to {cap:,} words.")
        cap = self._limits.total_bytes
        if cap is not None and _tree_bytes(self.path.parent) + new_bytes > cap:
            raise LimitReached("Your storage is full. Delete a handwriting to make room.")


# -- helpers -------------------------------------------------------------------


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _number(value: Any, default: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    value = float(value)
    return value if np.isfinite(value) else default


def _floats(value: Any) -> List[float]:
    if not isinstance(value, (list, tuple)):
        return []
    return [_number(v, 0.0) for v in value]


def _slug(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60].strip("-")
    return slug or "hand"


def _clean_info(*, name: Any, writer: Any, side: Any, style: Any) -> Dict[str, str]:
    name = " ".join(str(name or "").split())
    writer = " ".join(str(writer or "").split())
    if not name:
        raise HandwritingError("Give this handwriting a name.")
    if len(name) > MAX_NAME or len(writer) > MAX_NAME:
        raise HandwritingError(f"Keep names under {MAX_NAME} characters.")
    if any(ord(c) < 32 for c in name + writer):
        raise HandwritingError("Names can't contain control characters.")
    if side not in SIDES:
        raise HandwritingError("Choose left or right hand.")
    if style not in STYLES:
        raise HandwritingError("Choose print, cursive or mixed.")
    return {"name": name, "writer": writer, "side": side, "style": style}


def _normalise_meta(meta: Dict[str, Any], folder: str) -> Dict[str, Any]:
    if int(_number(meta.get("format"), FORMAT)) > FORMAT:
        raise HandwritingError("This handwriting was saved by a newer version. Update to open it.")
    words = meta.get("words")
    sources = meta.get("sources")
    created = str(meta.get("created") or "")
    return {
        "format": FORMAT,
        "name": str(meta.get("name") or folder)[:MAX_NAME],
        "writer": str(meta.get("writer") or "")[:MAX_NAME],
        "side": meta.get("side") if meta.get("side") in SIDES else "",
        "style": meta.get("style") if meta.get("style") in STYLES else "",
        "created": created,
        "updated": str(meta.get("updated") or created),
        "revision": int(_number(meta.get("revision"), 1)),
        "sources": sources if isinstance(sources, dict) else {},
        "words": [w for w in words if isinstance(w, dict)] if isinstance(words, list) else [],
    }


def _upgrade_glyph_pack(meta: Dict[str, Any], folder: Path) -> Dict[str, Any]:
    """Read a v1/v2 pack (loose letter tiles) as if each tile were a tiny word.

    Those tiles never recorded an x-height, so take it from the letters that
    are exactly one x-height tall. Joined pairs have no recorded split between
    their letters, so only single characters carry over.
    """
    glyphs = {k: v for k, v in dict(meta.get("glyphs") or {}).items() if len(k) == 1 and v}
    cap = _number(meta.get("cap_px"), 96.0)
    flat = [_number(r.get("h"), 0) for ch in "acemnorsuvwxz" for r in glyphs.get(ch, ())]
    x_height = float(np.median(flat)) if flat else 0.6 * cap
    words = []
    for ch, records in glyphs.items():
        for i, rec in enumerate(records):
            w = _number(rec.get("w"), 0)
            words.append({
                "id": f"v{ord(ch):x}x{i:03d}", "text": ch, "ink": str(rec.get("file")),
                "w": w, "h": _number(rec.get("h"), 0),
                "baseline": _number(rec.get("baseline_off"), 0), "x_height": x_height,
                "cuts": [0.0, w], "joins": [], "score": 1.0, "status": "ok", "source": "upgrade",
            })
    stamp = datetime.fromtimestamp((folder / "hand.json").stat().st_mtime, timezone.utc)
    return {
        "name": meta.get("name") or folder.name, "words": words, "revision": 1,
        "created": stamp.isoformat(timespec="milliseconds"),
        "sources": {"upgrade": {"kind": "upgrade", "label": "", "added": "", "words": len(words)}},
    }


def _unpack(folder: Path, info: Dict[str, str], meta: Dict[str, Any], inks: Dict[str, bytes]) -> None:
    """Write an imported hand's files, checking and re-encoding each one."""
    words: List[Dict[str, Any]] = []
    (folder / "ink").mkdir()
    for raw in meta["words"]:
        word = Word.from_json(raw)
        png = inks.get(word.ink)
        if png is None:
            raise HandwritingError(f"The file is missing the ink for {word.text!r}.")
        ink = _decode_ink(png)
        word.h, word.w = (int(v) for v in ink.shape)
        word.id = secrets.token_hex(6)
        word.ink = f"ink/{word.id}.png"
        (folder / word.ink).write_bytes(_encode_ink(ink))
        words.append(asdict(word))
    now = _now()
    _write_json(folder / "hand.json", {
        "format": FORMAT, **info, "created": now, "updated": now, "revision": 1, "words": words,
        "sources": {
            str(k)[:32]: {
                "kind": str(v.get("kind") or "")[:20], "label": str(v.get("label") or "")[:MAX_NAME],
                "added": str(v.get("added") or "")[:40], "words": int(_number(v.get("words"), 0)),
            }
            for k, v in list(meta["sources"].items())[:2000] if isinstance(v, dict)
        },
    })


def _encode_ink(ink: np.ndarray) -> bytes:
    if ink.ndim != 2 or not ink.size or max(ink.shape) > MAX_INK_SIDE:
        raise HandwritingError("That word is too large to store.")
    buf = io.BytesIO()
    Image.fromarray(np.asarray(ink, dtype=np.uint8)).save(buf, format="PNG", compress_level=6)
    return buf.getvalue()


def _decode_ink(png: bytes) -> np.ndarray:
    try:
        with Image.open(io.BytesIO(png), formats=("PNG",)) as im:
            if max(im.size) > MAX_INK_SIDE or min(im.size) < 1:
                raise HandwritingError("An ink image in this file is too large.")
            return np.asarray(im.convert("L"), dtype=np.uint8)
    except HandwritingError:
        raise
    except Exception as exc:  # Pillow raises many types on malformed input
        raise HandwritingError("An ink image in this file is damaged.") from exc


def _read_archive(data: bytes, limits: Limits) -> Tuple[Dict[str, Any], Dict[str, bytes]]:
    """Validate an exported zip without ever writing its file names to disk."""
    max_words = limits.words_per_hand or 20_000
    max_bytes = limits.total_bytes or 1 << 30
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
        infos = {i.filename: i for i in zf.infolist()}
        if len(infos) > max_words + 5 or sum(i.file_size for i in infos.values()) > max_bytes:
            raise LimitReached("That file is larger than your remaining storage allows.")
        if "hand.json" not in infos or infos["hand.json"].file_size > 64 << 20:
            raise HandwritingError("That file isn't an exported handwriting.")
        meta = json.loads(_read_member(zf, infos["hand.json"]))
        if not isinstance(meta, dict) or not isinstance(meta.get("words"), list):
            raise HandwritingError("That file isn't an exported handwriting.")
        if len(meta["words"]) > max_words:
            raise LimitReached(f"A handwriting can hold up to {max_words:,} words.")
        meta = _normalise_meta(meta, "Imported handwriting")
        inks = {
            name: _read_member(zf, info)
            for name, info in infos.items()
            if _INK_NAME_RE.match(name) and info.file_size <= 8 << 20
        }
    except HandwritingError:
        raise
    except Exception as exc:  # zipfile, zlib and json all fail differently here
        raise HandwritingError("That file isn't an exported handwriting.") from exc
    return meta, inks


def _read_member(zf: zipfile.ZipFile, info: zipfile.ZipInfo) -> bytes:
    """Read one member, refusing to inflate past its declared size."""
    with zf.open(info) as fh:
        data = fh.read(info.file_size + 1)
    if len(data) > info.file_size:
        raise HandwritingError("That file isn't an exported handwriting.")
    return data


def _tree_bytes(folder: Path) -> int:
    total = 0
    if folder.is_dir():
        for base, _dirs, files in os.walk(folder):
            for f in files:
                with contextlib.suppress(OSError):
                    total += os.stat(os.path.join(base, f)).st_size
    return total


def _write_json(path: Path, payload: Dict[str, Any]) -> None:
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, separators=(",", ":"))
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


_LOCAL_LOCKS: Dict[str, threading.RLock] = {}
_LOCAL_LOCKS_GUARD = threading.Lock()


@contextlib.contextmanager
def _file_lock(path: Path, timeout: float = 20.0) -> Iterator[None]:
    """Exclusive lock across threads and processes, on POSIX and Windows."""
    with _LOCAL_LOCKS_GUARD:
        local = _LOCAL_LOCKS.setdefault(str(path), threading.RLock())
    if not local.acquire(timeout=timeout):
        raise HandwritingError("This handwriting is busy. Try again in a moment.")
    try:
        try:
            fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
        except FileNotFoundError:
            raise NotFound("That handwriting doesn't exist.") from None
        try:
            deadline = time.monotonic() + timeout
            while not _try_lock(fd):
                if time.monotonic() > deadline:
                    raise HandwritingError("This handwriting is busy. Try again in a moment.")
                time.sleep(0.02)
            yield
        finally:
            os.close(fd)  # releases the OS lock
    finally:
        local.release()


def _try_lock(fd: int) -> bool:
    try:
        if os.name == "nt":  # pragma: no cover - exercised on Windows only
            import msvcrt

            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


__all__ = [
    "CHARSET", "DIGITS", "Hand", "HandStore", "LOWER", "Limits", "MARKS", "NewWord",
    "UPPER", "Word", "default_home",
]
