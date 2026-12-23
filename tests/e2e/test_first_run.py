"""From an empty studio to a downloaded page."""

import re
from pathlib import Path

import pytest

from .conftest import expect, no_sideways_scroll


@pytest.mark.parametrize("size, pointer", [("tablet", "pen"), ("phone", "touch"), ("laptop", "mouse")])
def test_first_run_ends_with_a_page_in_your_own_writing(open_page, empty_studio, write, shot, size, pointer):
    page = open_page(empty_studio, size)

    # Nothing here yet, so it goes straight to making one, with a name worked out from the answers.
    expect(page.get_by_role("heading", name="New handwriting")).to_be_visible()
    name = page.get_by_label("Name for this handwriting")
    page.get_by_role("radio", name="Left").check(force=True)
    page.get_by_role("radio", name="Print").check(force=True)
    expect(name).to_have_value("My left-hand print")
    page.get_by_role("radio", name="Someone else").check(force=True)
    page.get_by_label("Their name").fill("Dana")
    expect(name).to_have_value("Dana's left-hand print")
    page.get_by_role("radio", name="Mine").check(force=True)
    name.fill("Kitchen notes")
    page.get_by_role("radio", name="Cursive").check(force=True)
    expect(name).to_have_value("Kitchen notes")  # a typed name is never replaced
    shot(page, "new-handwriting")
    page.get_by_role("button", name="Create handwriting").click()

    # Touch devices start on the canvas; a mouse starts with paper.
    if size == "laptop":
        expect(page.get_by_role("heading", name="Write this on paper by hand")).to_be_visible()
        page.get_by_role("link", name="On this screen").click()
    word = page.locator(".prompt-word")
    done = []
    for _ in range(30):
        expect(word).not_to_have_text(re.compile(r"^\s*$"))
        text = word.inner_text()
        if text == "All done":
            break
        write(page, text, pointer)
        page.get_by_role("button", name="Next").click()
        expect(word).not_to_have_text(text)
        done.append(text)
        if len(done) == 4:
            shot(page, "writing")
        if len(done) >= 10:
            break
    expect(page.get_by_text("10 words learned. About 20 is enough to start.")).to_be_visible(timeout=30000)
    no_sideways_scroll(page)
    page.get_by_role("button", name="Done").click()
    expect(page.get_by_role("heading", name=re.compile(r"\d+ words? learned"))).to_be_visible(timeout=60000)
    shot(page, "learned-words")

    page.get_by_role("navigation", name="Main").get_by_role("link", name="Write").click()
    page.get_by_label("Text", exact=True).fill("a quick note about lunch")
    preview = page.get_by_alt_text("Page 1 of your text")
    expect(preview).to_be_visible()
    with page.expect_download() as download:
        page.get_by_role("button", name="Download PDF").click()
    assert download.value.suggested_filename == "a quick note about lunch.pdf"
    assert Path(download.value.path()).read_bytes().startswith(b"%PDF-")

    # Writing is home from now on, and the draft is still there.
    page.goto(empty_studio)
    expect(page.get_by_label("Text", exact=True)).to_have_value("a quick note about lunch")
