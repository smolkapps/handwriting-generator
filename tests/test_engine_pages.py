"""Words are found wherever they are on the page, whatever else is on it."""

from __future__ import annotations

import pytest

from handwriting_generator import learn_photo
from handwriting_generator.hand import HandStore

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
