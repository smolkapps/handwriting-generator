"""Learning from photos: turning, cropping, checking the words, and photos that go wrong."""

import json
import re

import pytest

from . import pen
from .conftest import expect, finger_drag

LETTER = ["Dear Sam thank you for the jam", "the garden is very quiet now", "but five brown birds have come"]
LEARNED = re.compile(r"\d+ words? learned")


def photo(name, data, kind="image/jpeg"):
    return {"name": name, "mimeType": kind, "buffer": data}


def open_way(open_page, studio_url, give_hand, way, size="phone", **options):
    page = open_page(studio_url, size, **options)
    hand = give_hand(page, f"Photos {way}", ["on"])
    page.goto(f"{studio_url}/#/hands/{hand}/add/{way}")
    return page, hand


def choose(page, **file):
    page.locator("label.file.primary input").set_input_files(photo(**file))


@pytest.mark.parametrize("size", ["laptop", "tablet", "phone"])
def test_an_old_letter_photographed_sideways(open_page, studio_url, give_hand, shot, size):
    page, hand = open_way(open_page, studio_url, give_hand, "existing", size)
    choose(page, name="letter.jpg", data=pen.photographed(LETTER, sideways=True))
    expect(page.get_by_role("heading", name="Show where the writing is")).to_be_visible()
    frame = page.locator(".cropper")
    tall = frame.bounding_box()
    assert tall["height"] > tall["width"]
    page.get_by_role("button", name="Turn right").click()
    wide = frame.bounding_box()
    assert wide["width"] > wide["height"], "turning the photo turns the frame with it"

    # Drag one corner in with a pointer and another with the keyboard.
    corner = page.get_by_role("button", name="Move top left corner").bounding_box()
    x, y = corner["x"] + 22, corner["y"] + 22
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x + wide["width"] * 0.06, y + wide["height"] * 0.10, steps=5)
    page.mouse.up()
    page.get_by_role("button", name="Move bottom right corner").focus()
    for _ in range(4):
        page.keyboard.press("ArrowLeft")
    shot(page, "photo-crop")

    asked = []
    page.on("request", lambda r: asked.append(json.loads(r.post_data)) if r.url.endswith("/learn") else None)
    page.get_by_role("button", name="Next", exact=True).click()
    text = page.get_by_label("What the page says")
    expect(text).to_be_editable(timeout=60000)
    text.fill("\n".join(LETTER))
    shot(page, "photo-text")

    page.reload()  # nothing done so far is lost
    expect(text).to_have_value("\n".join(LETTER))
    page.get_by_role("button", name="Learn from this page").click()
    expect(page.get_by_role("heading", name=LEARNED)).to_be_visible(timeout=90000)
    shot(page, "photo-learned", full=True)
    sent = asked[-1]
    assert sent["turn"] == 90 and sent["text"] == "\n".join(LETTER)
    left, top, right, bottom = sent["crop"]
    assert (left, top) == (pytest.approx(0.06, abs=0.02), pytest.approx(0.10, abs=0.02))
    assert (right, bottom) == (pytest.approx(0.96, abs=0.005), 1)

    words = page.request.get(f"{studio_url}/api/hands/{hand}").json()
    page.get_by_role("button", name="Remove this page").click()
    page.get_by_role("dialog").get_by_role("button", name=re.compile(r"Remove \d+ words?")).click()
    expect(page.get_by_text(re.compile(r"Removed \d+ words?"))).to_be_visible()
    after = page.request.get(f"{studio_url}/api/hands/{hand}").json()
    assert after["words"] + after["needs_review"] < words["words"] + words["needs_review"]
    pick = "Choose a photo" if size == "laptop" else "Take or choose a photo"
    expect(page.get_by_text(pick, exact=True)).to_be_visible()


def test_cropping_with_a_finger(open_page, studio_url, give_hand):
    page, _ = open_way(open_page, studio_url, give_hand, "existing")
    choose(page, name="letter.jpg", data=pen.photographed(LETTER))
    corner = page.get_by_role("button", name="Move bottom left corner")
    corner.scroll_into_view_if_needed()
    box, before = corner.bounding_box(), page.evaluate("scrollY")
    finger_drag(page, box["x"] + 22, box["y"] + 22, 40, -30)
    after = corner.bounding_box()
    assert after["x"] - box["x"] == pytest.approx(40, abs=3) and box["y"] - after["y"] == pytest.approx(30, abs=3)
    assert page.evaluate("scrollY") == before


def test_the_passage_is_already_known_so_nobody_types_it(open_page, studio_url, give_hand, shot):
    page, hand = open_way(open_page, studio_url, give_hand, "paper")
    lines = page.request.get(f"{studio_url}/api/hands/{hand}/passage").json()["lines"]
    expect(page.locator(".passage p")).to_have_text(lines)
    shot(page, "paper", full=True)
    asked = []
    page.on("request", lambda r: asked.append(json.loads(r.post_data)) if r.url.endswith("/learn") else None)
    choose(page, name="page.jpg", data=pen.photographed(lines))
    page.get_by_role("button", name="Learn from this page").click()
    expect(page.get_by_role("heading", name=LEARNED)).to_be_visible(timeout=90000)
    assert asked == [{"photo": asked[0]["photo"], "text": "\n".join(lines), "turn": 0}]

    # Someone who changed a word can say so.
    page.get_by_role("button", name="Add another page").click()
    expect(page.get_by_role("heading", name="Write this on paper by hand")).to_be_visible()
    lines = page.locator(".passage p").all_inner_texts()
    choose(page, name="page.jpg", data=pen.photographed(lines))
    page.get_by_role("button", name="Edit the words").click()
    expect(page.get_by_label("What the page says")).to_have_value("\n".join(lines))


def test_files_that_are_not_photos(open_page, studio_url, give_hand, shot):
    page, _ = open_way(open_page, studio_url, give_hand, "existing", expected=["Failed to load resource"])
    choose(page, name="notes.jpg", data=b"this is not a photo")
    expect(page.get_by_text("couldn't be opened as a photo")).to_be_visible()
    shot(page, "photo-unreadable")
    choose(page, name="letters.zip", data=b"PK", kind="application/zip")
    expect(page.get_by_text("That file is not a photo or a PDF.")).to_be_visible()
    choose(page, name="huge.jpg", data=b"\xff" * (32 << 20))
    expect(page.get_by_text(re.compile(r"That file is 32 MB\. Use one under 30 MB"))).to_be_visible()
    choose(page, name="letter.jpg", data=pen.photographed(LETTER))
    expect(page.get_by_role("heading", name="Show where the writing is")).to_be_visible(timeout=30000)


def test_a_photo_that_is_gone_keeps_the_typed_text(open_page, studio_url, give_hand):
    page, _ = open_way(open_page, studio_url, give_hand, "existing", expected=["Failed to load resource"])
    choose(page, name="letter.jpg", data=pen.photographed(LETTER))
    page.get_by_role("button", name="Next", exact=True).click()
    text = page.get_by_label("What the page says")
    expect(text).to_be_editable(timeout=60000)
    text.fill("Dear Sam thank you")
    gone = {"error": {"code": "not_found", "message": "That photo has been removed. Choose it again."}}
    page.route("**/learn", lambda route: route.fulfill(status=404, json=gone))
    page.get_by_role("button", name="Learn from this page").click()
    expect(page.get_by_text("Photos are deleted after about an hour")).to_be_visible()
    choose(page, name="letter.jpg", data=pen.photographed(LETTER))
    page.get_by_role("button", name="Next", exact=True).click()
    expect(text).to_have_value("Dear Sam thank you")


def test_learning_that_fails_can_be_tried_again(open_page, studio_url, give_hand, shot):
    page, _ = open_way(open_page, studio_url, give_hand, "existing", expected=["Failed to load resource"])
    choose(page, name="letter.jpg", data=pen.photographed(LETTER))
    page.get_by_role("button", name="Next", exact=True).click()
    text = page.get_by_label("What the page says")
    expect(text).to_be_editable(timeout=60000)
    text.fill("\n".join(LETTER))
    page.route("**/learn", lambda route: route.fulfill(status=500, body="oops"))
    learn = page.get_by_role("button", name="Learn from this page")
    learn.click()
    expect(page.get_by_text("Something went wrong. Try again.")).to_be_visible()
    shot(page, "photo-failed")
    page.unroute("**/learn")
    learn.click()
    expect(page.get_by_role("heading", name=LEARNED)).to_be_visible(timeout=90000)
