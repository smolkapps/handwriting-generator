"""Photos when something interrupts: a lost connection, a wrong file, leaving halfway, a badly learned word."""

from . import pen
from .conftest import expect
from .test_photo import LEARNED, LETTER, choose, open_way, photo


def test_losing_the_connection_after_sending_keeps_the_photo(open_page, studio_url, give_hand):
    """The photo had arrived and only its picture failed, but it said "The source image cannot be decoded"."""
    page, _ = open_way(open_page, studio_url, give_hand, "paper", expected=["Failed to load resource", "ERR_", "net::"])
    page.route("**/preview.jpg", lambda route: route.abort())
    choose(page, name="page.jpg", data=pen.photographed(LETTER))
    message = page.get_by_text("The photo was sent, but it couldn\u2019t be shown here.")
    expect(message).to_be_in_viewport()
    page.unroute("**/preview.jpg")
    page.get_by_role("button", name="Try again").click()
    expect(page.get_by_role("heading", name="Show where the writing is")).to_be_visible()


def test_a_wrong_photo_for_the_sheet_says_so_beside_its_button(open_page, studio_url, give_hand):
    page, _ = open_way(open_page, studio_url, give_hand, "paper", expected=["Failed to load resource"])
    page.get_by_label("Add a photo of the sheet").set_input_files(photo("x.jpg", pen.photographed(LETTER)))
    message = page.get_by_text("corner marks weren't found")
    expect(message).to_be_in_viewport(timeout=30000)
    beside = page.locator("label.file", has_text="Add a photo of the sheet").bounding_box()
    assert 0 < beside["y"] - message.bounding_box()["y"] < 180
    expect(page.get_by_text("If the page in the photo is not the printed sheet")).to_be_visible()


def test_the_next_step_stays_in_view_under_a_tall_photo(open_page, studio_url, give_hand):
    page, _ = open_way(open_page, studio_url, give_hand, "paper", "laptop")
    choose(page, name="page.jpg", data=pen.photographed(LETTER * 4))
    expect(page.get_by_role("button", name="Learn from this page")).to_be_in_viewport(ratio=1)


def test_picking_another_photo_loses_nothing_until_there_is_one(open_page, studio_url, give_hand):
    page, _ = open_way(open_page, studio_url, give_hand, "existing", expected=["Failed to load resource"])
    choose(page, name="letter.jpg", data=pen.photographed(LETTER))
    page.get_by_role("button", name="Next", exact=True).click()
    text = page.get_by_label("What the page says")
    expect(text).to_be_editable(timeout=60000)
    text.fill("Dear Sam thank you")
    another = page.get_by_label("Choose another photo")
    another.set_input_files(photo("notes.jpg", b"this is not a photo"))
    expect(page.get_by_text("couldn't be opened as a photo")).to_be_visible()
    page.get_by_role("button", name="Next", exact=True).click()
    expect(text).to_have_value("Dear Sam thank you")
    another.set_input_files(photo("other.jpg", pen.photographed(LETTER[:1])))
    expect(page.get_by_role("heading", name="Show where the writing is")).to_be_visible()
    page.get_by_role("button", name="Next", exact=True).click()
    expect(text).to_be_editable(timeout=60000)
    expect(text).not_to_have_value("Dear Sam thank you")  # those words belong to the first letter


def test_a_badly_learned_word_can_be_deleted_from_the_result(open_page, studio_url, give_hand):
    page, hand = open_way(open_page, studio_url, give_hand, "paper")
    expect(page.locator(".passage")).to_be_visible()
    lines = page.locator(".passage p").all_inner_texts()
    choose(page, name="page.jpg", data=pen.photographed(lines))
    page.get_by_role("button", name="Learn from this page").click()
    expect(page.get_by_role("heading", name=LEARNED)).to_be_visible(timeout=90000)
    learned = page.locator(".learned-word")
    total = learned.count()
    assert page.get_by_role("heading", name=f"{total} words learned").is_visible(), "every word is shown, however many"
    learned.nth(1).click()
    page.get_by_role("dialog").get_by_role("button", name="Delete this word").click()
    expect(page.get_by_role("heading", name=f"{total - 1} words learned")).to_be_visible()
    page.get_by_role("button", name="Undo").click()
    expect(page.get_by_role("heading", name=f"{total} words learned")).to_be_visible()
    learned.nth(1).click()
    page.get_by_role("dialog").get_by_role("button", name="Delete this word").click()

    # Lines can be put right without losing the list.
    learned.nth(3).click()
    dialog = page.get_by_role("dialog")
    expect(dialog.get_by_text("Each line must pass between two letters.")).to_be_visible()
    save = dialog.get_by_role("button", name="Save changes")
    expect(save).to_be_disabled()
    dialog.get_by_role("slider").first.focus()
    page.keyboard.press("ArrowRight")
    save.click()
    expect(dialog).to_have_count(0)
    expect(page.get_by_text("Saved.")).to_be_visible()
    expect(page.get_by_role("heading", name=f"{total - 1} words learned")).to_be_visible()

    # So can what it says. A different number of letters needs new lines, which have to be looked at.
    learned.nth(6).click()
    says = dialog.get_by_label("This says")
    says.fill("two words")
    save.click()
    expect(dialog.get_by_text("Type one word, without spaces.")).to_be_visible()
    says.fill("lettering")
    save.click()
    expect(dialog.get_by_text("Saved. The lines have moved, so check them.")).to_be_visible()
    expect(dialog.locator(".split-letters span")).to_have_text(list("lettering"))
    save.click()  # they were right as they are
    expect(dialog).to_have_count(0)
    expect(page.get_by_role("heading", name=f"{total - 1} words learned")).to_be_visible()

    # Once the word has gone for good, nothing offers to bring it back.
    learned.nth(5).click()
    dialog.get_by_role("button", name="Delete this word").click()
    page.get_by_role("link", name="Handwritings", exact=True).click()
    expect(page.get_by_role("heading", name="Handwritings")).to_be_visible()
    expect(page.get_by_role("button", name="Undo")).to_have_count(0)
    after = page.request.get(f"{studio_url}/api/hands/{hand}").json()
    assert after["words"] + after["needs_review"] == total - 1  # it began with one word, and two were deleted


def test_coming_back_while_a_page_is_learned_does_not_learn_it_twice(open_page, studio_url, give_hand):
    page, hand = open_way(open_page, studio_url, give_hand, "paper")
    expect(page.locator(".passage")).to_be_visible()
    lines = page.locator(".passage p").all_inner_texts()
    choose(page, name="page.jpg", data=pen.photographed(lines))
    asked = []

    def slowly(route):
        asked.append(route.request.url)
        page.wait_for_timeout(2500)
        route.continue_()

    page.route("**/learn", slowly)
    page.get_by_role("button", name="Learn from this page").click()
    page.get_by_role("link", name="Handwritings").click()
    expect(page.get_by_role("heading", name="Handwritings")).to_be_visible()
    page.go_back()
    expect(page.get_by_text("Learning the letters.")).to_be_visible()
    expect(page.get_by_role("button", name="Learn from this page")).to_have_count(0)
    expect(page.get_by_role("heading", name=LEARNED)).to_be_visible(timeout=90000)
    assert len(asked) == 1
    pages = [s for s in page.request.get(f"{studio_url}/api/hands/{hand}").json()["sources"] if s["kind"] == "photo"]
    assert len(pages) == 2, "the one it started with, and this one"
