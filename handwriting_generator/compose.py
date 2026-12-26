"""Write new words out of pieces of real ones.

Works like the speech engines that splice recordings of a real voice. For each
word it considers every sample of every letter and finds the cheapest chain:
staying inside a word the person actually wrote is free, hopping to another
word costs more the worse the two strokes would meet, and letters taken from a
similar neighbourhood are preferred. So "the" usually comes out as a "the" they
wrote, "thermal" reuses "the" plus the best-fitting rest, and letters used a
moment ago step aside so nothing looks stamped.

Lengths are in x-heights (the height of an "x" is 1) until the page is drawn,
so a small preview and a 300 dpi print have exactly the same layout.
"""

from __future__ import annotations

import copy
import functools
import threading
from collections import OrderedDict, defaultdict
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from scipy import ndimage as ndi

from .fonts import default_font_path
from .hand import Hand, Word
from .split import BODY, NOBODY, PROFILE_ROWS, PROFILE_TOP, body, clearance, owners, profile

HOP = 0.7  # price of leaving a written word mid-way
TIRED = 1.3  # price of a letter used just now, fading over the next line or so
DOUBTFUL = 0.15  # letters less recognisable than this may be split wrongly
MOST = 72  # samples of one letter worth weighing at a time
BLEND = 0.55  # how far from a join its height may be eased into its neighbour

_END, _GAP, _JOIN = 0, 1, 2
_CAPITALS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_ROUND, _TALL, _TAIL, _HIGH = set("acdegoqs"), set("bdfhklt"), set("gjpqyzf"), set("orvwb")
_POINTS = set(".,:;-")


@dataclass
class Piece:
    """A run of neighbouring letters lifted from one written word."""

    word: Word
    start: int
    stop: int
    x: float = 0.0  # where its first split lands, from the start of the new word
    ease_left: float = 0.0  # raise its ends so the strokes meet
    ease_right: float = 0.0
    bridge: Optional[Tuple[float, ...]] = None  # stroke joining it to the piece before

    @property
    def width(self) -> float:
        return (self.word.cuts[self.stop] - self.word.cuts[self.start]) / self.word.x_height


@dataclass
class Written:
    """One new word, laid out but not yet drawn."""

    pieces: List[Piece]
    edges: Tuple[np.ndarray, np.ndarray]  # outline, see split.profile
    missing: List[str] = field(default_factory=list)

    @property
    def left(self) -> float:
        return float(self.edges[0].min(initial=np.inf)) if np.isfinite(self.edges[0]).any() else 0.0

    @property
    def right(self) -> float:
        return float(self.edges[1].max(initial=-np.inf)) if np.isfinite(self.edges[1]).any() else 0.0

    def follow(self, previous: "Written", space: float) -> float:
        """How far after ``previous``'s origin this word starts."""
        gap = body(*previous.edges)[1] + space - body(*self.edges)[0]
        crowded = max(0.28, 0.35 * space) - clearance(previous.edges[1], self.edges[0])
        return max(gap, crowded)


class Scribe:
    """A hand indexed for writing. Build once, then call :meth:`write` per word."""

    def __init__(self, hand: Optional[Hand]) -> None:
        self.hand = hand
        self.words = [w for w in hand.words if w.status == "ok" and w.x_height > 0] if hand else []
        spots = [(k, i) for k, w in enumerate(self.words) for i in range(len(w.text))]
        self._word = np.array([k for k, _ in spots], np.int64)
        self._at = np.array([i for _, i in spots], np.int64)
        by_char: Dict[str, List[int]] = defaultdict(list)
        n = len(spots)
        self._before, self._after = np.empty(n, "<U1"), np.empty(n, "<U1")
        self._score = np.ones(n)
        self._enter, self._leave = np.zeros((n, 4)), np.zeros((n, 4))
        self._pen = np.zeros(n)
        met: Dict[str, List[float]] = defaultdict(lambda: [0.0, 0.0])
        self._gaps: Dict[str, List[float]] = defaultdict(list)
        for s, (k, i) in enumerate(spots):
            w = self.words[k]
            if w.inked(i):
                by_char[w.text[i]].append(s)
            self._before[s] = w.text[i - 1] if i else ""
            self._after[s] = w.text[i + 1] if i + 1 < len(w.text) else ""
            if w.scores:
                self._score[s] = w.scores[i]
            self._pen[s] = w.pen
            if i and w.joins:
                join = w.joins[i - 1]
                state = [_JOIN, *join] if len(join) == 3 else [_GAP, *(join[:1] or [0.2]), 0.0, 0.0]
                self._enter[s] = state
                self._leave[s - 1] = state
                pair = w.text[i - 1] + w.text[i]
                for key in (pair, w.text[i - 1], ""):
                    met[key][0] += len(join) == 3
                    met[key][1] += 1
                if len(join) == 1:
                    self._gaps[pair].append(join[0])
                    self._gaps[""].append(join[0])
        self._by_char = {c: np.array(ids) for c, ids in by_char.items()}
        self._before_kind = np.array([_kind(c, True) for c in self._before.tolist()], "<U7")
        self._after_kind = np.array([_kind(c, False) for c in self._after.tolist()], "<U7")
        # How far this person reaches above and below the line, which decides how much
        # room their lines need.
        self.tall = self._reach("bdhkl" + _CAPITALS, 1, 1.75)
        self.deep = -self._reach("gjpqy", 2, -1.0)
        self.room = 0.95 * (self.tall + self.deep)
        # Anything far beyond that has a stroke of the next line's stuck to it, so it
        # is avoided and has no say in what's usual for its letter.
        shapes = [self._shape(s) for s in range(n)]
        stuck = np.array([bool(v) and (v[1] > 1.4 * self.tall or -v[2] > 2.3 * self.deep) for v in shapes], bool)
        self._odd = 3.0 * stuck
        for ids in self._by_char.values():
            self._odd[ids] += _oddness([[] if stuck[s] else shapes[s] for s in ids])
        self._met = dict(met)
        self._tired = np.zeros(n)
        self.pen = float(np.median([w.pen for w in self.words])) if self.words else 0.13
        self.lean = float(np.median([w.slant for w in self.words])) if self.words else 0.05
        spaces = [w.space for w in self.words if w.space > 0]
        self.space = float(np.clip(np.median(spaces), 0.75, 2.2)) if len(spaces) >= 5 else 1.05
        self._cut, self._lifted = _Recent(160), _Recent(1200)

    def _shape(self, s: int) -> List[float]:
        shapes = self.words[self._word[s]].shapes
        return shapes[self._at[s]] if shapes else []

    def _reach(self, letters: str, which: int, usual: float) -> float:
        """Median top (1) or bottom (2) of some letters; ``usual`` until a few are known."""
        seen = [self._shape(s)[which] for c in letters for s in self._by_char.get(c, ()) if self._shape(s)]
        return float(np.clip(np.median(seen), min(0.7 * usual, 2.2 * usual), max(0.7 * usual, 2.2 * usual))
                     if len(seen) >= 3 else usual)

    def knows(self, ch: str) -> bool:
        return ch in self._by_char

    def can_write(self, ch: str) -> bool:
        """Whether ``ch`` can be drawn at all, if need be from the built-in font. That has no emoji, for one."""
        return self.knows(ch) or bool(_font_ink(ch).any())

    def join_chance(self, a: str, b: str) -> float:
        """How likely this person is to join ``a`` to ``b``, from what they wrote."""
        guess = 0.0
        # Digits, marks and capitals after capitals stand alone unless seen otherwise.
        usual = (("", 1.0), (a, 2.0)) if a.isalpha() and b.islower() else ()
        for key, trust in (*usual, (a + b, 1.0)):
            joined, seen = self._met.get(key, (0.0, 0.0))
            guess = (joined + trust * guess) / (seen + trust)
        return guess

    # -- choosing ---------------------------------------------------------------

    def write(self, text: str, rng: np.random.Generator, variation: float = 1.0) -> Written:
        """Compose one word (no spaces) from this hand, or the built-in font."""
        pieces: List[Piece] = []
        missing: List[str] = []
        i = 0
        while i < len(text):
            if not self.knows(text[i]):
                if text[i] not in missing:
                    missing.append(text[i])
                if self.can_write(text[i]):
                    pieces.append(Piece(font_letter(text[i], round(self.tall, 1), round(self.pen, 2)), 0, 1))
                i += 1
                continue
            j = i
            while j < len(text) and self.knows(text[j]):
                j += 1
            pieces += self._chain(text, i, j, rng, variation)
            i = j
        return self._place(pieces, missing, rng, variation)

    def _chain(self, text: str, start: int, stop: int, rng, variation: float) -> List[Piece]:
        """Cheapest chain of samples for ``text[start:stop]``."""
        layers, costs, backs = [], [], []
        for p in range(start, stop):
            ids = self._by_char[text[p]]
            own = self._fit(ids, text[p - 1] if p else "", text[p + 1] if p + 1 < len(text) else "")
            own = own + 0.35 * variation * rng.gumbel(size=len(ids))
            if len(ids) > MOST:
                keep = np.zeros(len(ids), bool)
                keep[np.argpartition(own, MOST)[:MOST]] = True
                if layers:  # never drop the letter that carries straight on
                    keep |= np.isin(ids, layers[-1] + 1) & (self._at[ids] > 0)
                ids, own = ids[keep], own[keep]
            if not layers:
                costs.append(own)
                backs.append(np.zeros(len(ids), np.int64))
            else:
                step = self._hops(layers[-1], ids, self.join_chance(text[p - 1], text[p]))
                total = costs[-1][:, None] + step
                best = total.argmin(0)
                backs.append(best)
                costs.append(total[best, np.arange(len(ids))] + own)
            layers.append(ids)
        k = int(costs[-1].argmin())
        picked = []
        for ids, back in zip(reversed(layers), reversed(backs)):
            picked.append(int(ids[k]))
            k = int(back[k])
        picked.reverse()
        self._tired *= 0.985 ** len(picked)
        self._tired[picked] += 1.0
        pieces: List[Piece] = []
        for s in picked:
            w, i = self.words[self._word[s]], int(self._at[s])
            last = pieces[-1] if pieces else None
            if last is not None and last.word is w and last.stop == i:
                last.stop = i + 1
            else:
                pieces.append(Piece(w, i, i + 1))
        return pieces

    def _fit(self, ids: np.ndarray, before: str, after: str) -> np.ndarray:
        """How badly each sample suits this spot, before considering its neighbours."""
        doubt = np.maximum(0.0, 1.0 - self._score[ids] / DOUBTFUL)
        return (0.8 * (1.0 - self._score[ids]) + 1.8 * doubt + self._odd[ids] + TIRED * self._tired[ids]
                + _strangeness(self._before[ids], self._before_kind[ids], before, leaving=True)
                + _strangeness(self._after[ids], self._after_kind[ids], after, leaving=False)
                + 2.5 * np.abs(np.log(np.maximum(self._pen[ids], 0.02) / max(self.pen, 0.02))))

    def _hops(self, a: np.ndarray, b: np.ndarray, chance: float) -> np.ndarray:
        """Cost of following each sample in ``a`` with each in ``b``."""
        out, into = self._leave[a][:, None], self._enter[b][None]
        both = (out[..., 0] == _JOIN) & (into[..., 0] == _JOIN)
        neither = (out[..., 0] != _JOIN) & (into[..., 0] != _JOIN)
        slide, rest = _slide(out[..., 1], out[..., 2], into[..., 1], into[..., 2])
        slope = np.abs(out[..., 2] - into[..., 2])
        thick = np.abs(out[..., 3] - into[..., 3]) / 0.12
        meet = (np.minimum((rest / 0.14) ** 2, 9.0) * 0.5 + 1.1 * np.abs(slide)
                + np.minimum(slope, 3.0) * 0.22 + np.minimum(thick, 3.0) * 0.12)
        cost = np.where(both, HOP + meet + 1.8 * (1.0 - chance),
                        np.where(neither, 0.45 * HOP + 2.6 * chance, HOP + 0.8 + 1.0 * chance))
        natural = (b[None] == a[:, None] + 1) & (self._word[a][:, None] == self._word[b][None])
        return np.where(natural, 0.0, cost)

    # -- placing ----------------------------------------------------------------

    def _place(self, pieces: List[Piece], missing: List[str], rng, variation: float) -> Written:
        nothing = np.full(PROFILE_ROWS, np.inf)
        left_edge, right_edge = nothing, -nothing
        for prev, piece in zip([None, *pieces], pieces):
            if prev is not None:
                self._follow(prev, piece, right_edge, rng, variation)
            left, right = self.outline(piece)
            left_edge, right_edge = np.minimum(left_edge, left + piece.x), np.maximum(right_edge, right + piece.x)
        return Written(pieces, (left_edge, right_edge), missing)

    def _follow(self, prev: Piece, piece: Piece, right_edge: np.ndarray, rng, variation: float) -> None:
        """Put ``piece`` after ``prev``, joined or not. ``right_edge`` outlines all that came before."""
        a, b = prev.word.text[prev.stop - 1], piece.word.text[piece.start]
        right, left = self.outline(prev)[1], self.outline(piece)[0]
        out = prev.word.joins[prev.stop - 1] if prev.stop < len(prev.word.text) and prev.word.joins else []
        into = piece.word.joins[piece.start - 1] if piece.start > 0 and piece.word.joins else []
        borrowed = _FONT in (prev.word.source, piece.word.source)
        if (len(out) == len(into) == 3) or (not borrowed and self.join_chance(a, b) > 0.5):
            # Strokes that ended in the air are joined at their tips.
            leave = (prev.width, *out) if len(out) == 3 else (*_tip(right, 1), self.pen)
            enter = (0.0, *into) if len(into) == 3 else (*_tip(left, -1), self.pen)
            slide, rest = _slide(*(np.array(v) for v in (*leave[1:3], *enter[1:3])))
            prev.ease_right, piece.ease_left = 0.5 * float(rest), -0.5 * float(rest)
            meet = prev.x + leave[0]
            piece.x = meet + float(slide) - enter[0]
            piece.bridge = (
                meet, leave[1] + prev.ease_right, leave[2],
                piece.x + enter[0], enter[1] + piece.ease_left, enter[2],
                0.5 * (min(leave[3], 1.6 * self.pen) + min(enter[3], 1.6 * self.pen)),
            )
            return
        # With no joining stroke to run into, a borrowed letter in joined writing just touches.
        gap = 0.0 if borrowed and self.join_chance(a, b) > 0.5 else self._gap(a, b)
        gap += 0.05 * variation * float(rng.normal())
        if (a in _POINTS or b in _POINTS) and np.isfinite(left.min() - right_edge.max()):
            # It would get lost tucked under a leaning digit.
            piece.x = max(0.08, gap) + body(-right_edge, right_edge)[1] - body(left, -left)[0]
        else:
            piece.x = gap - clearance(right_edge, left)

    def _gap(self, a: str, b: str) -> float:
        everyone = self._gaps.get("") or [0.16]
        usual = float(np.median(everyone))
        own = self._gaps.get(a + b)
        if not own:
            return usual
        return float((np.sum(own) + 2.0 * usual) / (len(own) + 2.0))

    # -- letters lifted from words --------------------------------------------------

    def letters(self, word: Word) -> Tuple[np.ndarray, np.ndarray, list]:
        """``(ink, owner of each pixel, outline of each letter)`` for a written word."""
        return self._cut.get(word.id, lambda: self._cut_up(word))

    def _cut_up(self, word: Word) -> Tuple[np.ndarray, np.ndarray, list]:
        if word.source == _FONT:
            ink = _font_ink(word.text, round(word.pen * word.x_height, 1))
        else:
            ink = self.hand.ink(word).astype(np.float32) / 255.0
        owner = owners(ink, word.text, word.cuts, word.baseline, word.x_height, word.slant)
        outlines = [profile(owner == i, word.baseline, word.x_height, word.slant) for i in range(len(word.text))]
        return ink, owner, outlines

    def outline(self, piece: Piece) -> Tuple[np.ndarray, np.ndarray]:
        """Left and right edges of a piece, measured from its first split."""
        outlines = self.letters(piece.word)[2][piece.start: piece.stop]
        zero = piece.word.cuts[piece.start] / piece.word.x_height
        return (np.min([o[0] for o in outlines], 0) - zero, np.max([o[1] for o in outlines], 0) - zero)

    def lift(self, piece: Piece) -> np.ndarray:
        """The ink of a piece's own letters, on the canvas of the word it came from."""
        ink, owner, _ = self.letters(piece.word)
        keep = (owner >= piece.start) & (owner < piece.stop)
        keep |= (owner == NOBODY) & ndi.binary_dilation(keep, np.ones((3, 3)))
        return np.where(keep, ink, 0.0)

    def lifted(self, piece: Piece) -> Tuple[np.ndarray, int, int]:
        """:meth:`lift` cropped to its ink, with the crop's left and top. Cached."""
        return self._lifted.get((piece.word.id, piece.start, piece.stop), lambda: _crop(self.lift(piece)))


class _Recent:
    """The last ``size`` things made, by key. Threads may share one."""

    def __init__(self, size: int) -> None:
        self._size, self._kept, self._lock = size, OrderedDict(), threading.Lock()

    def get(self, key: Any, make: Callable[[], Any]) -> Any:
        with self._lock:
            if key in self._kept:
                self._kept.move_to_end(key)
                return self._kept[key]
        made = make()
        with self._lock:
            self._kept[key] = made
            while len(self._kept) > self._size:
                self._kept.popitem(last=False)
        return made


def _crop(ink: np.ndarray) -> Tuple[np.ndarray, int, int]:
    rows, cols = np.nonzero(ink.max(1) > 0.02)[0], np.nonzero(ink.max(0) > 0.02)[0]
    if not len(rows):
        return np.zeros((0, 0), np.float32), 0, 0
    x0, y0 = max(0, int(cols[0]) - 1), max(0, int(rows[0]) - 1)
    return np.ascontiguousarray(ink[y0: rows[-1] + 2, x0: cols[-1] + 2], np.float32), x0, y0


def _oddness(shapes: List[List[float]]) -> np.ndarray:
    """Extra cost for samples unlike the writer's other samples of that letter.

    A badly split letter, or one with a stranger's stroke attached, sticks out
    from the rest. Needs a few samples to know what's normal.
    """
    known = [k for k, s in enumerate(shapes) if s]
    cost = np.zeros(len(shapes))
    if len(known) < 3:
        return cost
    x = np.array([shapes[k] for k in known])
    usual = np.median(x, 0)
    spread = 1.4826 * np.median(np.abs(x - usual), 0)
    slack = np.array([0.12, 0.14, 0.14, 0.12 * max(1.0, usual[3]), 0.07, 0.09, 0.05, 0.07])
    off = np.abs(x - usual) / (spread + slack)
    worst = np.sort(off, 1)[:, -3:].mean(1)
    cost[known] = np.clip(0.9 * (worst - 1.4), 0.0, 4.0)
    return cost


def _tip(edge: np.ndarray, side: int) -> Tuple[float, float, float]:
    """``(x, height, slope)`` of the outermost ink on the right (1) or left (-1) of an
    outline: where a stroke that isn't joined to anything ends or begins."""
    rows = edge[BODY] if np.isfinite(edge[BODY]).any() else edge
    top = PROFILE_TOP - 0.1 * (BODY.start if rows is not edge else 0)
    far = np.where(np.isfinite(rows), side * rows, -np.inf)
    k = int(np.argmax(far))
    # A stroke leaves by rising to its tip, and a new one rises away from its own.
    j = min(len(rows) - 1, k + 2) if side > 0 else max(0, k - 2)
    run = side * (rows[k] - rows[j]) if np.isfinite(rows[j]) else 0.0
    slope = 0.1 * abs(j - k) / run if run > 0.02 else 3.0
    return float(rows[k]), top - 0.1 * (k + 0.5), float(np.clip(slope, 0.4, 3.0))


def _slide(out_height, out_slope, in_height, in_slope):
    """How to make two strokes meet: ``(move the second along, height left over)``.

    A rising stroke cut lower down simply needs to run on a little further, as a
    pen would, so the second letter slides along the stroke. Flat strokes can't
    absorb a difference that way; what's left is eased out over both letters.
    """
    slope = 0.5 * (out_slope + in_slope)
    steep = np.abs(slope) > 0.35
    slide = np.where(steep, (in_height - out_height) / np.where(steep, slope, 1.0), 0.0)
    slide = np.clip(slide, -0.3, 0.45)
    return slide, in_height - out_height - slope * slide * steep


def _strangeness(seen: np.ndarray, kinds: np.ndarray, wanted: str, leaving: bool) -> np.ndarray:
    """Cost of a sample whose neighbour was ``seen``, one of ``kinds``, where ``wanted`` is needed."""
    same = seen == wanted
    edge = (seen == "") != (wanted == "")
    return np.where(same, 0.0, np.where(edge, 0.75, np.where(kinds == _kind(wanted, leaving), 0.22, 0.42)))


@functools.lru_cache(maxsize=512)
def _kind(ch: str, leaving: bool) -> str:
    """Letters that push their neighbour's pen the same way."""
    if not ch or not ch.isalpha():
        return ch and "mark"
    if ch.isupper():
        return "capital"
    if leaving:
        return "high" if ch in _HIGH else "tail" if ch in _TAIL else "low"
    return "round" if ch in _ROUND else "tall" if ch in _TALL else "tail" if ch in _TAIL else "short"


# -- characters the hand hasn't learned -------------------------------------------------

_FONT = "font"
_FONT_X = 64.0


@functools.lru_cache(maxsize=1024)
def font_letter(ch: str, tall: float = 1.75, pen: float = 0.13) -> Word:
    """A stand-in from the built-in font, shaped like a stored word.

    ``tall`` is how high this writer's tall letters reach, so a borrowed capital
    stands as high as their own, and ``pen`` how wide their pen is.
    """
    ink = _font_ink(ch)
    base = _font()[1]
    top = base - float(np.nonzero(ink.max(1) > 0.1)[0].min(initial=int(base)))
    # Calling its x-height smaller is what makes the letter come out larger.
    size = _FONT_X * (top / _FONT_X / tall if ch.isupper() or ch.isdigit() or ch in "bdfhkl" else 1.0)
    cols = np.nonzero(_font_ink(ch, round(pen * size, 1)).max(0) > 0.1)[0]
    lo, hi = (float(cols[0]), float(cols[-1] + 1)) if len(cols) else (0.0, 0.5 * _FONT_X)
    return Word(
        id=f"font-{ord(ch):x}-{tall}-{pen}", text=ch, ink="", w=ink.shape[1], h=ink.shape[0], baseline=base,
        x_height=size, slant=0.0, pen=pen, cuts=[lo, hi], source=_FONT,
    )


@functools.lru_cache(maxsize=1)
def _font() -> Tuple[ImageFont.FreeTypeFont, float]:
    path = str(default_font_path())
    probe = ImageFont.truetype(path, 200)
    x_height = -probe.getbbox("x", anchor="ls")[1]
    font = ImageFont.truetype(path, round(200 * _FONT_X / x_height))
    return font, float(int(2.9 * _FONT_X))


@functools.lru_cache(maxsize=512)
def _font_ink(ch: str, pen: float = 0.0) -> np.ndarray:
    """The built-in letter, redrawn with a pen ``pen`` pixels wide if one is given."""
    font, base = _font()
    box = font.getbbox(ch, anchor="ls")
    im = Image.new("L", (int(box[2] - min(0, box[0])) + 24, int(4.6 * _FONT_X)), 0)
    ImageDraw.Draw(im).text((12 - min(0, box[0]), base), ch, font=font, fill=255, anchor="ls")
    ink = np.asarray(im, np.float32) / 255.0
    if not pen or not ink.any():
        return ink
    away = ndi.distance_transform_edt(~_middle_lines(ink > 0.5))
    return np.clip(0.5 * pen + 0.5 - away, 0.0, 1.0).astype(np.float32)


def _middle_lines(mask: np.ndarray) -> np.ndarray:
    """Peel strokes down to one pixel wide without breaking them (Zhang and Suen, 1984)."""
    img, peeling = np.pad(mask, 1).astype(np.uint8), True
    while peeling:
        peeling = False
        for first in (True, False):
            # The eight neighbours, clockwise from the one above.
            ring = [np.roll(img, by, (0, 1)) for by in
                    ((1, 0), (1, -1), (0, -1), (-1, -1), (-1, 0), (-1, 1), (0, 1), (1, 1))]
            count = sum(ring)
            turns = sum((a == 0) & (b == 1) for a, b in zip(ring, ring[1:] + ring[:1]))
            up, right, down, left = ring[::2]
            side = (up & right & down) | (right & down & left) if first else (up & right & left) | (up & down & left)
            edge = (img == 1) & (count >= 2) & (count <= 6) & (turns == 1) & (side == 0)
            if edge.any():
                img[edge], peeling = 0, True
    lines = img[1:-1, 1:-1] > 0
    # A dot can be peeled away to nothing.
    parts, count = ndi.label(mask, np.ones((3, 3)))
    for k in set(range(1, count + 1)) - set(np.unique(parts[lines]).tolist()):
        y, x = ndi.center_of_mass(parts == k)
        lines[int(round(y)), int(round(x))] = True
    return lines


@functools.lru_cache(maxsize=3)
def _cached(path: str, created: str, revision: int) -> Scribe:
    return Scribe(Hand(path))


def scribe_for(hand: Optional[Hand]) -> Scribe:
    """A scribe for this hand. Its index is reused while the hand hasn't changed,
    but which letters were just used is its own, so no page depends on another.
    """
    if hand is None:
        return Scribe(None)
    scribe = copy.copy(_cached(str(hand.path), hand.created, hand.revision))
    scribe._tired = np.zeros_like(scribe._tired)
    return scribe


__all__ = ["BLEND", "Piece", "Scribe", "Written", "font_letter", "scribe_for"]
