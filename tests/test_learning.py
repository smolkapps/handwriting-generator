"""Learning puts the right ink under the right letter, joined or not.

Version 0.3 counted how many letters it had stored, and passed while filing them
under the wrong names. So these compare every split with where the letter really
was when it was written.
"""

from __future__ import annotations

import io

import numpy as np
import pytest
from PIL import Image

from handwriting_generator import learn_photo, learn_sheet, learn_strokes
from handwriting_generator.errors import HandwritingError, UnreadableImage
from handwriting_generator.hand import LOWER, HandStore, NewWord
from handwriting_generator.learn import clean_text, edit_word, keep
from handwriting_generator.sheet import _CORNERS, LINES, _perspective, sheet_pdf
from handwriting_generator.style import traits

from . import pens

ALL = " ".join(pens.PANGRAMS)


@pytest.fixture
def hand(tmp_path):
    return HandStore(tmp_path).create("Test hand")


def misplaced(words, style):
    """Splits between letters that are over a third of an x-height from the truth."""
    wrong = []
    for w in words:
        if len(w.text) < 2:
            continue
        truth = pens.splits(w.text, style, w.slant)
        found = np.array(w.cuts) / w.x_height
        # Line the two up; how big the letters are is judged elsewhere.
        scale, shift = np.polyfit(truth, found, 1) if len(w.text) > 2 else (1.0, float((found - truth).mean()))
        assert 0.75 < scale < 1.3, f"{w.text} came out {scale:.2f} times its real size"
        off = np.abs(found - scale * truth - shift)[1:-1]
        wrong += [f"{w.text}|{i + 1}" for i in np.nonzero(off > 0.34)[0]]
    return wrong


@pytest.mark.parametrize("style", ["cursive", "print"])
def test_a_page_is_split_where_its_letters_really_are(hand, style):
    report = learn_photo(hand, pens.photo(pens.PANGRAMS, style), ALL)
    assert [w.text for w in report.added] == ALL.split()
    assert not report.skipped
    letters = sum(len(w.text) for w in report.added)
    assert len(misplaced(report.added, style)) <= 0.03 * letters
    assert all(hand.coverage()[c] for c in LOWER)
    assert traits(hand)["looks"] == style


@pytest.mark.parametrize("style", ["cursive", "print"])
def test_words_written_on_screen(hand, style):
    words = ALL.split()
    for text in words:
        report = learn_strokes(hand, [pens.entry(text, style)])
        assert [w.text for w in report.added] == [text], report.skipped
    assert len(misplaced(hand.words, style)) <= 0.04 * sum(map(len, words))
    assert traits(hand)["looks"] == style


def test_a_word_far_off_the_guide_lines_still_works(hand):
    """People ignore guide lines: half as big again, and drifting well above them."""
    entry = pens.entry("quickly", x_height=96, baseline=150)
    entry.update(x_height=64, baseline=210)
    assert [w.text for w in learn_strokes(hand, [entry]).added] == ["quickly"]
    word = hand.words[0]
    assert not misplaced([word], "cursive")


@pytest.mark.parametrize("line", ["the quick brown fox jumps over", "hello", "quick brown"])
@pytest.mark.parametrize("style", ["cursive", "print"])
def test_a_photo_of_a_single_line(hand, line, style):
    """In a short, wide photo, tall stems were once mistaken for ruled lines and erased."""
    report = learn_photo(hand, pens.photo([line], style), line)
    assert [(w.text, w.status) for w in report.added] == [(t, "ok") for t in line.split()]
    assert len(misplaced(report.added, style)) <= 1


def test_line_breaks_in_the_text_do_not_matter(hand):
    """Someone copying a passage starts new lines wherever their paper runs out."""
    words = ALL.split()
    lines = [" ".join(words[i: i + 4]) for i in range(0, len(words), 4)]
    report = learn_photo(hand, pens.photo(lines), "\n".join(pens.PANGRAMS))
    assert [w.text for w in report.added] == words


def test_words_above_the_end_of_a_short_line_keep_their_feet(hand):
    """Past the end of a short last line, its track climbed into the line above and took the
    bottom of whatever was written there."""
    from handwriting_generator.prompts import PASSAGES

    lines = [*PASSAGES[2][:-1], "Bye, Nan"]
    for w in learn_photo(hand, pens.photo(lines), " ".join(lines)).added:
        # A whole letter may stand a tenth above its line. Those had lost a quarter of their height.
        assert w.h - w.baseline > -0.15 * w.x_height, f"{w.text} lost its feet"


def test_words_that_are_not_on_the_page_are_reported_not_invented(hand):
    text = ALL.replace("lazy dogs", "lazy PURPLE HIPPOPOTAMUS dogs")
    report = learn_photo(hand, pens.photo(pens.PANGRAMS), text)
    assert {s["text"] for s in report.skipped} >= {"PURPLE", "HIPPOPOTAMUS"}
    assert [w.text for w in report.added if w.status == "ok"] == ALL.split()


def test_a_dim_tilted_photo_of_ruled_paper(hand):
    page = np.asarray(pens.page(pens.PANGRAMS), np.float32).copy()
    pitch = int(3.6 * 34)
    for y in range(80 + pitch, page.shape[0], pitch):  # letters sit right on the rules
        page[y: y + 3] = np.minimum(page[y: y + 3], 185.0)
    page *= np.linspace(1.0, 0.55, page.shape[1])[None]
    page += np.random.default_rng(1).normal(0, 3, page.shape)
    photo = Image.fromarray(np.clip(page, 0, 255).astype(np.uint8)).rotate(3, expand=True, fillcolor=70)
    buf = io.BytesIO()
    photo.save(buf, format="JPEG", quality=80)
    report = learn_photo(hand, buf.getvalue(), ALL)
    learned = [w for w in report.added if w.status == "ok"]
    assert len(learned) >= 19  # of 21
    assert len(misplaced(learned, "cursive")) <= 0.06 * sum(len(w.text) for w in learned)
    # The rules are gone from the ink: no letter kept a long flat line.
    assert max(w.ink_width for w in map(_measured, [(hand, w) for w in learned])) < 1.25


class _measured:
    def __init__(self, pair):
        hand, word = pair
        self.ink_width = hand.ink(word).shape[1] / word.x_height / (np.ptp(pens.splits(word.text, "cursive", word.slant)) + 0.8)


def test_tails_and_dots_go_with_their_own_letter(hand):
    """A straight cut would leave the sweep of a "y" under the letter before it."""
    from handwriting_generator.split import owners

    learn_photo(hand, pens.photo(pens.PANGRAMS), ALL)
    for text, index in (("lazy", 3), ("lazy", 2), ("quick", 0), ("jumps", 0), ("dogs", 2)):
        w = next(w for w in hand.words if w.text == text)
        owner = owners(hand.ink(w) / 255.0, w.text, w.cuts, w.baseline, w.x_height, w.slant)
        below = owner[int(w.baseline + 0.5 * w.x_height):]
        under = below[(below != 255) & (np.isin(below, [i for i, c in enumerate(text) if c in "gjpqyz"]))]
        assert (under == index).sum() > 20, f"{text[index]} in {text} lost its tail"
        strangers = below[(below != 255) & ~np.isin(below, [i for i, c in enumerate(text) if c in "gjpqyzf"])]
        assert len(strangers) < 0.05 * max(1, len(under))
    w = next(w for w in hand.words if w.text == "quick")
    owner = owners(hand.ink(w) / 255.0, w.text, w.cuts, w.baseline, w.x_height, w.slant)
    dot = owner[: int(w.baseline - 1.4 * w.x_height)]
    assert (dot == 2).any(), "the dot belongs to the i"


def _with_commas(words, gap, drop, x_height=34.0):
    """Joined words, each with its comma ``gap`` x-heights after its last stroke ends,
    and ``drop`` lower than usual."""
    strokes, left, base = [], 2 * x_height, 3.6 * x_height
    for i, word in enumerate(words):
        if i % 4 == 0:
            left, base = 2 * x_height, base + (3.6 * x_height if i else 0)
        letters = pens.write(word, x_height=x_height, baseline=base, left=left, seed=i)
        end = max(x for s in letters for x, *_ in s) + gap * x_height
        comma = pens.write(",", x_height=x_height, baseline=base + drop * x_height, left=0, seed=i)
        shift = end - min(x for s in comma for x, *_ in s)
        strokes += letters + [[[x + shift, *rest] for x, *rest in s] for s in comma]
        left = max(end + 0.2 * x_height, end - gap * x_height) + 1.6 * x_height
    return pens.saved(pens.scan(strokes, x_height))


@pytest.mark.parametrize("gap,drop", [(-0.45, 0.3), (0.1, 0.0), (1.0, 0.0)])
def test_a_comma_is_a_comma_and_not_the_end_of_the_letter_before(hand, gap, drop):
    """Tucked under the last stroke, or standing well clear of it, commas were filed
    as the tail of the word's last letter and came out invisible in new text."""
    from handwriting_generator.split import owners

    words = "there gone while lazy home made time quite".split()
    report = learn_photo(hand, _with_commas(words, gap, drop), " ".join(w + "," for w in words))
    assert [w.text for w in report.added] == [w + "," for w in words]
    for w in report.added:
        owner = owners(hand.ink(w) / 255.0, w.text, w.cuts, w.baseline, w.x_height, w.slant)
        rows = np.nonzero((owner == len(w.text) - 1).any(1))[0]
        assert w.baseline - rows[0] < 0.4 * w.x_height, f"the comma in {w.text} reaches up into the word"
        assert rows[-1] - w.baseline > 0.05 * w.x_height, f"the comma in {w.text} hangs in the air"
        assert len(w.joins[-1]) == 1, "nobody joins a comma"


def test_a_comma_nobody_wrote_is_not_learned(hand):
    text = ALL.replace("fox", "fox,").replace("queen", "queen,")
    report = learn_photo(hand, pens.photo(pens.PANGRAMS), text)
    assert {"fox", "queen"} <= {w.text for w in report.added}
    assert hand.coverage()[","] == 0


def test_a_tall_pointed_j_keeps_its_stem_and_its_dot():
    """One that rose to two x-heights was cut where the next line's ink might have started.
    That split it in half, and only its first stroke was learned: "joining" became "oining"."""
    from handwriting_generator.learn import _draw_strokes
    from handwriting_generator.split import NOBODY, drop_crumbs, owners

    def line(*points):
        at = np.linspace(0, len(points) - 1, 24)
        return [[float(np.interp(at_, range(len(points)), [p[k] for p in points])) for k in (0, 1)] + [0, 0.5] for at_ in at]

    x, base = 40.0, 200.0
    lead_in, stem = line((40, base), (90, base - 1.9 * x)), line((90, base - 1.9 * x), (62, base), (30, base + 2.2 * x))
    out = line((30, base + 2.2 * x), (62, base + 4), (100, base - 0.5 * x))
    dot = line((104, base - 2.9 * x), (108, base - 3.0 * x))
    ink, line_at, size = _draw_strokes({"strokes": [lead_in, stem, out, dot], "x_height": x, "baseline": base, "pen": 5})
    owner = owners(ink, "jo", [0.0, ink.shape[1] - 6.0, ink.shape[1] + 40.0], line_at, size, 0.3)
    drop_crumbs(owner, "jo", [0.0, ink.shape[1] - 6.0, ink.shape[1] + 40.0], line_at, size, 0.3, 0.12 * size)
    assert float(ink[owner == 0].sum()) > 0.97 * float(ink.sum())
    assert (owner != NOBODY)[: int(line_at - 2.6 * size)].any(), "its dot"


def test_a_high_dot_belongs_to_the_line_below_it(hand):
    """Dots made in a hurry fly high, nearer the line above, which used to get them."""
    from handwriting_generator.split import owners

    lines, x, strokes = ["minus in winter", "rain is a cousin", "I win nine mice"], 34.0, []
    for i, line in enumerate(lines):
        base = 3.6 * x * (i + 1)
        for stroke in pens.write(line, x_height=x, baseline=base, left=2 * x, seed=i):
            xs, ys = [p[0] for p in stroke], [p[1] for p in stroke]
            is_dot = max(np.ptp(xs), np.ptp(ys)) < 0.3 * x and max(ys) < base - 1.2 * x
            strokes.append([[px, y - (1.1 * x if is_dot else 0), *rest] for px, y, *rest in stroke])
    report = learn_photo(hand, pens.saved(pens.scan(strokes, x)), " ".join(lines))
    dots = [(w, i) for w in report.added for i, ch in enumerate(w.text) if ch == "i"]
    assert len(dots) == 9
    for w, i in dots:
        owner = owners(hand.ink(w) / 255.0, w.text, w.cuts, w.baseline, w.x_height, w.slant)
        above = owner[: max(0, int(w.baseline - 1.35 * w.x_height))]
        assert (above == i).any(), f"letter {i + 1} of {w.text} lost its dot"


def test_writing_from_the_next_line_is_not_part_of_a_letter():
    """On a page with tall loops and close lines, an "on" from the line below was
    kept as the "u" of "surprised" because it was bigger, and the real "u" thrown away."""
    from handwriting_generator.learn import _draw_strokes
    from handwriting_generator.split import NOBODY, drop_crumbs, owners

    x, base = 40.0, 200.0
    word = pens.write("sun", x_height=x, baseline=base, left=60)
    middle = 60 + x * np.mean(pens.splits("sun")[1:3])
    below = pens.write("on", x_height=1.3 * x, baseline=base + 1.75 * x, left=middle - x)
    loop = [[[middle + 1.6 * x + 6 * np.cos(a), base + 0.5 * x + 0.5 * x * np.sin(a), 0, 0.5]
             for a in np.linspace(0, 6.3, 30)]]  # the top of an "l", touching the "n"
    ink, line, size = _draw_strokes({"strokes": word + below + loop, "x_height": x, "baseline": base, "pen": 5})
    alone, line2, _ = _draw_strokes({"strokes": word, "x_height": x, "baseline": base, "pen": 5})
    shift = size / x * (60 - min(p[0] for s in word + below + loop for p in s)) + 8
    cuts = (pens.splits("sun") * size + shift).tolist()
    owner = owners(ink, "sun", cuts, line, size, 0.0)
    drop_crumbs(owner, "sun", cuts, line, size, 0.0, 0.12 * size)
    for i, ch in enumerate("sun"):
        rows = np.nonzero((owner == i).any(1))[0]
        assert rows[0] < line - 0.7 * size, f"the {ch} itself is kept"
        assert rows[-1] < line + 0.6 * size, f"and nothing hangs from the {ch}"
    kept = float(ink[owner != NOBODY].sum())
    assert 0.9 < kept / float(alone.sum()) < 1.12


@pytest.mark.parametrize("bad,problem", [
    (np.full((400, 600), 250, np.uint8), "No writing"),
    (np.full((400, 600), 3, np.uint8), "No writing"),
    (np.random.default_rng(0).integers(200, 255, (400, 600), np.uint8), None),
])
def test_photos_without_writing_say_so(hand, bad, problem):
    buf = io.BytesIO()
    Image.fromarray(bad).save(buf, format="PNG")
    with pytest.raises(HandwritingError, match=problem):
        learn_photo(hand, buf.getvalue(), "hello there")
    assert hand.words == []


def test_scribbles_are_not_learned_as_words(hand):
    rng = np.random.default_rng(3)
    walk = np.cumsum(rng.normal(0, 14, (160, 2)), 0) + [300, 200]
    scribble = [[float(x), float(y), i * 8, 0.5] for i, (x, y) in enumerate(walk)]
    report = learn_strokes(hand, [{"text": "beautiful", "baseline": 210, "x_height": 64, "pen": 6, "strokes": [scribble]}])
    assert not [w for w in report.added if w.status == "ok"]
    dot = {"text": "i", "baseline": 210, "x_height": 64, "pen": 6, "strokes": [[[5.0, 5.0, 0, 0.5]]]}
    assert learn_strokes(hand, [dot]).skipped == [{"text": "i", "reason": "Nothing was written."}]


def test_a_single_tap_dots_an_i(hand):
    entry = pens.entry("dig", "print")
    entry["strokes"] = [s if len(s) > 14 else [s[len(s) // 2]] for s in entry["strokes"]]
    assert [w.text for w in learn_strokes(hand, [entry]).added] == ["dig"]


def test_corrections_are_trusted_and_saved(hand):
    learn_strokes(hand, [pens.entry("brown")])
    word = hand.words[0]
    moved = [c + (3.0 if 0 < i < 5 else 0.0) for i, c in enumerate(word.cuts)]
    fixed = edit_word(hand, word.id, cuts=moved)
    assert fixed.status == "ok" and fixed.cuts == pytest.approx(moved, abs=0.01)
    renamed = edit_word(hand, word.id, text="broom")
    assert renamed.text == "broom" and len(renamed.cuts) == 6
    for nonsense in ([0, 1], [5, 4, 3, 2, 1, 0], [0, 1, 2, 3, 4, 1e9]):
        with pytest.raises(HandwritingError):
            edit_word(hand, word.id, cuts=nonsense)
    with pytest.raises(HandwritingError):
        edit_word(hand, word.id, text="two words")


def _new(text, *scores):
    return NewWord(text=text, ink=np.full((20, 30), 200, np.uint8), baseline=15, x_height=10, slant=0, pen=0.1,
                   cuts=np.linspace(0, 30, len(text) + 1).tolist(), joins=[[0.2]] * (len(text) - 1),
                   scores=list(scores), shapes=[[1.0] * 8] * len(text), score=0.6)


def test_a_letter_like_nobody_elses_is_asked_about_once_or_twice(hand):
    """The only "j" on a page was half a stroke, and every new "j" was made from it. Leaving out
    such letters without a word cost far more good ones, mostly capitals."""
    first, second = keep(hand, "photo", [_new("jab", 0.009, 0.8, 0.8), _new("cab", 0.7, 0.8, 0.8)])
    assert (first.status, second.status) == ("review", "ok")
    assert first.reason == "Check the \u201cj\u201d most of all."
    assert (hand.coverage()["j"], hand.coverage()["c"]) == (0, 1), "nothing is made from it until then"
    edit_word(hand, first.id)
    assert hand.coverage()["j"] == 1
    assert [w.status for w in keep(hand, "photo", [_new("jib", 0.01, 0.8, 0.8)])] == ["review"]
    three = keep(hand, "photo", [_new("jig", 0.01, 0.8, 0.8), _new("jug", 0.012, 0.8, 0.8)])
    assert [w.status for w in three] == ["ok", "ok"], "that's just how they write it"


def test_typed_text_is_matched_to_what_a_pen_writes():
    assert clean_text("\u201cIt\u2019s\u201d \u2014 done\u2026") == '"It\'s" - done...'
    assert clean_text("a\u00a0b\r\nc\x00") == "a b\nc"


# -- the printed sheet --------------------------------------------------------------------


def _filled_sheet():
    pdfium = pytest.importorskip("pypdfium2")
    from handwriting_generator.learn import _draw_strokes

    page = pdfium.PdfDocument(sheet_pdf("cursive"))[0].render(scale=200 / 72).to_pil().convert("L")
    page = np.asarray(page, np.float32).copy()
    for i, line in enumerate(LINES):
        strokes = pens.write(line, "print", x_height=24, baseline=0, left=0, seed=i)
        ink, base, _ = _draw_strokes({"strokes": strokes, "x_height": 24, "baseline": 0, "pen": 3.2})
        small = Image.fromarray(ink).resize((ink.shape[1] // 2, ink.shape[0] // 2), Image.BOX)
        ink, y = np.asarray(small), int(215 + 232 * i + 158 - base / 2)
        page[y: y + ink.shape[0], 120: 120 + ink.shape[1]] *= 1 - 0.85 * ink[:, : page.shape[1] - 120]
    return Image.fromarray(page.astype(np.uint8))


@pytest.mark.parametrize("style", ["print", "cursive"])
def test_the_sheet_fits_on_the_paper(style):
    """Its instructions ran off the right edge."""
    pdfium = pytest.importorskip("pypdfium2")
    page = np.asarray(pdfium.PdfDocument(sheet_pdf(style))[0].render(scale=200 / 72).to_pil().convert("L"))
    between_marks = page[100:2100]
    columns = np.nonzero((between_marks < 160).any(0))[0]
    assert 105 <= columns[0] and columns[-1] <= 1700 - 105


@pytest.mark.parametrize("turn", [0, 90, 180])
def test_a_filled_sheet_reads_back_from_any_side(hand, turn):
    sheet = _filled_sheet()
    seen_at = [(190, 160), (1790, 240), (1870, 2440), (120, 2370)]
    corners = np.array([(0, 0), (1700, 0), (1700, 2200), (0, 2200)], float)
    photo = sheet.transform((2000, 2600), Image.PERSPECTIVE, _perspective(seen_at, corners), Image.BICUBIC, fillcolor=60)
    buf = io.BytesIO()
    photo.rotate(turn, expand=True).save(buf, format="JPEG", quality=88)
    report = learn_sheet(hand, buf.getvalue())
    assert len(report.added) >= 0.9 * len(" ".join(LINES).split())
    assert len(misplaced(report.added, "print")) <= 0.03 * sum(len(w.text) for w in report.added)
    assert next(iter(hand.sources.values()))["kind"] == "sheet"


def test_a_photo_without_the_corner_marks_is_explained(hand):
    assert len(_CORNERS) == 4
    with pytest.raises(UnreadableImage, match="corner marks"):
        learn_sheet(hand, pens.photo(pens.PANGRAMS))

