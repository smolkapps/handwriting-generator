"""The odd things keyboards, clipboards and fingers produce."""

from __future__ import annotations

import pytest

from handwriting_generator import learn_photo, learn_strokes
from handwriting_generator.compose import Scribe
from handwriting_generator.errors import HandwritingError
from handwriting_generator.hand import HandStore
from handwriting_generator.learn import _draw_strokes, clean_text, edit_word
from handwriting_generator.render import RenderOptions, _lay_out

from . import pens


@pytest.fixture
def hand(tmp_path):
    return HandStore(tmp_path).create("Test hand")


def written(hand, text):
    """Each laid-out line as ``(words as typed, characters that weren't in the hand)``."""
    sheet, = _lay_out(Scribe(hand), text, RenderOptions(seed=1))
    return [("".join(p.word.text[p.start: p.stop] for s in line for p in s.word.pieces), len(line),
             [c for s in line for c in s.word.missing]) for line in sheet.lines]


def test_phone_punctuation_is_written_in_their_own_hand(hand):
    """Phones type a curly apostrophe; it used to come out in the built-in font."""
    line = "it's (a) \"test\" - yes."
    learn_photo(hand, pens.photo([line], "print"), line)
    assert written(hand, "it\u2019s \u201ctest\u201d \u2014 yes\u2026") == [("it's\"test\"-yes...", 4, [])]


def test_invisible_characters_from_a_paste_are_ignored(hand):
    line = "a test of it"
    learn_photo(hand, pens.photo([line], "print"), "a te\u00adst of\u200b\ufeff it")
    assert [(w.text, w.status) for w in hand.words] == [(w, "ok") for w in line.split()]
    assert written(hand, "\ufeffa te\u00adst\u00a0of\u2009it") == [("atestofit", 4, [])]
    assert written(hand, "a\u2028test\x0bof\rit") == [("a", 1, []), ("test", 1, []), ("of", 1, []), ("it", 1, [])]
    assert clean_text("a\x0bb \u2028c \ufb01t") == "a\nb \nc fit"


def test_a_full_stop_can_be_written_on_its_own(hand):
    for tap in ([[80.0, 208.0, 0, 0.5]], [[80.0, 208.0, 0, 0.5], [82.0, 209.0, 9, 0.5]]):
        report = learn_strokes(hand, [{"text": ".", "baseline": 210, "x_height": 64, "pen": 6, "strokes": [tap]}])
        assert [(w.text, w.status) for w in report.added] == [(".", "ok")]


def test_a_stroke_far_off_the_canvas_is_turned_away_quickly(hand):
    """One such stroke kept a worker busy for four minutes."""
    entry = pens.entry("quick")
    entry["strokes"].append([[0.0, 0.0, 0, 0.5], [1e6, 1e6, 9, 0.5]])
    assert _draw_strokes(entry) is None
    assert learn_strokes(hand, [entry]).skipped


def test_an_endless_word_is_not_written_over_and_over(hand):
    """Every line break used to rewrite all that was left: 5,000 letters took 50 seconds."""
    learn_photo(hand, pens.photo(["a test"], "print"), "a test")
    scribe, written = Scribe(hand), []
    write = scribe.write
    scribe.write = lambda text, *how: written.append(len(text)) or write(text, *how)
    lines = [line for sheet in _lay_out(scribe, "test" * 500, RenderOptions(seed=1)) for line in sheet.lines]
    drawn = "".join(p.word.text[p.start: p.stop] for line in lines for s in line for p in s.word.pieces)
    assert drawn == "test" * 500
    assert all(len(line) == 1 for line in lines)
    assert sum(written) < 8 * len(drawn)


def test_a_hyphen_nobody_wrote_is_borrowed_and_breaks_nothing(hand):
    """Someone wrote "halfway" for "half-way" and confirmed it. Every page with a hyphen then failed."""
    from dataclasses import replace

    from handwriting_generator.studio import jobs

    learn_strokes(hand, [pens.entry(w, "print") for w in "the quick brown fox jumps over a lazy dog meet at two five".split()])
    word, = learn_strokes(hand, [{**pens.entry("halfway", "print"), "text": "half-way"}]).added
    assert word.status == "review"
    word = edit_word(hand, word.id)
    assert (word.status, hand.coverage()["-"]) == ("ok", 0)
    listed = jobs.detail(HandStore(hand.path.parent.parent), hand.id)["coverage"]
    assert next(c for c in listed if c["char"] == "-") == {"char": "-", "count": 0}
    assert written(hand, "meet at two-five") == [("meetattwo-five", 3, ["-"])]
    hand.replace_word(replace(word, shapes=[]))  # as in a handwriting saved before shapes were kept
    assert written(hand, "meet at two-five")[0][0] == "meetattwo-five"


def test_a_line_break_does_not_make_one_word_of_two(hand):
    entry = pens.entry("brown")
    assert learn_strokes(hand, [{**entry, "text": "br\nown"}]).skipped
    word, = learn_strokes(hand, [entry]).added
    with pytest.raises(HandwritingError):
        edit_word(hand, word.id, text="br\u2028own")


def test_each_page_to_copy_has_every_letter_capital_and_figure():
    """The first one left out fifteen capitals, so a finished page still couldn't write "Hi Mum"."""
    import string

    from handwriting_generator.prompts import PASSAGES

    for lines in PASSAGES:
        assert not set(string.ascii_letters + string.digits) - set("".join(lines))
        assert max(map(len, lines)) <= 58, "longer lines don't fit across a page"
    assert set(".,!?'\"-:;()&$%#@/") <= set("".join("".join(lines) for lines in PASSAGES))
