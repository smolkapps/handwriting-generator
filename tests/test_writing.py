"""New words look written by the same hand: joined where they join, never stamped."""

from __future__ import annotations

import io

import numpy as np
import pytest
from PIL import Image
from scipy import ndimage as ndi

from handwriting_generator import learn_photo
from handwriting_generator.compose import Scribe, scribe_for
from handwriting_generator.errors import HandwritingError, LimitReached
from handwriting_generator.hand import HandStore
from handwriting_generator.render import (
    EXPORT_DPI, PREVIEW_DPI, RenderOptions, _draw_word, _lay_out, _Spot, export_file, letter_png, preview_png,
    specimen_png,
)

from . import pens

ALL = " ".join(pens.PANGRAMS)
UNSEEN = ["quietly", "dreaming", "justice", "friend", "minute", "zebras", "hollow", "garden", "wander", "between"]


@pytest.fixture(scope="module")
def hands(tmp_path_factory):
    store = HandStore(tmp_path_factory.mktemp("hands"))
    made = {}
    for style in ("cursive", "print"):
        made[style] = store.create(style, style=style)
        learn_photo(made[style], pens.photo(pens.PANGRAMS, style), ALL)
    return made


def drawn(scribe, text, seed=1, variation=1.0, scale=40):
    """One word on its own, and what it was made from."""
    written = scribe.write(text, np.random.default_rng(seed), variation)
    page = np.zeros((int(4.6 * scale), int((written.right - written.left + 3) * scale)), np.float32)
    spot = _Spot(written, -written.left, 0.0, scribe.lean, 1.0, 1.0)
    _draw_word(page, scribe, spot, scale, 2.8 * scale, scale, variation, np.random.default_rng(seed))
    return page, written


def parts(page):
    """Separate bits of ink, leaving out dots."""
    labels, count = ndi.label(page > 0.35, np.ones((3, 3)))
    return int((np.bincount(labels.ravel())[1:] > 60).sum()) if count else 0


def test_a_word_they_wrote_comes_back_as_they_wrote_it(hands):
    for style in hands:
        written = Scribe(hands[style]).write("quick", np.random.default_rng(1), variation=0)
        assert [(p.word.text, p.start, p.stop) for p in written.pieces] == [("quick", 0, 5)]


def test_long_runs_are_reused_before_single_letters(hands):
    """"jumped" should start with the "jump" of "jumps", not four strangers."""
    for hand in hands.values():
        first = Scribe(hand).write("jumped", np.random.default_rng(1), variation=0).pieces[0]
        assert (first.word.text, first.start, first.stop) == ("jumps", 0, 4)


def test_new_joined_words_are_one_unbroken_line(hands):
    scribe = Scribe(hands["cursive"])
    broken = [(w, s) for w in UNSEEN for s in range(3) if parts(drawn(scribe, w, s)[0]) > 1 + w.count("i") + w.count("j")]
    assert len(broken) <= 3, broken  # of 30


def test_printed_letters_stay_apart(hands):
    scribe = Scribe(hands["print"])
    for w in UNSEEN:
        assert parts(drawn(scribe, w)[0]) >= 0.8 * len(w), w


def test_the_same_word_is_never_stamped_twice(hands):
    for hand in hands.values():
        scribe = Scribe(hand)
        rng = np.random.default_rng(5)
        made = [scribe.write("queen", rng) for _ in range(4)]
        recipes = {tuple((p.word.id, p.start, p.stop) for p in m.pieces) for m in made}
        assert len(recipes) >= 2, "a word just used should step aside for another way of writing it"
    a, b = (drawn(Scribe(hands["print"]), "the", seed=s)[0] for s in (1, 2))
    assert a.shape != b.shape or not np.allclose(a, b)


def test_doubled_letters_use_different_samples(hands):
    for w in ("queen", "book", "seven"):
        pieces = Scribe(hands["print"]).write(w[0] + w[1:3] * 2, np.random.default_rng(2)).pieces
        used = [(p.word.id, i) for p in pieces for i in range(p.start, p.stop)]
        assert len(set(used)) >= len(used) - 1


def test_a_seed_repeats_a_page_exactly(hands):
    text = "A letter to a friend\nabout nothing much."
    make = lambda seed: export_file(hands["cursive"], text, RenderOptions(seed=seed, page="auto"), "png")
    assert make(7) == make(7)
    assert make(7) != make(8)


def test_the_print_matches_the_preview(hands):
    """What someone approves on screen has to be what comes out of the printer."""
    text = ("Every summer the garden fills with bees. " * 9).strip()
    o = RenderOptions(seed=3, page="card-5x7")
    small, pages = preview_png(hands["cursive"], text, o)
    assert pages == len(_lay_out(scribe_for(hands["cursive"]), text, o)) == 1
    big = export_file(hands["cursive"], text, o, "png", page=0)
    a, b = (np.asarray(Image.open(io.BytesIO(d)).convert("L"), np.float32) for d in (small, big))
    b = np.asarray(Image.fromarray(b.astype(np.uint8)).resize(a.shape[::-1], Image.BOX), np.float32)
    assert b.shape == a.shape and np.abs(a - b).mean() < 4
    ink = lambda x: ndi.gaussian_filter(255 - x, 2).ravel()
    assert np.corrcoef(ink(a), ink(b))[0, 1] > 0.97


def test_pdf_pages_are_the_right_size_and_lossless(hands):
    pdfium = pytest.importorskip("pypdfium2")
    text = "\n".join(["The quick brown fox."] * 70)
    data = export_file(hands["print"], text, RenderOptions(seed=1, paper="lined", ink="#a3222a"), "pdf")
    assert b"DCTDecode" not in data, "a JPEG would leave smudges around every stroke"
    doc = pdfium.PdfDocument(data)
    assert len(doc) == 3
    assert doc[0].get_size() == pytest.approx((612, 792), abs=0.1)
    page = np.asarray(doc[0].render(scale=2).to_pil().convert("RGB"), np.int32)
    red = (page[..., 0] - page[..., 2] > 90).sum()
    blue_rule = ((page[..., 2] - page[..., 0] > 20) & (page[..., 0] > 120)).sum()
    assert red > 2000 and blue_rule > 2000


def test_transparent_ink_has_no_paper(hands):
    im = Image.open(io.BytesIO(export_file(
        hands["print"], "sign here", RenderOptions(seed=1, page="auto", transparent=True), "png")))
    alpha = np.asarray(im)[..., 3]
    assert im.mode == "RGBA" and alpha[0, 0] == 0 and alpha.max() > 200


def test_png_of_a_long_text_needs_a_page(hands):
    text = "line\n" * 80
    with pytest.raises(HandwritingError, match="3 pages"):
        export_file(hands["print"], text, RenderOptions(seed=1), "png")
    first, last = (export_file(hands["print"], text, RenderOptions(seed=1), "png", page=p) for p in (0, 2))
    assert first != last


def test_unlearned_characters_borrow_the_built_in_font(hands):
    scribe = Scribe(hands["cursive"])
    page, written = drawn(scribe, "Deer")
    assert written.missing == ["D"]
    tall = np.nonzero(page[:, : int(2.0 * 40)].max(1) > 0.4)[0]
    assert (2.8 * 40 - tall[0]) / 40 == pytest.approx(scribe.tall, abs=0.3), "as tall as their own tall letters"
    # Nothing can draw these, so they leave a gap instead of a box.
    page, written = drawn(scribe, "\U0001f600")
    assert written.missing == ["\U0001f600"] and page.max() == 0


def test_any_text_at_all_can_be_laid_out(hands):
    odd = "Ünïcödé \u200b naïve\t\ttabs   spaces\n\n\n" + "x" * 300 + "\n¿Qué? 日本 — “quotes”"
    for hand in (hands["cursive"], None):
        for page in ("auto", "card-4x6"):
            png, count = preview_png(hand, odd, RenderOptions(seed=1, page=page))
            assert png[:4] == b"\x89PNG" and count >= 1
    assert preview_png(hands["print"], "", RenderOptions())[1] == 1


def test_long_words_and_lines_stay_on_the_paper(hands):
    text = "supercalifragilisticexpialidocious" * 3 + " " + "word " * 60
    for spot_line in _lay_out(scribe_for(hands["print"]), text, RenderOptions(page="card-5x7", seed=1))[0].lines:
        assert max(s.x + s.word.right for s in spot_line) <= (127 - 2 * 14) / 2.6 + 0.01


def test_too_much_text_is_refused(hands):
    with pytest.raises(LimitReached, match="40 pages"):
        preview_png(hands["print"], "a\n" * 2000, RenderOptions(seed=1))
    with pytest.raises(LimitReached):
        preview_png(hands["print"], "a\n" * 2000, RenderOptions(seed=1, page="auto"))


@pytest.mark.parametrize("bad", [
    {"page": "poster"}, {"paper": "vellum"}, {"ink": "url(x)"}, {"size": 9}, {"variation": -1},
    {"line_spacing": float("nan")}, {"margin": "wide"},
])
def test_bad_options_are_explained(bad):
    with pytest.raises(HandwritingError):
        RenderOptions(**bad)


def test_specimens_and_single_letters(hands):
    im = Image.open(io.BytesIO(specimen_png(hands["cursive"], "hello there", 80, "#102030")))
    assert im.mode == "RGBA" and im.height == 80 and im.width > 200
    word = next(w for w in hands["cursive"].words if w.text == "lazy")
    letters = [Image.open(io.BytesIO(letter_png(hands["cursive"], word.id, i))) for i in range(4)]
    assert len({im.height for im in letters}) == 1, "a grid of letters lines up"
    with pytest.raises(HandwritingError):
        letter_png(hands["cursive"], word.id, 4)


def test_preview_and_export_resolutions():
    assert PREVIEW_DPI < EXPORT_DPI == 300


def test_a_page_long_word_is_not_written_over_and_over(monkeypatch):
    """Twenty thousand letters without a space once took minutes: every line rewrote all that were left."""
    from handwriting_generator import render
    from handwriting_generator.compose import Scribe

    letters = []
    real = Scribe.write
    monkeypatch.setattr(Scribe, "write", lambda self, text, *a: letters.append(len(text)) or real(self, text, *a))
    sheets = render._lay_out(Scribe(None), "word " + "abcdefghij" * 300, RenderOptions(seed=1))
    drawn = [sum(p.stop - p.start for p in spot.word.pieces) for sh in sheets for line in sh.lines for spot in line]
    assert sum(drawn) == 3004, "every letter is still there"
    assert drawn[0] == 4 and min(drawn[1:-1]) > 0.8 * max(drawn), "and every line is full"
    assert sum(letters) < 4 * 3004


def test_letters_that_may_be_split_wrongly_are_a_last_resort(tmp_path):
    """One bad split used to turn up in new words as often as the good ones."""
    from dataclasses import replace

    from handwriting_generator import learn_strokes

    hand = HandStore(tmp_path).create("Two of each")
    learn_strokes(hand, [pens.entry("cat"), pens.entry("cat", seed=5)])
    good, bad = hand.words
    hand.replace_word(replace(bad, scores=[0.02, 0.9, 0.9]))
    used = [p.word.id for seed in range(40)
            for p in Scribe(hand).write("cot", np.random.default_rng(seed)).pieces if p.word.text == "cat" and p.start == 0]
    assert len(used) == 40 and used.count(bad.id) <= 4
    hand.remove_word(good.id)
    assert Scribe(hand).write("cot", np.random.default_rng(1)).pieces[0].word.id == bad.id


def test_a_letter_with_a_piece_of_the_next_line_stuck_to_it_is_avoided(tmp_path):
    """An "h" with half a "y" from the line above on top of it stood out in every "which"."""
    from dataclasses import replace

    hand = HandStore(tmp_path).create("Stuck")
    learn_photo(hand, pens.photo(pens.PANGRAMS), " ".join(pens.PANGRAMS))
    for w in hand.words:
        if w.text == "the":
            wide, _, *rest = w.shapes[1]
            hand.replace_word(replace(w, shapes=[w.shapes[0], [wide, 4.0, *rest], w.shapes[2]]))
    used = [p.word.text for seed in range(20) for p in Scribe(hand).write("hat", np.random.default_rng(seed)).pieces
            if p.word.text[p.start] == "h"]
    assert used and set(used) == {"while"}, "the only other h"


def test_tall_loops_get_smaller_letters_instead_of_running_into_the_next_line(tmp_path):
    from handwriting_generator import render

    hand = HandStore(tmp_path).create("Loops")
    learn_photo(hand, pens.photo(pens.PANGRAMS), " ".join(pens.PANGRAMS))
    scribe, text = Scribe(hand), "hello lovely fly\nhello lovely fly"
    plain = render._lay_out(scribe, text, RenderOptions(seed=1))[0]
    pitch = plain.baselines[1] - plain.baselines[0]
    assert (scribe.tall + scribe.deep) * plain.x_mm < 1.1 * pitch
    scribe.tall, scribe.deep, scribe.room = 3.0, 2.1, 0.95 * 5.1
    loopy = render._lay_out(scribe, text, RenderOptions(seed=1))[0]
    assert loopy.baselines[1] - loopy.baselines[0] == pitch, "ruled paper stays as it is"
    assert (scribe.tall + scribe.deep) * loopy.x_mm < 1.1 * pitch
    assert loopy.x_mm < 0.75 * plain.x_mm


def test_capitals_and_digits_stand_apart_even_in_joined_writing(hands):
    """"HAPPY 1984" in cursive came out as one tangle, because every pair was taken to be joined."""
    scribe = Scribe(hands["cursive"])
    for text in ("HAPPY", "1984", "NASA", "(1984)"):
        pieces = scribe.write(text, np.random.default_rng(2), 0.0).pieces
        assert len(pieces) == len(text)
        for one, two in zip(pieces, pieces[1:]):
            apart = (scribe.outline(two)[0] + two.x) - (scribe.outline(one)[1] + one.x)
            assert np.nanmin(np.where(np.isfinite(apart), apart, np.nan)) > 0.05, text


def test_borrowed_letters_are_drawn_with_the_same_pen(hands):
    """Thinning the built-in font to a fine pen used to eat the thin parts of its letters."""
    from handwriting_generator.compose import _font_ink, font_letter

    for ch in "DSKZQgjq":
        whole, used = ndi.label(_font_ink(ch) > 0.5, np.ones((3, 3)))[1], []
        for pen in (0.08, 0.13, 0.25):
            word = font_letter(ch, 2.6, pen)
            ink = _font_ink(ch, round(word.pen * word.x_height, 1))
            assert ndi.label(ink > 0.5, np.ones((3, 3)))[1] == whole, f"{ch} broke up"
            used.append(ink.sum() / pen)
        assert max(used) < 1.5 * min(used), f"the {ch} isn't as thick as the pen"


def test_a_borrowed_letter_sits_beside_its_neighbours_not_on_them(tmp_path):
    """The built-in font stands in for letters not learned yet. In joined writing it was
    pushed half a letter into the next one."""
    hand = HandStore(tmp_path).create("No v yet")
    learn_photo(hand, pens.photo(["the quick brown fox jumps"]), "the quick brown fox jumps")
    scribe = Scribe(hand)
    assert not scribe.knows("v")
    for seed in range(8):
        pieces = scribe.write("over", np.random.default_rng(seed), 0.0).pieces
        for one, two in zip(pieces, pieces[1:]):
            if "font" in (one.word.source, two.word.source):
                apart = (scribe.outline(two)[0] + two.x) - (scribe.outline(one)[1] + one.x)
                assert np.nanmin(np.where(np.isfinite(apart), apart, np.nan)) > -0.08
