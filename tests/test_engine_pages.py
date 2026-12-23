"""Words are found wherever they are on the page, whatever else is on it."""

from __future__ import annotations

import numpy as np
import pytest

from handwriting_generator import learn_photo
from handwriting_generator.hand import HandStore
from handwriting_generator.ink import _assign_ink, _track_lines
from handwriting_generator.learn import _draw_strokes

from . import pens

LETTER = [
    "thank you for the kind letter", "it came on a cold morning", "we have been working hard", "and the garden is full",
    "my brother sends his love", "his boat needs new paint", "do you still play chess", "nobody here knows how",
    "the lake froze last week", "so we walked across it", "come and visit us soon", "bring some warm gloves",
]


@pytest.fixture
def hand(tmp_path):
    return HandStore(tmp_path).create("Test hand")


@pytest.mark.parametrize("first,last", [(0, 3), (4, 7), (9, 12)])
def test_the_text_may_cover_only_part_of_the_page(hand, first, last):
    """Typing out just one paragraph used to scatter its words over the whole page."""
    text = " ".join(LETTER[first:last])
    report = learn_photo(hand, pens.photo(LETTER, x_height=24), text)
    assert [w.text for w in report.added] == text.split()
    assert {w.line for w in report.added} == set(range(first, last))


@pytest.mark.parametrize("first,last", [(0, 5), (7, 12)])
def test_the_text_may_run_on_past_the_page(hand, first, last):
    """A photo of one page of a letter, with the words of the whole letter."""
    report = learn_photo(hand, pens.photo(LETTER[first:last], x_height=24), "\n".join(LETTER))
    assert [w.text for w in report.added] == " ".join(LETTER[first:last]).split()


def test_a_tail_that_touches_the_next_line_goes_back_to_its_own():
    """Close lines tangle. The end of a "y" was cut off and filed with the "t" it touched."""
    x_height, pitch = 30.0, 100.0
    layers = []
    for k, text in enumerate(("my shy pony may enjoy grey clay", "the tall black bottle held it all", "why any guy gladly plays rugby")):
        strokes = pens.write(text, x_height=x_height, baseline=pitch * (k + 1), left=40.0, seed=k)
        layers.append(strokes)
    corners = [[[0.0, 0.0, 0, 0.5]], [[2000.0, 420.0, 0, 0.5]]]  # so every layer lands on the same canvas
    ink = np.stack([_draw_strokes({"strokes": s + corners, "x_height": x_height, "baseline": 0.0, "pen": 3.0})[0] for s in layers])
    page, scale = ink.max(0), 48.0 / x_height
    owner = _assign_ink(page, _track_lines(page, pitch * scale), pitch * scale)
    clear = (page > 0.5) & (np.sort(ink, 0)[-2] < 0.1)
    wrong = clear & (owner != ink.argmax(0) + 1)
    assert owner.max() == 3
    assert wrong.sum() < 0.01 * clear.sum()  # loops really knotted together can't be told apart
