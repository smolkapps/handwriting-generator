"""Typing and getting a page: live preview, settings, files, and a connection that comes and goes."""

import json
import re
import threading
from pathlib import Path

import pytest

from .conftest import expect, no_sideways_scroll

LETTER = """Dear Sam,

Thank you for the parcel. It came on Friday, just before the snow did, and the jam is nearly gone already.

It has been quiet here. The dog has learned to open the kitchen door, so we are thinking about a new latch.

Come and see us soon,
Ella"""


def start(open_page, studio_url, give_hand, size="laptop", **options):
    page = open_page(studio_url, size, **options)
    hand = give_hand(page, "Letters home", style="cursive", side="right")
    page.goto(f"{studio_url}/#/write?hand={hand}")
    return page, page.get_by_label("Text", exact=True), hand


def rendered(page):
    sent = []
    page.on("request", lambda r: sent.append(json.loads(r.post_data)) if r.url.endswith("/api/render") else None)
    return sent


def settled(page, wait=900):
    page.wait_for_timeout(wait)
    return page.locator(".page-stage img").get_attribute("src")


@pytest.mark.parametrize("size", ["laptop", "tablet", "phone"])
def test_settings_change_the_page(open_page, studio_url, give_hand, shot, size):
    page, text, _ = start(open_page, studio_url, give_hand, size)
    sent = rendered(page)
    text.fill(LETTER)
    expect(page.get_by_alt_text("Page 1 of your text")).to_be_visible()
    shot(page, "write", full=size == "phone")
    if size == "phone":
        page.get_by_text("Page, paper and ink").click()
    page.get_by_label("Page size", exact=True).select_option("a5")
    page.get_by_role("radio", name="Lined").check(force=True)
    page.get_by_role("radio", name="Green").check(force=True)
    page.get_by_label("Writing size").fill("1.4")
    settled(page)
    last = sent[-1]
    assert (last["page"], last["paper"], last["ink"], last["size"]) == ("a5", "lined", "#1d5c3f", 1.4)
    shot(page, "write-settings", full=size == "phone")

    seed = last["seed"]
    page.get_by_role("button", name="Change the letter shapes").click()
    settled(page)
    assert sent[-1]["seed"] != seed and {**sent[-1], "seed": 0} == {**last, "seed": 0}
    no_sideways_scroll(page)

    page.reload()  # the draft and the settings stay on this device
    expect(text).to_have_value(LETTER)
    settled(page)
    assert {**sent[-1], "seed": 0} == {**last, "seed": 0}


def test_a_late_answer_never_replaces_a_newer_page(open_page, studio_url, give_hand):
    page, text, _ = start(open_page, studio_url, give_hand)
    held, waiting = [], threading.Event()

    def slow_first(route):
        if "slow one" in route.request.post_data and not held:
            held.append(route)
            waiting.set()
        else:
            route.continue_()

    page.route("**/api/render", slow_first)
    text.fill("the slow one")
    page.wait_for_timeout(600)
    assert waiting.is_set()
    text.fill("the quick one")
    newer = settled(page)
    try:
        held[0].continue_()
    except Exception:  # the page already cancelled it, which is the point
        pass
    assert settled(page, 500) == newer


def test_long_text_turns_pages(open_page, studio_url, give_hand, shot):
    page, text, _ = start(open_page, studio_url, give_hand)
    text.fill("\n\n".join([LETTER] * 6))
    expect(page.get_by_text(re.compile(r"Page 1 of \d+"))).to_be_visible()
    page.get_by_role("button", name="Next page").click()
    expect(page.get_by_alt_text("Page 2 of your text")).to_be_visible()
    expect(page.get_by_role("button", name="Download this page as PNG")).to_be_visible()  # a PNG can't hold them all
    page.get_by_label("Page size", exact=True).select_option("card-5x7")
    settled(page)
    expect(page.get_by_role("button", name="Download PDF")).to_be_in_viewport(ratio=1)
    page.get_by_label("Page size", exact=True).select_option("letter")
    shot(page, "write-pages")
    text.fill("short now")  # page 2 is gone, so it shows the last one there is
    expect(page.get_by_alt_text("Page 1 of your text")).to_be_visible()
    expect(page.get_by_role("button", name="Next page")).to_be_hidden()
    expect(page.get_by_role("button", name="Download PNG")).to_be_visible()
    text.fill("")
    expect(page.locator(".page-stage img")).to_have_count(0)
    page.get_by_role("button", name="Download PDF").click()
    expect(page.get_by_text("Type something first.")).to_be_visible()


def test_too_much_text_is_kept_and_explained(open_page, studio_url, give_hand):
    page, text, _ = start(open_page, studio_url, give_hand, expected=["Failed to load resource"])
    most = page.request.get(f"{studio_url}/api/me").json()["limits"]["text_chars"]
    text.fill("word " * (most // 5) + "and more")
    expect(page.get_by_text(re.compile(f"The most that fits is {most:,}"))).to_be_visible()
    assert len(text.input_value()) > most
    page.wait_for_timeout(600)
    expect(page.get_by_role("button", name="Try again")).to_have_count(0)  # it would only fail again
    page.get_by_role("button", name="Download PDF").click()
    expect(page.locator(".toast")).to_have_count(0)


def test_letters_it_has_not_learned_are_named(open_page, studio_url, give_hand):
    page, text, hand = start(open_page, studio_url, give_hand)
    text.fill("\u201cQuiet\u201d caf\u00e9, isn\u2019t it")
    note = page.locator(".text-notice")
    expect(note).to_contain_text(
        "Not in Letters home yet: Q, quotation mark, comma, apostrophe. The page uses a built-in style for them.")
    expect(note).to_contain_text("Always in the built-in style: \u00e9.")  # so nobody is sent off to write it

    # The words to write are the ones from the page that have those letters, not whatever comes next.
    note.get_by_role("link", name="Write 2 words to add them").click()
    expect(page).to_have_url(re.compile(f"#/hands/{hand}/add/screen"))
    word = page.locator(".prompt-word")
    expect(word).to_have_text("isn't")
    expect(page.get_by_text("0 of 2 words for your page.")).to_be_visible()
    page.get_by_role("button", name="Skip").click()
    expect(word).to_have_text('"Quiet"')
    page.get_by_role("button", name="Skip").click()
    expect(page.get_by_text("Those were all the words for your page.")).to_be_visible()


def test_what_cannot_be_drawn_is_named(open_page, studio_url, give_hand):
    page, text, _ = start(open_page, studio_url, give_hand)
    text.fill("see you soon \U0001f600 \u4f60 \u2764\ufe0f")
    note = page.locator(".text-notice")
    expect(note).to_have_text("Left out because they can\u2019t be drawn: \U0001f600, \u4f60, \u2764.")
    text.fill("see you soon")
    expect(note).to_be_hidden()


@pytest.mark.parametrize("kind, start_bytes", [("PDF", b"%PDF-"), ("PNG", b"\x89PNG")])
def test_files(open_page, studio_url, give_hand, kind, start_bytes):
    page, text, _ = start(open_page, studio_url, give_hand)
    text.fill(LETTER)
    with page.expect_download() as download:
        page.get_by_role("button", name=re.compile(kind)).click()
    assert download.value.suggested_filename == f"Dear Sam Thank you for.{kind.lower()}"
    assert Path(download.value.path()).read_bytes().startswith(start_bytes)


def test_losing_the_connection_loses_nothing(open_page, studio_url, give_hand, shot):
    page, text, _ = start(open_page, studio_url, give_hand, expected=["Failed to load resource", "ERR_", "offline"])
    text.fill(LETTER)
    good = settled(page)
    page.context.set_offline(True)
    text.fill(LETTER + "\n\nPS. Bring boots.")
    expect(page.get_by_text("Can't connect")).to_be_visible()
    assert page.locator(".page-stage img").get_attribute("src") == good, "the last good page stays up"
    shot(page, "write-offline")
    page.context.set_offline(False)  # nobody has to press anything
    expect(page.get_by_text("Can't connect")).to_be_hidden()
    assert settled(page) != good
    expect(text).to_have_value(LETTER + "\n\nPS. Bring boots.")


def test_the_page_comes_back_even_when_the_browser_never_says_it_is_online(open_page, studio_url, give_hand):
    page, text, _ = start(open_page, studio_url, give_hand, expected=["Failed to load resource", "ERR_", "net::"])
    page.route("**/api/render", lambda route: route.abort())
    text.fill("hello again")
    expect(page.get_by_text("Can't connect")).to_be_visible()
    page.unroute("**/api/render")
    expect(page.get_by_alt_text("Page 1 of your text")).to_be_visible(timeout=12000)
    expect(page.get_by_text("Can't connect")).to_be_hidden()


def test_a_slow_page_says_it_is_updating(open_page, studio_url, give_hand):
    page, text, _ = start(open_page, studio_url, give_hand)
    text.fill("first")
    good = settled(page)
    held = []
    page.route("**/api/render", lambda route: held.append(route))
    text.fill("second")
    expect(page.get_by_text("Updating")).to_be_visible()
    assert page.locator(".page-stage img").get_attribute("src") == good
    held[0].continue_()
    expect(page.get_by_text("Updating")).to_have_count(0)


def test_writing_before_any_handwriting_exists(open_page, empty_studio):
    page = open_page(f"{empty_studio}/#/write")
    page.get_by_label("Text", exact=True).fill("hello")
    expect(page.get_by_alt_text("Page 1 of your text")).to_be_visible()
    page.get_by_role("link", name="Add your own handwriting").click()
    expect(page.get_by_role("heading", name="New handwriting")).to_be_visible()


def test_choosing_another_handwriting(open_page, studio_url, give_hand, shot):
    page, text, _ = start(open_page, studio_url, give_hand)
    other = give_hand(page, "Dana's print", writer="Dana", style="print")
    page.reload()
    text.fill("hello there")
    sent = rendered(page)
    page.get_by_role("button", name=re.compile("Handwriting:")).click()
    shot(page, "write-pick-handwriting")
    page.get_by_role("dialog").get_by_role("button", name=re.compile("Dana's print")).first.click()
    expect(page.get_by_role("dialog")).to_have_count(0)
    settled(page)
    assert sent[-1]["hand"] == other


def test_the_page_can_be_read_on_a_phone(open_page, studio_url, give_hand, shot):
    page, text, _ = start(open_page, studio_url, give_hand, "phone")
    expect(page.get_by_role("button", name="Zoom in")).to_be_hidden()
    text.fill(LETTER)
    picture = page.get_by_alt_text("Page 1 of your text")
    expect(picture).to_be_visible()
    small = picture.bounding_box()["width"]
    page.get_by_role("button", name="Zoom in").click()
    assert picture.bounding_box()["width"] > 2 * small
    no_sideways_scroll(page)
    shot(page, "write-zoomed")
    page.get_by_role("button", name="Zoom out").click()
    page.set_viewport_size({"width": 812, "height": 375})
    page.wait_for_timeout(200)
    no_sideways_scroll(page)
    assert picture.bounding_box()["width"] > 500, "a phone held sideways has room for the page"


def test_a_handwriting_that_was_deleted_is_not_swapped_silently(open_page, studio_url, give_hand):
    page, _, _ = start(open_page, studio_url, give_hand)
    page.goto(f"{studio_url}/#/write?hand=not-there")
    expect(page.get_by_text("That handwriting isn\u2019t here any more. This page uses ")).to_be_visible()
