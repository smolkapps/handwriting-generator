"""The list, one handwriting, and keeping or deleting it."""

import re
from pathlib import Path

import pytest

from .conftest import expect, no_sideways_scroll


@pytest.mark.parametrize("size", ["laptop", "tablet", "phone"])
def test_letters_and_the_words_they_came_from(open_page, studio_url, give_hand, shot, size):
    page = open_page(studio_url, size)
    give_hand(page, "Mine, cursive", style="cursive", side="right", to_check=["wall"])
    page.goto(f"{studio_url}/#/hands")
    page.reload()
    shot(page, "handwritings")
    page.get_by_role("link", name=re.compile("Mine, cursive")).first.click()
    expect(page.get_by_role("heading", name="Mine, cursive")).to_be_visible()
    expect(page.get_by_text(re.compile(r"^Cursive, right hand\. \d+ of 62 letters and numbers, 1 word to check\.$"))).to_be_visible()
    shot(page, "handwriting", full=True)

    page.get_by_label("Try a few words").fill("hello dog")
    expect(page.get_by_alt_text("\u201chello dog\u201d in Mine, cursive")).to_be_visible()

    page.get_by_role("button", name=re.compile("^q, 1 sample")).click()
    dialog = page.get_by_role("dialog")
    expect(dialog.get_by_role("link", name=re.compile("quick"))).to_be_visible()
    shot(page, "letter")
    dialog.get_by_role("link", name=re.compile("quick")).click()
    expect(page.get_by_role("heading", name="Words with q")).to_be_visible()
    expect(page.get_by_label("This says")).to_have_value("quick")
    page.go_back()
    page.get_by_role("button", name="Q, not learned yet").click()
    expect(page.get_by_role("dialog").get_by_role("heading", name="No Q yet")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.get_by_role("dialog")).to_have_count(0)
    expect(page.get_by_role("button", name="period, not learned yet")).to_be_visible()
    no_sideways_scroll(page)


def test_edit_export_import_delete(open_page, studio_url, give_hand, shot, tmp_path):
    page = open_page(studio_url, "laptop", expected=["Failed to load resource"])
    hand = give_hand(page, "Old name")
    page.goto(f"{studio_url}/#/hands/{hand}")
    page.get_by_role("button", name="Edit details").click()
    page.get_by_role("dialog").get_by_label("Name", exact=True).fill("")
    page.get_by_role("button", name="Save").click()
    expect(page.get_by_text("Give this handwriting a name.")).to_be_visible()
    page.get_by_role("dialog").get_by_label("Name", exact=True).fill("New name")
    page.get_by_role("radio", name="Left").check(force=True)
    shot(page, "edit-details")
    page.get_by_role("button", name="Save").click()
    expect(page.get_by_role("heading", name="New name")).to_be_visible()

    with page.expect_download() as download:
        page.get_by_role("button", name="Export").click()
    saved = tmp_path / "exported.zip"
    download.value.save_as(saved)
    assert saved.read_bytes()[:2] == b"PK"

    page.get_by_role("button", name="Delete", exact=True).click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text(re.compile(r"All \d+ words written for it will be gone"))
    shot(page, "delete-handwriting")
    dialog.get_by_role("button", name="Cancel").click()
    expect(dialog).to_have_count(0)
    page.get_by_role("button", name="Delete", exact=True).click()
    page.get_by_role("button", name="Delete handwriting").click()
    expect(page.get_by_text("Deleted New name.")).to_be_visible()

    # An exported file brings it back.
    page.goto(f"{studio_url}/#/hands")
    page.get_by_label("Import a file").set_input_files(saved)
    expect(page.get_by_role("heading", name="New name")).to_be_visible()


def test_a_file_that_is_not_a_handwriting(open_page, studio_url, give_hand):
    page = open_page(studio_url, "phone", expected=["Failed to load resource"])
    give_hand(page, "Here")
    page.goto(f"{studio_url}/#/hands")
    page.get_by_label("Import a file").set_input_files(
        {"name": "x.zip", "mimeType": "application/zip", "buffer": b"no"},
    )
    expect(page.get_by_text("isn't an exported handwriting")).to_be_visible()


@pytest.mark.parametrize("size", ["laptop", "phone"])
def test_long_names_fit(open_page, studio_url, give_hand, shot, size):
    page = open_page(studio_url, size)
    name = "Bartholomew-Featherstonehaugh's unusually careful wedding invitation cursive 2026"[:80]
    hand = give_hand(page, name)
    for path in ("hands", f"hands/{hand}", f"hands/{hand}/add/screen", f"write?hand={hand}"):
        page.goto(f"{studio_url}/#/{path}")
        page.wait_for_timeout(400)
        no_sideways_scroll(page)
        shot(page, "long-name-" + path.split("?")[0].replace(hand, "one").replace("/", "-"))


def test_pages_that_do_not_exist(open_page, studio_url, give_hand, shot):
    page = open_page(f"{studio_url}/#/hands/nobody", "phone", expected=["Failed to load resource"])
    expect(page.get_by_text("That handwriting doesn't exist.")).to_be_visible()
    shot(page, "not-found")
    page.goto(f"{studio_url}/#/no/such/page")
    expect(page.get_by_role("heading", name="Page not found")).to_be_visible()


def test_a_studio_that_does_not_answer(open_page, studio_url, give_hand, shot):
    page = open_page(studio_url, "phone", expected=["Failed to load resource", "ERR_"])
    give_hand(page, "Still here")
    page.route("**/api/hands", lambda route: route.abort())
    page.goto(f"{studio_url}/#/hands")
    expect(page.get_by_text("Can't connect")).to_be_visible()
    shot(page, "no-connection")
    page.unroute("**/api/hands")
    page.get_by_role("button", name="Try again").click()
    expect(page.get_by_role("link", name=re.compile("Still here")).first).to_be_visible()
    page.route("**/api/hands", lambda route: route.abort())
    page.reload()
    expect(page.get_by_text("Can't connect")).to_be_visible()
    page.unroute("**/api/hands")  # left alone, it comes back by itself
    expect(page.get_by_role("link", name=re.compile("Still here")).first).to_be_visible(timeout=12000)


def test_the_whole_way_by_keyboard(open_page, studio_url, give_hand, browser):
    # Safari only stops at links with Option held down, unless a setting is changed.
    tab = "Alt+Tab" if browser.browser_type.name == "webkit" else "Tab"
    page = open_page(studio_url, "laptop")
    hand = give_hand(page, "Keys only")
    page.goto(f"{studio_url}/#/hands/{hand}")
    expect(page.get_by_role("heading", name="Keys only")).to_be_visible()
    seen = []
    for _ in range(60):
        page.keyboard.press(tab)
        name = page.evaluate("""() => {
          const el = document.activeElement;
          const ring = getComputedStyle(el);
          return [(el.getAttribute('aria-label') || el.textContent || '').trim().slice(0, 40), ring.outlineStyle];
        }""")
        seen.append(name)
        if name[0].startswith("Add writing"):
            break
    assert seen[-1][0].startswith("Add writing"), seen
    assert all(style != "none" for label, style in seen if label), f"focus must be visible: {seen}"
    page.keyboard.press("Enter")
    expect(page.get_by_role("heading", name="Add writing")).to_be_visible()


def test_someone_elses_handwriting_starts_with_a_letter_of_theirs(open_page, studio_url, give_hand):
    page = open_page(f"{studio_url}/#/new", "laptop")
    page.get_by_role("radio", name="Someone else").check(force=True)
    page.get_by_label("Their name").fill("Annie")
    page.get_by_role("button", name="Create handwriting").click()
    expect(page.get_by_role("heading", name="Use a letter, a list or a notebook page")).to_be_visible()
    page.get_by_role("link", name="On this screen").click()
    expect(page.get_by_text("Ask Annie to write this word in the box.")).to_be_visible()


def test_two_handwritings_never_share_a_name(open_page, studio_url, give_hand):
    page = open_page(studio_url, "laptop")
    give_hand(page, "Twin")
    page.goto(f"{studio_url}/#/new")
    page.get_by_label("Name for this handwriting").fill(" Twin ")
    page.get_by_role("button", name="Create handwriting").click()
    expect(page.get_by_text("You already have a handwriting with this name.")).to_be_visible()


def test_going_back_closes_what_was_open(open_page, studio_url, give_hand):
    page = open_page(studio_url, "laptop")
    hand = give_hand(page, "Keep me")
    page.goto(f"{studio_url}/#/hands")
    page.goto(f"{studio_url}/#/hands/{hand}")
    page.get_by_role("button", name="Delete", exact=True).click()
    expect(page.get_by_role("dialog")).to_be_visible()
    page.go_back()
    expect(page.get_by_role("heading", name="Handwritings")).to_be_visible()
    expect(page.get_by_role("dialog")).to_have_count(0)


def test_a_message_goes_when_its_screen_does(open_page, studio_url, give_hand):
    page = open_page(studio_url, "phone", expected=["Failed to load resource"])
    give_hand(page, "Here too")
    page.goto(f"{studio_url}/#/hands")
    page.get_by_label("Import a file").set_input_files({"name": "x.zip", "mimeType": "application/zip", "buffer": b"no"})
    message = page.get_by_text("isn't an exported handwriting")
    expect(message).to_be_visible()
    page.get_by_role("link", name="Write", exact=True).click()
    expect(page.get_by_label("Text", exact=True)).to_be_visible()
    expect(message).to_have_count(0)


def test_what_is_kept_is_said_before_anything_is_given(open_page, studio_url, give_hand):
    page = open_page(f"{studio_url}/#/new", "phone")
    page.get_by_text("What is kept, and who can see it").click()
    expect(page.get_by_text("All of it stays on the computer that runs this app.")).to_be_visible()
    hand = give_hand(page, "Careful")
    for way in ("paper", "existing"):
        page.goto(f"{studio_url}/#/hands/{hand}/add/{way}")
        expect(page.get_by_text("The photo is deleted as soon as its words are learned, or after about an hour.")).to_be_visible()


def test_importing_a_copy_gives_it_its_own_name(open_page, studio_url, give_hand, tmp_path):
    page = open_page(studio_url, "laptop")
    hand = give_hand(page, "Only one")
    page.goto(f"{studio_url}/#/hands/{hand}")
    with page.expect_download() as download:
        page.get_by_role("button", name="Export").click()
    download.value.save_as(tmp_path / "copy.zip")
    page.goto(f"{studio_url}/#/hands")
    page.get_by_label("Import a file").set_input_files(tmp_path / "copy.zip")
    expect(page.get_by_role("heading", name="Only one 2")).to_be_visible()
    expect(page.get_by_text("so this copy is called \u201cOnly one 2\u201d")).to_be_visible()


def test_a_double_tap_creates_one_handwriting(open_page, studio_url, give_hand):
    """The second tap could land after the first had finished and before the screen changed."""
    page = open_page(f"{studio_url}/#/new", "phone")
    page.get_by_label("Name for this handwriting").fill("Only once")
    held = []
    next_screen = re.compile(r"/api/hands/only-once$")
    page.route(next_screen, lambda route: route.continue_() if held else held.append(route))  # it is slow to open
    create = page.get_by_role("button", name="Create handwriting")
    create.tap()
    for _ in range(50):
        if held:
            break
        page.wait_for_timeout(50)
    create.tap(timeout=2000)
    page.wait_for_timeout(300)
    hands = page.request.get(f"{studio_url}/api/hands").json()["hands"]
    assert [h["name"] for h in hands].count("Only once") == 1
    held[0].continue_()
    expect(page.get_by_role("heading", name="Add writing")).to_be_visible()
