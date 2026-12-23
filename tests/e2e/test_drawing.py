"""Writing on the screen: palms, mistakes, dropped connections."""

import json
import re

import pytest

from .conftest import expect, finger_drag


def start(open_page, studio_url, give_hand, size="tablet", **options):
    page = open_page(studio_url, size, **options)
    hand = give_hand(page, "Drawing", ["on", "in"], style="cursive")
    page.goto(f"{studio_url}/#/hands/{hand}/add/screen")
    expect(page.locator(".prompt-word")).not_to_have_text(re.compile(r"^\s*$"))
    return page, hand


def listen(page):
    sent = []
    page.on("request", lambda r: sent.extend(json.loads(r.post_data)["words"]) if r.url.endswith("/strokes") else None)
    return sent


def next_word(page, write, **how):
    word = page.locator(".prompt-word")
    text = word.inner_text()
    write(page, text, **how)
    page.get_by_role("button", name="Next").click()
    expect(word).not_to_have_text(text)
    return text


def test_a_resting_palm_leaves_no_marks(open_page, studio_url, give_hand, write):
    page, _ = start(open_page, studio_url, give_hand)
    expect(page.get_by_text("Write it joined up")).to_be_visible()
    sent = listen(page)
    canvas = page.locator(".ink-canvas canvas").last
    box = canvas.bounding_box()
    text = page.locator(".prompt-word").inner_text()
    write(page, text, palm=True)
    write(page, "l", pointer="touch")  # a finger after the pen has been used
    page.get_by_role("button", name="Next").click()
    expect(page.locator(".prompt-word")).not_to_have_text(text)
    page.wait_for_timeout(300)
    assert [w["text"] for w in sent] == [text]
    points = [p for s in sent[0]["strokes"] for p in s]
    assert points and not any(x > box["width"] - 60 and y > box["height"] - 50 for x, y, _, _ in points)
    assert all(0 < p[3] <= 1 for p in points) and len({p[3] for p in points}) > 3, "pen pressure is kept"
    times = [p[2] for p in points]
    assert times == sorted(times) and times[0] == 0


def test_a_finger_can_take_over_when_the_pencil_is_gone(open_page, studio_url, give_hand, write):
    page, _ = start(open_page, studio_url, give_hand)
    next_word(page, write)
    page.wait_for_timeout(1700)
    write(page, "l", pointer="touch")
    expect(page.get_by_role("button", name="Undo")).to_be_disabled()
    page.get_by_role("button", name="Write with a finger").click()
    write(page, "l", pointer="touch")
    expect(page.get_by_role("button", name="Undo")).to_be_enabled()


def test_undo_clear_and_rotating_the_tablet(open_page, studio_url, give_hand, write):
    page, _ = start(open_page, studio_url, give_hand)
    undo, clear = page.get_by_role("button", name="Undo"), page.get_by_role("button", name="Clear")
    write(page, "i")
    write(page, "l")
    page.set_viewport_size({"width": 1180, "height": 820})
    page.wait_for_timeout(200)
    expect(undo).to_be_enabled()  # turning the tablet keeps the ink
    page.keyboard.press("Control+z")
    expect(undo).to_be_enabled()
    clear.click()
    expect(undo).to_be_disabled()
    expect(page.get_by_role("button", name="Next")).to_be_disabled()


@pytest.mark.parametrize("size", ["tablet", "phone"])
def test_words_written_offline_are_kept_and_sent_later(open_page, studio_url, give_hand, write, shot, size):
    page, hand = start(open_page, studio_url, give_hand, size, expected=["Failed to load resource", "network", "offline"])
    before = page.request.get(f"{studio_url}/api/hands/{hand}").json()
    page.route("**/strokes", lambda route: route.abort())
    first = next_word(page, write)
    expect(page.get_by_text(re.compile("1 word not saved yet"))).to_be_visible()
    second = next_word(page, write)  # saving never blocks the next word
    expect(page.get_by_text(re.compile("2 words not saved yet.*kept on this device"))).to_be_visible()
    shot(page, "writing-not-saved")

    page.unroute("**/strokes")
    page.reload()  # they survive even that
    expect(page.locator(".prompt-word")).not_to_have_text(re.compile(r"^\s*$"))
    for _ in range(100):
        after = page.request.get(f"{studio_url}/api/hands/{hand}").json()
        if after["revision"] != before["revision"] and page.evaluate("localStorage.length") >= 0:
            unsent = page.evaluate(f"Object.keys(localStorage).filter((k) => k.endsWith('unsent:{hand}')).length")
            if not unsent:
                break
        page.wait_for_timeout(100)
    assert unsent == 0
    expect(page.get_by_text("not saved yet")).to_have_count(0)
    assert first != second


def test_a_word_the_learner_skipped_comes_back_with_its_reason(open_page, studio_url, give_hand, write, shot):
    page, hand = start(open_page, studio_url, give_hand)
    summary = page.request.get(f"{studio_url}/api/hands/{hand}").json()
    refused = page.locator(".prompt-word").inner_text()
    reason = "The letters couldn't be told apart."

    def answer(route):
        words = json.loads(route.request.post_data)["words"]
        skipped = [{"text": w["text"], "reason": reason} for w in words if w["text"] == refused]
        route.fulfill(json={"added": [], "skipped": skipped, "hand": summary})

    page.route("**/strokes", answer)
    next_word(page, write)
    word = page.locator(".prompt-word")
    for _ in range(5):
        page.wait_for_timeout(150)
        if word.inner_text() == refused:
            break
        next_word(page, write)
    expect(word).to_have_text(refused)
    expect(page.get_by_text(reason)).to_be_visible()
    shot(page, "writing-again")


def test_a_phone_held_sideways(open_page, studio_url, give_hand, write, shot):
    page, _ = start(open_page, studio_url, give_hand, "phone")
    page.set_viewport_size({"width": 844, "height": 390})
    page.reload()
    expect(page.locator(".prompt-word")).not_to_have_text(re.compile(r"^\s*$"))
    page.wait_for_timeout(200)
    for part in (page.locator(".prompt-word"), page.get_by_role("button", name="Next"), page.locator(".ink-canvas")):
        box = part.bounding_box()
        assert box["y"] >= 0 and box["y"] + box["height"] <= 390, f"{part} must be on the screen without scrolling"
    write(page, page.locator(".prompt-word").inner_text(), pointer="touch")
    shot(page, "writing-sideways")


def test_trusted_pen_and_touch_never_scroll_the_page(open_page, studio_url, give_hand):
    page, _ = start(open_page, studio_url, give_hand, "phone")
    page.evaluate("scrollTo(0, 120)")
    box = page.locator(".ink-canvas").bounding_box()
    x, y = box["x"] + 60, box["y"] + 60
    before = page.evaluate("scrollY")
    finger_drag(page, x, y, 70, 100)
    assert page.evaluate("scrollY") == before
    expect(page.get_by_role("button", name="Undo")).to_be_enabled()
    page.get_by_role("button", name="Clear").click()
    cdp = page.context.new_cdp_session(page)
    mouse = {"button": "left", "buttons": 1, "clickCount": 1, "pointerType": "pen", "force": 0.6}
    cdp.send("Input.dispatchMouseEvent", {"type": "mousePressed", "x": x, "y": y, **mouse})
    cdp.send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x + 50, "y": y + 30, **mouse})
    cdp.send("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": x + 50, "y": y + 30, **mouse, "buttons": 0})
    expect(page.get_by_role("button", name="Next")).to_be_enabled()
