"""Writing on the screen: palms, mistakes, dropped connections."""

import json
import re

import pytest

from .conftest import expect, finger_drag, soon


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
    expect(page.get_by_text("Write this word in the box with the letters joined")).to_be_visible()
    sent = listen(page)
    canvas = page.locator(".ink-canvas canvas").last
    box = canvas.bounding_box()
    text = page.locator(".prompt-word").inner_text()
    write(page, text, palm=True)
    write(page, "l", pointer="touch")  # a finger after the pen has been used
    page.get_by_role("button", name="Next").click()
    expect(page.locator(".prompt-word")).not_to_have_text(text)
    soon(page, lambda: sent)
    page.wait_for_timeout(300)  # and nothing more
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
    expect(page.get_by_text(re.compile("1 word not saved yet"))).to_be_in_viewport()  # right under the box, not after the rest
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


def test_how_much_to_write_is_on_the_first_screen(open_page, studio_url, give_hand, write):
    page, _ = start(open_page, studio_url, give_hand, "phone")
    progress = page.get_by_text("2 words learned. About 20 is enough to start.")
    box = progress.bounding_box()
    assert box["y"] + box["height"] <= 844, "it must be seen without scrolling"
    next_word(page, write)
    done = page.get_by_role("button", name="Done").bounding_box()
    assert done["y"] + done["height"] <= 844


def test_a_slow_connection_never_asks_for_a_word_twice(open_page, studio_url, give_hand):
    """Every press used to send its own request for more words, and each answer brought the same ones."""
    page = open_page(studio_url, "phone")
    hand = give_hand(page, "Slow", ["on", "in"])
    page.route("**/prompts?*", lambda route: (page.wait_for_timeout(700), route.continue_()))
    page.goto(f"{studio_url}/#/hands/{hand}/add/screen")
    word, seen = page.locator(".prompt-word"), []
    for _ in range(24):
        expect(word).not_to_have_text(re.compile(r"^\s*$"))
        seen.append(word.inner_text())
        page.get_by_role("button", name="Skip").click()
        if not word.inner_text().strip():
            expect(page.get_by_text("Getting the next word")).to_be_visible()
    page.unroute_all(behavior="ignoreErrors")
    assert len(seen) == len(set(seen)), [w for w in seen if seen.count(w) > 1]


def test_skipping_clears_the_canvas(open_page, studio_url, give_hand, write):
    page, _ = start(open_page, studio_url, give_hand)
    write(page, "lo")
    page.get_by_role("button", name="Skip").click()
    expect(page.get_by_role("button", name="Undo")).to_be_disabled()
    expect(page.get_by_role("button", name="Next", exact=True)).to_be_disabled()


def test_words_run_out_offline_and_come_back_by_themselves(open_page, studio_url, give_hand):
    page, _ = start(open_page, studio_url, give_hand, "phone", expected=["Failed to load resource", "ERR_", "offline"])
    page.context.set_offline(True)
    stuck = page.locator(".prompt-note").get_by_text("Can't connect.")
    for _ in range(12):
        if stuck.is_visible():
            break
        page.get_by_role("button", name="Skip").click()
        page.wait_for_timeout(100)
    expect(stuck).to_be_visible()
    page.context.set_offline(False)
    expect(page.locator(".prompt-word")).not_to_have_text(re.compile(r"^\s*$"))
    expect(stuck).to_be_hidden()


def test_a_word_that_was_not_learned_is_marked_in_words(open_page, studio_url, give_hand, write):
    page, _ = start(open_page, studio_url, give_hand)
    write(page, "l")  # not the word that was asked for
    page.get_by_role("button", name="Next", exact=True).click()
    expect(page.locator(".written").get_by_text("Not learned")).to_be_visible(timeout=30000)


def test_removing_a_session_asks_first_and_can_be_done_later(open_page, studio_url, give_hand, write):
    page, hand = start(open_page, studio_url, give_hand)
    for _ in range(3):
        next_word(page, write)
    page.get_by_role("button", name="Done").click()
    expect(page.get_by_role("heading", name=re.compile(r"[123] words? learned"))).to_be_visible(timeout=30000)
    before = page.request.get(f"{studio_url}/api/hands/{hand}").json()["words"]
    page.get_by_role("button", name="Remove these words").click()
    page.get_by_role("dialog").get_by_role("button", name="Cancel").click()
    assert page.request.get(f"{studio_url}/api/hands/{hand}").json()["words"] == before

    page.goto(f"{studio_url}/#/hands/{hand}")
    row = page.get_by_role("listitem").filter(has_text="Written on a screen").first
    row.get_by_role("button", name=re.compile("^Remove")).click()
    page.get_by_role("dialog").get_by_role("button", name="Remove", exact=True).click()
    expect(page.get_by_text(re.compile(r"Removed \d words?\."))).to_be_visible()
    assert page.request.get(f"{studio_url}/api/hands/{hand}").json()["words"] < before


def test_a_long_word_a_page_needs_is_cut_to_fit_a_phone(open_page, studio_url, give_hand):
    """The only word with an M was too long for the screen, so M was never asked for."""
    page = open_page(studio_url, "phone")
    hand = give_hand(page, "Needs M")
    page.goto(f"{studio_url}/#/write?hand={hand}")
    page.get_by_label("Text", exact=True).fill("think about lady Margaretha\u2019s")
    page.get_by_role("link", name="Write a word to add them").click()
    expect(page.locator(".prompt-word")).to_have_text(re.compile("^Margaret"))
    page.go_back()
    page.get_by_label("Text", exact=True).fill("think about our incomprehensible%")
    page.get_by_role("link", name="Write a word to add them").click()
    expect(page.locator(".prompt-word")).to_have_text(re.compile("ble%$"))


def test_a_finger_can_press_done_right_after_the_pencil(open_page, studio_url, give_hand, write):
    """Touches below the canvas were taken for a resting palm for so long that the first press did nothing."""
    page, _ = start(open_page, studio_url, give_hand)
    next_word(page, write, pointer="pen")
    page.wait_for_timeout(450)
    page.get_by_role("button", name="Done").tap()
    expect(page.get_by_role("heading", name=re.compile(r"\d+ words? learned|No words"))).to_be_visible(timeout=30000)
