"""The same seed gives the same page, whatever else is going on."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest

from handwriting_generator import RenderOptions, learn_photo, preview_png
from handwriting_generator.compose import _Recent
from handwriting_generator.hand import HandStore

from . import pens

TEXT = "The evil queen makes toxic brew for the lazy wizards. " * 3


@pytest.fixture(scope="module")
def hand(tmp_path_factory):
    hand = HandStore(tmp_path_factory.mktemp("hands")).create("Test hand")
    learn_photo(hand, pens.photo(pens.PANGRAMS), " ".join(pens.PANGRAMS))
    return hand


def test_threads_drawing_at_once_do_not_change_each_other(hand):
    """They share the hand's index, and once shared which letters were just used."""
    draw = lambda seed: preview_png(hand, TEXT, RenderOptions(seed=seed, page="auto"))[0]
    alone = [draw(seed) for seed in range(4)]
    with ThreadPoolExecutor(8) as pool:
        together = list(pool.map(lambda i: draw(i % 4) == alone[i % 4], range(48)))
    assert all(together)


def test_an_older_page_does_not_change_the_next(hand):
    first = preview_png(hand, TEXT, RenderOptions(seed=1))
    preview_png(hand, "something else", RenderOptions(seed=9))
    assert preview_png(hand, TEXT, RenderOptions(seed=1)) == first


def test_recently_used_things_are_kept_and_the_rest_let_go():
    recent, made = _Recent(2), []
    for key in "abacab":
        recent.get(key, lambda: made.append(key) or key)
    assert made == ["a", "b", "c", "b"]
