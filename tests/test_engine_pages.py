"""Words are found wherever they are on the page, whatever else is on it."""

from __future__ import annotations

import io

import numpy as np
import pytest
from PIL import Image, ImageDraw

from handwriting_generator import RenderOptions, export_file, learn_photo
from handwriting_generator.errors import HandwritingError
from handwriting_generator.hand import HandStore
from handwriting_generator.ink import _assign_ink, _track_lines
from handwriting_generator.learn import _draw_strokes
from handwriting_generator.sheet import _square_up, sheet_pdf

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


@pytest.mark.parametrize("style", ["cursive", "print"])
@pytest.mark.parametrize("turn", [90, 180, 270])
def test_a_page_photographed_the_wrong_way_up_is_turned(hand, turn, style):
    """A phone held over a table guesses which way is up. Upside-down pages were learned as scraps."""
    photo = pens.saved(pens.page(LETTER, style, x_height=24).rotate(turn, expand=True))
    report = learn_photo(hand, photo, " ".join(LETTER))
    assert sum(w.status == "ok" for w in report.added) >= 0.9 * len(" ".join(LETTER).split())
    assert abs(float(np.median([w.slant for w in report.added]))) < 0.7


@pytest.mark.parametrize("turn", [0, 90, 180, 270])
def test_a_list_of_figures_is_read_from_any_side(hand, turn):
    """Upside down, figures look as much like letters as they do upright, so a page of phone numbers
    that was the right way up got turned over, and nothing on it could be found."""
    numbers = "555-0137\n555-0199\n555-8068"
    page = Image.open(io.BytesIO(export_file(None, numbers, RenderOptions(page="auto", seed=3), "png"))).convert("L")
    report = learn_photo(hand, pens.saved(page.rotate(turn, expand=True)), numbers)
    assert [w.text for w in report.added] == numbers.split()


@pytest.mark.parametrize("turn", [90, 180, 270])
@pytest.mark.parametrize("note", ["Thank you, Sam!", "back at 5"])
def test_a_short_note_is_read_from_any_side(hand, turn, note):
    """Notes under fifteen letters used to be left as they were."""
    report = learn_photo(hand, pens.saved(pens.page([note], "print").rotate(turn, expand=True)), note)
    assert [(w.text, w.status) for w in report.added] == [(w, "ok") for w in note.split()]


@pytest.mark.parametrize("style", ["cursive", "print"])
def test_every_line_of_a_ragged_list_is_found(hand, style):
    """Most lines of a list are short. Going by the long ones, every two or three lines were read
    as one, and a third of the words were lost."""
    items = ["milk", "two dozen eggs from the market", "tea", "bread", "a birthday card for my brother", "soap",
             "oranges", "stamps for the letters to france"]
    report = learn_photo(hand, pens.photo(items, style), "\n".join(items))
    assert [w.text for w in report.added] == " ".join(items).split()
    assert len({w.line for w in report.added}) == len(items)


@pytest.mark.parametrize("note", ["back soon", "HELLO", "in"])
def test_a_note_of_a_word_or_two_is_one_line(hand, note):
    """The tops of its letters were taken for one line of writing and their feet for another."""
    report = learn_photo(hand, pens.photo([note], "print"), note)
    assert [w.text for w in report.added] == note.split()


def test_a_few_lines_of_an_upside_down_page_are_enough_to_turn_it(hand):
    text = " ".join(LETTER[4:6])
    report = learn_photo(hand, pens.saved(pens.page(LETTER, x_height=24).rotate(180)), text)
    assert [w.text for w in report.added] == text.split()


def test_dots_that_are_not_writing_are_refused_politely(hand):
    """Turned over, a scatter of dots had no lines at all, and that wasn't expected."""
    page = Image.new("L", (600, 400), 250)
    for x, y in ((362, 63), (170, 69), (267, 95), (135, 101), (433, 148), (405, 172), (450, 192), (259, 253),
                 (90, 258), (43, 272), (83, 280), (392, 330)):
        ImageDraw.Draw(page).ellipse([x - 3, y - 3, x + 4, y + 4], fill=20)
    with pytest.raises(HandwritingError):
        learn_photo(hand, pens.saved(page), " ".join(LETTER))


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


def test_a_dark_corner_of_the_table_is_not_a_printed_mark():
    """It is further out than any mark, so the page was squared up to it instead."""
    page = pytest.importorskip("pypdfium2").PdfDocument(sheet_pdf())[0].render(scale=200 / 72).to_pil().convert("L")
    photo = np.full((2360, 1860), 235, np.uint8)
    photo[80:2280, 80:1780] = np.asarray(page)[:2200, :1700]
    photo[-70:, -70:] = 40
    flat = _square_up(photo)
    assert flat is not None
    assert np.abs(flat.astype(int) - np.asarray(page)[:2200, :1700]).mean() < 4
