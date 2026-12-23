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
