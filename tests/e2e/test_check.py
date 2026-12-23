"""Going through uncertain words: splits, text, confirming, deleting."""

import json

import pytest

from .conftest import expect, finger_drag

TO_CHECK = ["brown", "will", "illuminate", "garden"]


def start(open_page, studio_url, give_hand, size="phone", to_check=TO_CHECK, **options):
    page = open_page(studio_url, size, **options)
    hand = give_hand(page, "To check", ["one", "two"], to_check)
    page.goto(f"{studio_url}/#/hands/{hand}")
    count = len(to_check)
    page.get_by_role("link", name=f"Check {count} word{'s' if count > 1 else ''}").click()
    expect(page.locator(".check-progress")).to_have_text(f"1 of {count}")
    return page, hand


def words(page, studio_url, hand):
    found = page.request.get(f"{studio_url}/api/hands/{hand}/words?limit=100").json()["words"]
    return {w["text"]: w for w in found}


def confirm(page):
    page.wait_for_timeout(310)  # a press straight after a new word appears counts as a double tap
    page.get_by_role("button", name="Looks right").click()


def drag(page, handle, by):
    box = handle.bounding_box()
    x, y = box["x"] + box["width"] / 2, box["y"] + 8
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x + by, y, steps=4)
    page.mouse.up()


@pytest.mark.parametrize("size", ["laptop", "phone"])
def test_moving_splits_and_confirming(open_page, studio_url, give_hand, shot, size):
    page, hand = start(open_page, studio_url, give_hand, size)
    says = page.get_by_label("This says")
    first = says.input_value()
    before = words(page, studio_url, hand)[first]
    shot(page, "check-words")

    split = page.get_by_role("slider").first
    drag(page, split, 12)
    dragged = float(split.get_attribute("aria-valuenow"))
    assert dragged > before["cuts"][1] + 4
    split.focus()
    page.keyboard.press("ArrowLeft")
    page.keyboard.press("Shift+ArrowLeft")
    assert float(split.get_attribute("aria-valuenow")) == pytest.approx(dragged - 11, abs=1)

    confirm(page)
    expect(page.locator(".check-progress")).to_have_text(f"2 of {len(TO_CHECK)}")  # straight on to the next
    page.wait_for_timeout(300)
    after = words(page, studio_url, hand)[first]
    assert after["status"] == "ok" and after["cuts"][1] != before["cuts"][1]
    assert after["cuts"][2:] == pytest.approx(before["cuts"][2:], abs=0.1), "only the dragged split moved"

    page.get_by_role("button", name="Previous").click()
    expect(says).to_have_value(first)


def test_a_finger_moves_a_split_from_anywhere_along_its_line(open_page, studio_url, give_hand):
    page, _ = start(open_page, studio_url, give_hand)
    split = page.get_by_role("slider").first
    before = float(split.get_attribute("aria-valuenow"))
    handle, ink = split.bounding_box(), page.locator(".split-drawing").bounding_box()
    finger_drag(page, handle["x"] + 14, ink["y"] + ink["height"] / 3, 14, 3)
    assert float(split.get_attribute("aria-valuenow")) > before + 5
    assert page.evaluate("scrollY") == 0


def test_a_double_tap_confirms_one_word(open_page, studio_url, give_hand):
    page, _ = start(open_page, studio_url, give_hand)
    page.wait_for_timeout(350)
    page.get_by_role("button", name="Looks right").dblclick()
    page.wait_for_timeout(400)
    expect(page.locator(".check-progress")).to_have_text(f"2 of {len(TO_CHECK)}")


def test_correcting_what_a_word_says(open_page, studio_url, give_hand, shot):
    page, hand = start(open_page, studio_url, give_hand, "phone", ["wall", "on"])
    says = page.get_by_label("This says")
    letters = page.locator(".split-letters span")
    if says.input_value() != "wall":
        page.get_by_role("button", name="Skip").click()
    says.fill("well")  # as many letters as before, so the splits stay
    expect(letters).to_have_text(list("well"))
    says.fill("we ll")
    confirm(page)
    expect(page.get_by_text("without spaces")).to_be_visible()
    says.fill("welly")
    page.wait_for_timeout(310)
    says.press("Enter")
    expect(page.get_by_text("The letters were split again")).to_be_visible()
    expect(letters).to_have_text(list("welly"))
    shot(page, "check-split-again")
    page.wait_for_timeout(310)
    says.press("Enter")
    page.wait_for_timeout(300)
    assert words(page, studio_url, hand)["welly"]["status"] == "ok"


def test_deleting_can_be_undone(open_page, studio_url, give_hand, shot):
    page, hand = start(open_page, studio_url, give_hand)
    says = page.get_by_label("This says")
    first = says.input_value()
    page.get_by_role("button", name="Delete", exact=True).click()
    expect(page.locator(".check-progress")).to_have_text(f"1 of {len(TO_CHECK) - 1}")
    shot(page, "check-deleted")
    page.get_by_role("button", name="Undo").click()
    expect(says).to_have_value(first)
    page.get_by_role("button", name="Delete", exact=True).click()
    page.get_by_role("link", name="To check").click()  # leaving finishes the job
    expect(page.get_by_role("heading", name="To check")).to_be_visible()
    page.wait_for_timeout(300)
    assert first not in words(page, studio_url, hand)


def test_twenty_words_with_the_keyboard(open_page, studio_url, give_hand, shot):
    texts = [f"{a}{b}" for a in "abcde" for b in ("one", "two", "six", "ten")]
    page, hand = start(open_page, studio_url, give_hand, "laptop", texts)
    page.get_by_role("button", name="Looks right").focus()
    for n in range(2, 21):
        page.wait_for_timeout(310)  # nobody reads a word faster than this
        page.keyboard.press("Enter")
        expect(page.locator(".check-progress")).to_have_text(f"{n} of 20")
    page.wait_for_timeout(310)
    page.keyboard.press("Enter")
    expect(page.get_by_text("Every word has been looked at.")).to_be_visible()
    shot(page, "check-finished")
    page.wait_for_timeout(400)
    assert page.request.get(f"{studio_url}/api/hands/{hand}").json()["needs_review"] == 0


def test_a_word_that_was_not_saved_says_so(open_page, studio_url, give_hand):
    page, hand = start(open_page, studio_url, give_hand, expected=["Failed to load resource"])
    first = page.get_by_label("This says").input_value()

    def refuse(route):
        if route.request.method == "PATCH":
            route.abort()
        else:
            route.continue_()

    page.route("**/words/*", refuse)
    confirm(page)
    expect(page.get_by_text(f"\u201c{first}\u201d wasn\u2019t saved")).to_be_visible()
    page.unroute("**/words/*")
    page.get_by_role("button", name="Go back to it").click()
    expect(page.get_by_label("This says")).to_have_value(first)
    confirm(page)
    page.wait_for_timeout(300)
    assert json.dumps(words(page, studio_url, hand)[first]["status"]) == '"ok"'
