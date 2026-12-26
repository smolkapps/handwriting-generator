"""Every bit of ink is filed under the letter it was written for.

A split can sit within a third of an x-height of the right place and still be on
the wrong side of a "t", so these follow each letter's own pen strokes through the
filed word and ask whose letter they ended up in.
"""

from __future__ import annotations

import numpy as np
import pytest

from handwriting_generator import learn_strokes
from handwriting_generator.hand import HandStore
from handwriting_generator.learn import edit_word
from handwriting_generator.split import NOBODY, drop_crumbs, owners

from . import pens

ALL = " ".join(pens.PANGRAMS)
TALL_NEIGHBOURS = "little battle that thick skill hello filled bottle kettle which three birth youth filth shift".split()


@pytest.fixture
def hand(tmp_path):
    return HandStore(tmp_path).create("Test hand")


def kept(hand, word, entry, style):
    """For each letter, the share of its pen strokes that was filed under it."""
    ink = hand.ink(word) / 255.0
    owner = owners(ink, word.text, word.cuts, word.baseline, word.x_height, word.slant)
    path = [np.array(s)[:, :2] for s in entry["strokes"]]
    points = np.concatenate(path)
    rows, cols = np.nonzero(ink.max(1) > 0.5)[0], np.nonzero(ink.max(0) > 0.5)[0]
    pen = 0.5 * word.pen * word.x_height
    low = np.array([cols[0] + pen, rows[0] + pen])
    high = np.array([cols[-1] + 1 - pen, rows[-1] + 1 - pen])
    scale = (high - low) / np.ptp(points, 0)
    shares, k = [], 0
    for i, ch in enumerate(word.text):
        count = len(pens._glyphs(style)[ch][1])
        at = (np.concatenate(path[k: k + count]) - points.min(0)) * scale + low
        k += count
        whose = owner[np.clip(at[:, 1].astype(int), 0, len(owner) - 1), np.clip(at[:, 0].astype(int), 0, owner.shape[1] - 1)]
        whose = whose[whose != NOBODY]
        shares.append(float((whose == i).mean()) if len(whose) else 0.0)
    return shares


@pytest.mark.parametrize("lean", [0.0, 0.25])
@pytest.mark.parametrize("style", ["cursive", "print"])
def test_no_letter_is_filed_under_its_neighbour(hand, style, lean):
    """The "h" of "three" once went to the "t", so "the" came out as "tre"."""
    lost = []
    for text in ALL.split() + TALL_NEIGHBOURS:
        entry = pens.entry(text, style, lean=lean, seed=5)
        word, = learn_strokes(hand, [entry]).added
        lost += [f"{text}[{i}] kept {share:.2f}" for i, share in enumerate(kept(hand, word, entry, style)) if share < 0.5]
    assert not lost


@pytest.mark.parametrize("text", ["on", "one", "in"])
def test_a_scrap_of_ruling_is_not_part_of_the_letter_it_touches(hand, text):
    """An "o" with a rule running off to its left drew that rule in every new word."""
    entry = pens.entry(text, left=500.0)
    crossed_out = pens.write("mum", left=0.0)  # something the text doesn't mention
    y = entry["baseline"] + 14.0
    rule = [[330.0, y, 0, 0.1], [560.0, y, 9, 0.1]]
    word, = learn_strokes(hand, [{**entry, "strokes": [*crossed_out, rule, *entry["strokes"]]}]).added
    assert word.text == text and word.status == "ok"
    assert word.cuts[0] < 0.8 * word.x_height, "the word starts with bare rule"


def test_a_letter_is_not_a_mark_somewhere_else_on_the_line():
    """The "C" of "Choose" hadn't come out, and a scrap 14 letters away was filed as it."""
    owner = np.full((60, 400), NOBODY, np.uint8)
    owner[20:24, 300:340] = 0  # the scrap, the only ink the "C" was given
    owner[20:40, 21:39] = 1
    drop_crumbs(owner, "Ch", [0.0, 20.0, 40.0], 40.0, 20.0, 0.0, 3.0)
    assert not (owner == 0).any() and (owner == 1).sum() == 20 * 18


def test_a_correction_that_cannot_be_matched_waits_for_its_splits(hand):
    """Its splits are only evenly spaced, so the letters aren't fit to write with yet."""
    word, = learn_strokes(hand, [pens.entry("brown")]).added
    assert edit_word(hand, word.id, text="brawn").status == "ok"
    guessed = edit_word(hand, word.id, text="illicitly")
    assert (guessed.status, len(guessed.cuts)) == ("review", 10) and guessed.reason
    assert edit_word(hand, word.id, cuts=guessed.cuts).status == "ok"
