"""Whatever a phone or scanner produces must arrive upright, and bombs must not."""

from __future__ import annotations

import io

import numpy as np
import pytest
from PIL import Image

from handwriting_generator import photo
from handwriting_generator.errors import HandwritingError, UnreadableImage
from handwriting_generator.photo import open_photo, preview, read_text

from . import pens


def _page():
    """Portrait page with a black bar along the top edge only."""
    arr = np.full((600, 400), 255, np.uint8)
    arr[20:60, 20:380] = 0
    return Image.fromarray(arr)


def _save(im, fmt, **kw):
    buf = io.BytesIO()
    im.save(buf, format=fmt, **kw)
    return buf.getvalue()


def _bar_is_on_top(im):
    a = np.asarray(im)
    return im.height > im.width and a[: im.height // 5].mean() < 200 and a[im.height // 2:].mean() > 240


@pytest.mark.parametrize("orientation,stored_turn", [(1, 0), (6, 90), (3, 180), (8, 270)])
def test_sideways_phone_photos_come_out_upright(orientation, stored_turn):
    """iPhones store portrait shots sideways plus a flag. 0.3 ignored the flag."""
    exif = Image.Exif()
    exif[0x0112] = orientation
    stored = _page().rotate(stored_turn, expand=True)
    assert _bar_is_on_top(open_photo(_save(stored, "JPEG", exif=exif)))


def test_heic_png_and_pdf_all_open():
    assert _bar_is_on_top(open_photo(_save(_page(), "PNG")))
    assert _bar_is_on_top(open_photo(_save(_page(), "HEIF")))
    assert _bar_is_on_top(open_photo(_save(_page(), "PDF")))


def test_transparent_ink_lands_on_white_paper():
    ink = Image.new("RGBA", (200, 200), (0, 0, 0, 0))
    ink.paste((10, 10, 80, 255), (50, 50, 80, 80))
    a = np.asarray(open_photo(_save(ink, "PNG")))
    assert a[0, 0] == 255 and a[60, 60] < 60


def test_turn_and_crop_follow_the_screen():
    turned = open_photo(_save(_page().rotate(90, expand=True), "PNG"), turn=90)
    assert _bar_is_on_top(turned)
    assert np.asarray(open_photo(_save(_page(), "PNG"), crop=(0, 0.5, 1, 1))).min() == 255
    with pytest.raises(HandwritingError):
        open_photo(_save(_page(), "PNG"), crop=(0.5, 0.5, 0.5, 0.5))


def test_huge_and_broken_files_are_refused():
    bomb = _save(Image.new("1", (12000, 12000)), "PNG")
    assert len(bomb) < 200_000
    for bad in (bomb, b"", b"nope", b"%PDF-1.4 broken", _save(_page(), "JPEG")[:300]):
        with pytest.raises(UnreadableImage):
            open_photo(bad)


def test_preview_is_small_and_upright():
    data, w, h = preview(_save(_page().resize((3000, 4500)), "JPEG"), max_side=800)
    assert (w, h) == (533, 800) and len(data) < 200_000


def test_a_reader_that_fails_is_not_a_page_without_words(monkeypatch):
    """The system's text reader can crash. Saying "nothing here" would blame the photo."""
    page, said = pens.photo(["hello brown fox"], "print"), [(0.5, 0.1, 0.1, "hello brown fox")]
    monkeypatch.setattr(photo, "can_read_text", lambda: True)
    answers = [None, said, said]
    monkeypatch.setattr(photo, "_ask_vision", lambda _: answers.pop(0))
    assert read_text(page) == "hello brown fox", "it tries once more"
    monkeypatch.setattr(photo, "_ask_vision", lambda _: [])
    assert read_text(page) == ""
    monkeypatch.setattr(photo, "_ask_vision", lambda _: None)
    with pytest.raises(HandwritingError, match="isn't answering"):
        read_text(page)
