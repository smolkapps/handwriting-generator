"""Learn a handwriting from what someone wrote and what it says."""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field, replace
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
from PIL import Image, ImageDraw

from .align import Match, View, align, fit_view, look, read_line
from .errors import HandwritingError, UnreadableImage
from .hand import MAX_WORD_LETTERS, Hand, NewWord, Word
from .ink import Line, body_guesses, comfortable_size, find_lines, ink_from_photo, lean, pen_width
from .letters import ROWS, UNIT, LetterModel, Reading, model
from .photo import Crop, open_photo
from .split import (
    NOBODY, STAND_IN, body, describe_joins, drop_crumbs, owners, profile, shape, touches,
)

_STORE_X = 64.0  # ink is kept at most this many pixels per x-height
_DRAW_X = 48.0  # on-screen strokes are drawn at this size

SURE, USABLE = 0.17, 0.06  # typical letter likeness for "learned" and "check this one"
STRANGE = 0.02  # a letter less recognisable than this may be the wrong stretch of ink
_CHECK = "Check where the letters split."


@dataclass
class LearnReport:
    added: List[Word] = field(default_factory=list)
    skipped: List[Dict[str, str]] = field(default_factory=list)


def learn_photo(hand: Hand, image: bytes, text: str, *, crop: Crop = None, turn: int = 0) -> LearnReport:
    """Learn from a photo or scan of writing, given what it says.

    Line breaks in ``text`` don't matter. Words that can't be found on the page
    are skipped and reported, never guessed.
    """
    words = clean_text(text).split()
    if not words:
        raise HandwritingError("Type what the page says so each letter can be matched.")
    found, missed = _read_any_way_up(
        np.asarray(open_photo(image, crop=crop, turn=turn)), words, _usual_lean(hand))
    report = LearnReport(skipped=[{"text": w, "reason": "It couldn't be found on the page."} for w in missed])
    report.added = keep(hand, "photo", found)
    return report


def keep(hand: Hand, kind: str, new: List[NewWord], source: Optional[str] = None) -> List[Word]:
    """Store what was just learned, after picking out words with a letter someone should look at.

    A letter that can't be recognised is usually a good one that looks like nobody
    else's, and now and then the wrong stretch of ink. New writing would be made from
    either, so a person decides, until there are three and it's clearly their habit.
    """
    seen = Counter(c for w in (*hand.words, *new) if w.status == "ok" for c in w.text)
    for w in new:
        strange = [c for c, s in zip(w.text, w.scores) if s < STRANGE and seen[c] < 3]
        if w.status == "ok" and strange:
            w.status, w.reason = "review", f"Check the \u201c{strange[0]}\u201d most of all."
    return hand.add_words(kind, new, source=source)


def read_known_lines(hand: Hand, lines: List[Line], texts: Sequence[str]) -> Tuple[List[NewWord], List[str]]:
    """Words from lines whose text and place are both known, as on a printed sheet."""
    return _read_page(model(), _size_up(model(), lines, _usual_lean(hand)), " ".join(texts).split())


def learn_strokes(
    hand: Hand, words: Sequence[Dict[str, Any]], source: Optional[str] = None,
) -> LearnReport:
    """Learn from words written on screen, one entry per word (see studio-api.md).

    Pass the ``source`` of earlier words to keep one session together.
    """
    report, new = LearnReport(), []
    usual = _usual_lean(hand)
    sizes = [w.x_height for w in hand.words if hand.sources.get(w.source, {}).get("kind") == "screen"][-40:]
    for entry in words:
        text = clean_text(str(entry["text"])).strip()
        drawn = _draw_strokes(entry)
        if len(text.split()) != 1 or drawn is None:
            report.skipped.append({"text": text, "reason": "Nothing was written."})
            continue
        ink, base, x_height = drawn
        tilt = _settle_lean(lean(ink), usual, len(text))
        guesses = [(base, x_height), (base, 0.75 * x_height), (base, 1.3 * x_height), *body_guesses(ink)]
        size = float(np.median(sizes)) if len(sizes) >= 3 else x_height
        view, found, _ = read_line(model(), ink, [text], tilt, guesses, usual=size)
        if len(sizes) >= 3:  # one word says little about size next to all the others
            size *= (view.x_height / size) ** 0.4
        else:
            size = view.x_height
        made = _file_line(ink, view, found, 0, size, pen_width(ink))
        if made:
            new += [w for _, w in made]
            sizes.append(view.x_height)
        else:
            report.skipped.append({"text": text, "reason": "The letters couldn't be told apart."})
    report.added = keep(hand, "screen", new, source)
    return report


def edit_word(
    hand: Hand, word_id: str, *, cuts: Optional[Sequence[float]] = None, text: Optional[str] = None,
) -> Word:
    """Apply someone's correction. What a person confirms is always trusted.

    New text alone gets splits from the letter model. If the ink doesn't look like
    it, the splits are only a guess and the word waits for someone to check them.
    """
    word, guessed = hand.word(word_id), False
    ink = hand.ink(word).astype(np.float32) / 255.0
    if text is not None and clean_text(text).strip() != word.text:
        text = clean_text(text).strip()
        if len(text.split()) != 1 or len(text) > MAX_WORD_LETTERS:
            raise HandwritingError("Type the one word that is written here.")
        view = look(ink, word.baseline, word.x_height, word.slant)
        (found,), _ = align(model().read(view.image), view.image, [text])
        guessed = cuts is None and (found is None or _likeness(found.scores) < USABLE)
        splits = np.linspace(0.0, word.w, len(text) + 1) if found is None else view.to_source(found.cuts)
        word = replace(word, text=text, cuts=splits.tolist())
    if cuts is not None:
        cuts = [float(c) for c in cuts]
        if len(cuts) != len(word.text) + 1 or any(b <= a for a, b in zip(cuts, cuts[1:])):
            raise HandwritingError("Each letter needs its own space between two splits.")
        if cuts[0] < -word.w or cuts[-1] > 2 * word.w:
            raise HandwritingError("A split is outside the word.")
        word = replace(word, cuts=cuts)
    owner = owners(ink, word.text, word.cuts, word.baseline, word.x_height, word.slant)
    joins = describe_joins(ink, owner, word.cuts, word.baseline, word.x_height, word.slant)
    shapes = [shape(np.where(owner == i, ink, 0.0), word.baseline, word.x_height, word.slant)
              for i in range(len(word.text))]
    return hand.replace_word(replace(
        word, joins=joins, shapes=shapes, scores=[], score=1.0, status="review" if guessed else "ok",
        reason=_CHECK if guessed else "",
    ))


# What a pen writes for the characters that keyboards and word processors put in by themselves.
_TYPED = str.maketrans({
    **dict.fromkeys("\u2018\u2019\u00b4`", "'"), **dict.fromkeys("\u201c\u201d", '"'),
    **dict.fromkeys("\u2010\u2011\u2013\u2014\u2212", "-"), "\u2026": "...",
    "\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl", "\ufb03": "ffi", "\ufb04": "ffl",
    **dict.fromkeys("\r\x0b\x0c\x85\u2028\u2029", "\n"), **dict.fromkeys("\ufe0e\ufe0f"),
})


def plain_text(text: str) -> str:
    """``text`` as a pen would write it: no smart quotes, and nothing invisible."""
    text = unicodedata.normalize("NFC", text.replace("\r\n", "\n")).translate(_TYPED)
    return "".join(
        " " if c.isspace() and c not in "\n\t" else c
        for c in text if c in "\n\t" or unicodedata.category(c) not in ("Cc", "Cf")
    )


def clean_text(text: str) -> str:
    """:func:`plain_text` with every run of spaces and tabs made one space."""
    return re.sub(r"[^\S\n]+", " ", plain_text(text))


# -- pages ------------------------------------------------------------------------


@dataclass
class _Page:
    """Lines of writing and what could be told about them without knowing the words."""

    lines: List[Line]
    leans: np.ndarray
    fits: Dict[int, Tuple[View, Reading, float]]  # the fullest lines, already looked at
    x_height: float
    doubt: float  # how unlike letters those lines are: 0.5 to 1.4 for real writing


def _read_any_way_up(
    gray: np.ndarray, words: List[str], usual: Optional[float],
) -> Tuple[List[NewWord], List[str]]:
    """Read a page of writing, turning it if need be.

    Phones often get this wrong when the paper lies on a table. The words settle it:
    the right way up they are found and look like themselves, usually ten to a hundred
    times more so than any other way. A page that already reads well is never turned.
    """
    best: Tuple[float, List[NewWord], List[str]] = (0.0, [], words)
    problem: Optional[HandwritingError] = None
    for turns in (0, 2, 1, 3):
        try:
            ink = ink_from_photo(comfortable_size(np.rot90(gray, turns)))
        except UnreadableImage as exc:
            problem = problem or exc
            continue
        lines = find_lines(ink)
        if not lines or sum(float(ln.alpha.sum()) for ln in lines) < 0.5 * float(ink.sum()):
            continue  # sideways, most of the ink falls into no line
        problem = HandwritingError(
            "The words didn't match the writing in the photo. Check the text, or crop to just the writing.")
        found, missed = _read_page(model(), _size_up(model(), lines, usual), words)
        sense = sum(len(w.text) * w.score for w in found)
        if sense > best[0]:
            best = (sense, found, missed)
        # The wrong way up, only a long list of figures ever makes this much sense.
        if sense > max(20.0, 0.2 * sum(map(len, words))):
            break
    if not best[1]:
        raise problem or HandwritingError("No lines of writing were found in that photo.")
    return best[1:]


def _size_up(m: LetterModel, lines: List[Line], usual: Optional[float]) -> _Page:
    """Measure the lean and size of a page's writing from its fullest lines."""
    leans = np.array([lean(ln.alpha) for ln in lines])
    ink = np.array([ln.alpha.sum() for ln in lines])
    order = np.argsort(leans)
    middle = float(leans[order][np.searchsorted(np.cumsum(ink[order]), ink.sum() / 2)])
    middle = _settle_lean(middle, usual, 60)
    leans = np.clip(leans, middle - 0.12, middle + 0.12)
    fits: Dict[int, Tuple[View, Reading, float]] = {}
    for i in np.argsort(-ink)[:4]:
        fits[int(i)] = fit_view(m, lines[i].alpha, leans[i], body_guesses(lines[i].alpha))
        sizes = [v.x_height for v, _, _ in fits.values()]
        # One person writes one size on one page. Two full lines that agree settle it.
        if len(sizes) == 2 and max(sizes) < 1.15 * min(sizes):
            break
    doubt = float(np.median([cost for _, _, cost in fits.values()]))
    return _Page(lines, leans, fits, float(np.median(sizes)), doubt)


def _read_page(m: LetterModel, page: _Page, words: List[str]) -> Tuple[List[NewWord], List[str]]:
    """Match a page's text to its lines, wherever the writer broke them."""
    lines, leans, fits, typical = page.lines, page.leans, dict(page.fits), page.x_height
    for i, ln in enumerate(lines):  # the other lines only need their baseline found
        if i in fits and 0.8 < fits[i][0].x_height / typical < 1.25:
            continue
        bases: List[float] = []
        for base, _ in body_guesses(ln.alpha):
            if all(abs(base - b) > 0.15 * typical for b in bases):
                bases.append(base)
        fits[i] = fit_view(m, ln.alpha, leans[i], [(b, typical) for b in bases[:4]], enough=1.1 * page.doubt)
    where = _fill_in(_spread_words([fits[i][:2] for i in range(len(lines))], words))
    mine = {i: [k for k, at in enumerate(where) if at == i] for i in range(len(lines))}
    read = {}
    for i, ks in mine.items():
        if ks:
            view = fits[i][0]
            read[i] = read_line(
                m, lines[i].alpha, [words[k] for k in ks], leans[i], [(view.baseline, view.x_height)])
    # A line that reads much worse than the rest probably has its size wrong. (What
    # counts as good depends on the hand, so lines are compared with each other.)
    usual_cost = float(np.median([cost for _, _, cost in read.values()])) if len(read) > 3 else 0.0
    for i, (view, _, cost) in list(read.items()):
        if cost > max(0.75, 1.3 * usual_cost):
            others = [(view.baseline, view.x_height * k) for k in (0.8, 1.25)] + body_guesses(lines[i].alpha)[:3]
            again = read_line(m, lines[i].alpha, [words[k] for k in mine[i]], leans[i], others)
            if again[2] < cost - 0.05:
                read[i] = again
    if not read:
        return [], words
    # Lines on one page share a pen, and differ in size far less than one line's
    # few letters suggest, so mostly trust the page.
    pen = float(np.median([pen_width(lines[i].alpha) for i in read]))
    page_size = float(np.median([view.x_height for view, _, _ in read.values()]))
    if pen > 0.45 * page_size:  # it's never over a quarter in real writing, so these are specks
        return [], words
    made: List[NewWord] = []
    seen = set()
    for i, (view, found, _) in read.items():
        size = page_size * (view.x_height / page_size) ** 0.35
        new = _file_line(lines[i].alpha, view, found, i, size, pen)
        made += [w for _, w in new]
        seen |= {mine[i][k] for k, _ in new}
    return made, [w for k, w in enumerate(words) if k not in seen]


def _spread_words(lines: Sequence[Tuple[View, Reading]], words: List[str]) -> List[Optional[int]]:
    """Which line each word is on, from aligning the whole text to the whole page."""
    gap = 2 * UNIT
    blank = np.zeros((ROWS, gap), np.float32)
    page = np.concatenate([part for v, _ in lines for part in (v.image, blank)], 1)
    reading = Reading.joined([r for _, r in lines], gap)
    found, _ = align(reading, page, words)
    edges = np.cumsum([v.image.shape[1] + gap for v, _ in lines])
    return [None if f is None else int(np.searchsorted(edges, 0.5 * (f.cuts[0] + f.cuts[-1]), "right"))
            for f in found]


def _fill_in(where: List[Optional[int]]) -> List[Optional[int]]:
    """Place words the first pass lost: between two words on one line is on that line.

    The closer reading that follows has the size right, and drops them again if
    they really aren't there.
    """
    known = [k for k, at in enumerate(where) if at is not None]
    out = list(where)
    for k, at in enumerate(where):
        if at is None and known:
            before = max((i for i in known if i < k), default=known[0])
            after = min((i for i in known if i > k), default=known[-1])
            if where[before] == where[after]:
                out[k] = where[before]
    return out


# -- filing letters -----------------------------------------------------------------


def _file_line(
    ink: np.ndarray, view: View, found: Sequence[Optional[Match]], line: int, size: float, pen: float,
) -> List[Tuple[int, NewWord]]:
    """Cut the matched words out of a line, each with its own ink and nobody else's.

    Returns ``(position in found, word)`` for every word worth keeping.
    """
    matches = [f for f in found if f is not None]
    if not matches:
        return []
    base, tilt = view.baseline, view.lean
    spans = [view.to_source(f.cuts).tolist() for f in matches]
    # Lay out every letter on the line, with a stand-in wherever ink belongs to no
    # word, so a neighbour's tail or a crossed-out word is never filed as a letter.
    text, cuts, first = "", [], []
    for k, (f, span) in enumerate(zip(matches, spans)):
        if k == 0 or span[0] - spans[k - 1][-1] > 0.9 * size:
            left = -1e6 if k == 0 else spans[k - 1][-1] + 0.3 * size
            text += STAND_IN
            cuts.append(left)
            cuts.append(span[0] - (0.35 if k else 0.5) * size)
        else:
            cuts.append(0.5 * (spans[k - 1][-1] + span[0]))
        first.append(len(text))
        text += f.text
        cuts += span[1:-1]
    text += STAND_IN
    cuts += [spans[-1][-1] + 0.5 * size, 1e6]
    if len(text) >= NOBODY:
        return []
    owner = owners(ink, text, cuts, base, size, tilt)
    drop_crumbs(owner, text, cuts, base, size, tilt, pen)
    for k, f in enumerate(matches):
        # A full stop with no ink of its own wasn't written, or can't be told from
        # the end of the last letter. Learn the word without it.
        last = first[k] + len(f.text) - 1
        if len(f.text) > 1 and not f.text[-1].isalnum() and (
                not (owner == last).any() or touches(owner, last, last - 1)):
            owner[owner == last] = last - 1
            matches[k] = replace(f, text=f.text[:-1], cuts=np.delete(f.cuts, -2), scores=f.scores[:-1])
            del spans[k][-2]
    made: List[Tuple[int, NewWord]] = []
    edges = []
    for k, (f, span) in enumerate(zip(matches, spans)):
        mine = (owner >= first[k]) & (owner < first[k] + len(f.text))
        edges.append(body(*profile(mine, base, size, tilt)))
        rows, cols = np.nonzero(mine.any(1))[0], np.nonzero(mine.any(0))[0]
        if not len(rows):
            continue
        y0, y1 = max(0, rows[0] - 2), rows[-1] + 3
        x0, x1 = max(0, cols[0] - 2), cols[-1] + 3
        word = _file_word(
            f, np.where(mine, ink, 0.0)[y0:y1, x0:x1], [c - x0 for c in span], base - y0, size, tilt, pen / size,
        )
        if word is not None:
            word.line = line
            made.append((k, word))
    for k, word in made:
        if k + 1 < len(edges):
            word.space = float(np.clip(edges[k + 1][0] - edges[k][1], 0.0, 3.0))
    return [(matches[k].index, word) for k, word in made]


def _likeness(scores: np.ndarray) -> float:
    """How much a word's letters look like what they should be, one poor letter counting for a lot."""
    return float(np.exp(np.log(np.maximum(scores, 1e-3)).mean()))


def _file_word(f: Match, ink, cuts, base, size, tilt, pen) -> Optional[NewWord]:
    likeness = _likeness(f.scores)
    if likeness < USABLE or len(f.text) > MAX_WORD_LETTERS:
        return None
    if size > _STORE_X:
        k = _STORE_X / size
        dims = (max(1, round(ink.shape[1] * k)), max(1, round(ink.shape[0] * k)))
        kx, ky = dims[0] / ink.shape[1], dims[1] / ink.shape[0]
        ink = np.asarray(Image.fromarray(ink.astype(np.float32)).resize(dims, Image.BOX))
        cuts, base, size = [c * kx for c in cuts], base * ky, size * ky
    owner = owners(ink, f.text, cuts, base, size, tilt)
    joins = describe_joins(ink, owner, cuts, base, size, tilt)
    shapes = [shape(np.where(owner == i, ink, 0.0), base, size, tilt) for i in range(len(f.text))]
    # The least a letter can be is a short stroke, a third as long as an "x" is tall.
    ink_needed = [0.33 * pen * size**2 if ch.isalnum() else 0.0 for ch in f.text]
    empty = [ch for i, ch in enumerate(f.text) if float(ink[owner == i].sum()) <= ink_needed[i]]
    sure = likeness >= SURE and float(f.scores.min()) > 0.004 and not empty
    return NewWord(
        text=f.text, ink=(np.clip(ink, 0, 1) * 255 + 0.5).astype(np.uint8), baseline=base, x_height=size,
        slant=tilt, pen=pen, cuts=cuts, joins=joins, scores=[float(s) for s in f.scores], shapes=shapes,
        score=likeness,
        status="ok" if sure else "review", reason="" if sure else _CHECK,
    )


def _usual_lean(hand: Hand) -> Optional[float]:
    known = [w.slant for w in hand.words if w.status == "ok"]
    return float(np.median(known)) if len(known) >= 6 else None


def _settle_lean(measured: float, usual: Optional[float], letters: int) -> float:
    """A few letters say little about lean, so lean on what's known of the hand."""
    if usual is None:
        return measured
    trust = min(1.0, letters / 14.0)
    return float(usual + np.clip(trust * (measured - usual), -0.18, 0.18))


# -- strokes --------------------------------------------------------------------------


def _draw_strokes(entry: Dict[str, Any]) -> Optional[Tuple[np.ndarray, float, float]]:
    """Draw pen strokes as ink: ``(coverage, baseline, x_height)``."""
    guide = float(entry["x_height"])
    k = _DRAW_X / guide
    strokes = [np.asarray(s, np.float64)[:, [0, 1, 3]] for s in entry["strokes"] if len(s)]
    if not strokes:
        return None
    points = np.concatenate(strokes)
    x0, y0 = points[:, 0].min(), points[:, 1].min()
    extent = max(np.ptp(points[:, 0]), np.ptp(points[:, 1]))
    if extent < 0.08 * guide and entry.get("text") != ".":
        return None
    k = min(k, 3600.0 / (extent + guide))
    if guide * k < 6.0:
        return None  # a stroke flew so far off that the letters would be specks
    pad, fine = 8, 3
    w = int(np.ptp(points[:, 0]) * k) + 2 * pad + 1
    h = int(np.ptp(points[:, 1]) * k) + 2 * pad + 1
    im = Image.new("L", (w * fine, h * fine), 0)
    draw = ImageDraw.Draw(im)
    pen = float(np.clip(float(entry["pen"]) * k, 0.09 * _DRAW_X, 0.3 * _DRAW_X))
    for s in strokes:
        xy = (s[:, :2] - (x0, y0)) * k + pad
        path, press = _smooth(xy, s[:, 2])
        width = pen * (0.65 + 0.7 * np.clip(press, 0.0, 1.0)) * fine
        path = path * fine
        for (ax, ay), (bx, by), r in zip(path, path[1:], 0.5 * (width[:-1] + width[1:])):
            draw.line([(ax, ay), (bx, by)], fill=255, width=max(1, round(r)))
        for (px, py), r in zip(path, 0.5 * width):
            draw.ellipse([px - r, py - r, px + r, py + r], fill=255)
    ink = np.asarray(im.resize((w, h), Image.BOX), np.float32) / 255.0
    return ink, (float(entry["baseline"]) - y0) * k + pad, guide * k


def _smooth(xy: np.ndarray, press: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """Curve through a stroke's midpoints, as the canvas draws it."""
    if len(xy) < 3:
        return xy, press
    middle = 0.5 * (xy[:-1] + xy[1:])
    t = np.linspace(0, 1, 5)[:-1, None]
    out, force = [xy[:1]], [press[:1]]
    for i in range(1, len(xy) - 1):
        a, c, b = middle[i - 1], xy[i], middle[i]
        out.append((1 - t) ** 2 * a + 2 * t * (1 - t) * c + t**2 * b)
        force.append(np.full(len(t), press[i]))
    out.append(xy[-1:])
    force.append(press[-1:])
    return np.concatenate(out), np.concatenate(force)


def learn_sheet(hand: Hand, image: bytes) -> LearnReport:
    from .sheet import read_sheet

    return read_sheet(hand, image)


__all__ = ["LearnReport", "clean_text", "edit_word", "keep", "learn_photo", "learn_sheet", "learn_strokes", "plain_text"]
