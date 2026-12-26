"""Accounts on a shared server: joining, being signed out mid-sentence, and keeping people apart."""

import re
import uuid

import pytest

from .conftest import PASSWORD, expect


def join(page, server_url, name="Sam"):
    email = f"{name.lower()}-{uuid.uuid4().hex[:8]}@example.com"
    page.goto(f"{server_url}/#/join")
    page.get_by_label("Your name").fill(name)
    page.get_by_label("Email").fill(email)
    page.get_by_label("Password").fill(PASSWORD)
    page.get_by_role("button", name="Create account").click()
    expect(page.get_by_role("heading", name="New handwriting")).to_be_visible(timeout=30000)
    return email


def sign_in(page, email, password=PASSWORD):
    expect(page.get_by_role("heading", name="Sign in")).to_be_visible()
    page.get_by_label("Email").fill(email)
    page.get_by_label("Password", exact=True).fill(password)
    page.get_by_role("button", name="Sign in").click()


@pytest.fixture
def visit(open_page):
    return lambda url, size="phone", **more: open_page(url, size, expected=["401", "403", "409", "Failed to load"], **more)


def test_join_sign_out_and_back_in(visit, server_url, shot):
    page = visit(server_url)
    expect(page.get_by_role("heading", name="Sign in")).to_be_visible()
    expect(page.get_by_role("navigation")).to_have_count(0)
    shot(page, "sign-in")
    email = join(page, server_url)
    page.get_by_role("link", name="Account").click()
    page.get_by_role("button", name="Sign out", exact=True).click()
    sign_in(page, email, "not the password")
    expect(page.get_by_role("alert").filter(has_text=re.compile("password", re.I)).first).to_be_visible()
    sign_in(page, email)
    expect(page.get_by_role("heading", name="New handwriting")).to_be_visible()


def test_short_passwords_are_caught_before_sending(visit, server_url, shot):
    page = visit(f"{server_url}/#/join/some-invite")
    page.get_by_label("Your name").fill("Sam")
    page.get_by_role("button", name="Create account").click()
    expect(page.get_by_text("Enter an email address.")).to_be_visible()
    page.get_by_label("Email").fill("sam@example.com")
    page.get_by_label("Password").fill("short")
    page.get_by_role("button", name="Create account").click()
    expect(page.get_by_text("Use at least 10 characters.")).to_be_visible()
    shot(page, "join")


def test_signed_out_while_writing(visit, server_url, give_hand, write, shot):
    """Nothing typed or drawn is lost, and the refused request is sent again after signing in."""
    page = visit(server_url, "tablet")
    email = join(page, server_url)
    hand = give_hand(page, "Mine")
    page.goto(f"{server_url}/#/write?hand={hand}")
    text = page.get_by_label("Text", exact=True)
    text.fill("half a sentence")
    expect(page.get_by_alt_text("Page 1 of your text")).to_be_visible()
    page.context.clear_cookies()
    text.fill("half a sentence and the rest")
    expect(page.get_by_text("You were signed out.")).to_be_visible()
    shot(page, "signed-out")
    expect(page.get_by_label("Email")).to_have_value(email)
    page.get_by_label("Password").fill(PASSWORD)
    page.get_by_role("button", name="Sign in").click()
    expect(text).to_be_visible()
    expect(text).to_have_value("half a sentence and the rest")

    page.goto(f"{server_url}/#/hands/{hand}/add/screen")
    word = page.locator(".prompt-word")
    expect(word).not_to_have_text(re.compile(r"^\s*$"))
    before = page.request.get(f"{server_url}/api/hands/{hand}").json()
    write(page, word.inner_text())
    page.context.clear_cookies()
    page.get_by_role("button", name="Next").click()
    expect(page.get_by_text("You were signed out.")).to_be_visible()
    page.get_by_label("Password").fill(PASSWORD)
    page.get_by_role("button", name="Sign in").click()
    expect(page.locator(".written.saving")).to_have_count(0, timeout=30000)
    expect(page.locator(".written")).to_have_count(1)
    assert page.request.get(f"{server_url}/api/hands/{hand}").json()["revision"] >= before["revision"]


def test_two_people_on_one_device(visit, server_url, give_hand):
    page = visit(server_url)
    join(page, server_url, "Sam")
    hand = give_hand(page, "Sam's writing")
    page.goto(f"{server_url}/#/write?hand={hand}")
    text = page.get_by_label("Text", exact=True)
    text.fill("Sam's private letter")
    page.wait_for_timeout(400)
    page.get_by_role("link", name="Account").click()
    page.get_by_role("button", name="Sign out", exact=True).click()
    expect(page.get_by_role("heading", name="Sign in")).to_be_visible()
    join(page, server_url, "Ella")
    page.goto(f"{server_url}/#/write")
    expect(text).to_have_value("")
    page.goto(f"{server_url}/#/hands/{hand}")
    expect(page.get_by_text("That handwriting doesn't exist.")).to_be_visible()


def test_what_is_kept_is_said_before_joining_and_after(visit, server_url, shot):
    page = visit(f"{server_url}/#/join")
    page.get_by_text("What is kept, and who can see it").click()
    answers = page.locator(".kept")
    for said in ("A picture of each word you add", "photos of whole pages are deleted", "Other people who sign in can\u2019t see any of this",
                 "The person who runs this site can open the files", "sends it to no one else", "deleted from this site at once"):
        expect(answers).to_contain_text(said)
    shot(page, "join-kept", full=True)
    join(page, server_url)
    page.get_by_role("link", name="Account").click()
    expect(page.get_by_role("heading", name="What is kept, and who can see it")).to_be_visible()
    expect(page.get_by_text("your name and your email address")).to_be_visible()


def test_an_invite_opened_while_signed_in_does_not_start_a_second_account(visit, server_url):
    page = visit(server_url)
    email = join(page, server_url)
    page.goto(f"{server_url}/#/join/another-invite")
    expect(page.get_by_role("heading", name="You already have an account")).to_be_visible()
    expect(page.get_by_text(f"You are signed in as {email}.")).to_be_visible()
    expect(page.get_by_role("button", name="Create account")).to_have_count(0)


def test_a_deleted_account_leaves_no_text_behind_in_another_tab(visit, server_url, give_hand):
    page = visit(server_url, "laptop")
    join(page, server_url)
    hand = give_hand(page, "Mine")
    page.goto(f"{server_url}/#/write?hand={hand}")
    page.get_by_label("Text", exact=True).fill("a private letter")
    page.wait_for_timeout(400)
    other = page.context.new_page()
    other.goto(f"{server_url}/#/account")
    other.get_by_role("button", name="Delete account").click()
    dialog = other.get_by_role("dialog")
    expect(dialog).to_contain_text("what you typed in this browser are deleted too")
    dialog.get_by_label("Your password").fill(PASSWORD)
    dialog.get_by_role("button", name="Delete my account").click()
    expect(other.get_by_role("heading", name="Sign in")).to_be_visible()
    expect(page.get_by_role("heading", name="Sign in")).to_be_visible()
    expect(page.get_by_text("You were signed out.")).to_have_count(0)
    page.get_by_role("link", name="Create an account").click()
    expect(page.get_by_role("button", name="Create account")).to_be_visible()
    assert "private letter" not in page.evaluate("JSON.stringify(localStorage)")


def test_account_page(visit, server_url, give_hand, shot):
    page = visit(server_url, "laptop")
    email = join(page, server_url)
    give_hand(page, "Mine")
    page.get_by_role("link", name="Account").click()
    expect(page.get_by_text("this device")).to_be_visible()
    expect(page.get_by_text(re.compile(r"Handwritings use [\d.]+ MB of [\d,]+ MB\."))).to_be_visible()
    shot(page, "account", full=True)

    page.get_by_label("Name", exact=True).fill("Samantha")
    page.get_by_role("button", name="Save name").click()
    expect(page.get_by_text("Name saved.")).to_be_visible()

    passwords = page.locator("section").filter(has=page.get_by_role("heading", name="Password", exact=True))
    passwords.get_by_label("Current password").fill("wrong wrong wrong")
    passwords.get_by_label("New password").fill("another long password")
    passwords.get_by_role("button", name="Change password").click()
    expect(passwords.get_by_role("alert").filter(has_text=re.compile("password"))).to_be_visible()
    passwords.get_by_label("Current password").fill(PASSWORD)
    passwords.get_by_role("button", name="Change password").click()
    expect(page.get_by_text("Password changed.")).to_be_visible()

    page.get_by_role("button", name="Delete account").click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text("1 handwriting will be deleted: Mine.")
    shot(page, "delete-account")
    dialog.get_by_label("Your password").fill("another long password")
    dialog.get_by_role("button", name="Delete my account").click()
    expect(page.get_by_role("heading", name="Sign in")).to_be_visible()
    sign_in(page, email, "another long password")
    expect(page.get_by_role("alert").filter(has_text=re.compile("password", re.I)).first).to_be_visible()


def test_joining_by_invite_and_a_forgotten_password(visit, invite_only, shot):
    url, admin = invite_only
    page = visit(url)
    expect(page.get_by_text("open the invite link you were sent")).to_be_visible()
    email = f"kim-{uuid.uuid4().hex[:8]}@example.com"

    invite = admin("invite")
    page.goto(invite)
    page.get_by_label("Your name").fill("Kim")
    page.get_by_label("Email").fill(email)
    page.get_by_label("Password").fill(PASSWORD)
    page.get_by_role("button", name="Create account").click()
    expect(page.get_by_role("heading", name="New handwriting")).to_be_visible(timeout=30000)

    late = visit(invite)  # someone else with the same link
    late.get_by_label("Email").fill("late@example.com")
    late.get_by_label("Password").fill(PASSWORD)
    late.get_by_role("button", name="Create account").click()
    expect(late.get_by_role("alert").filter(has_text=re.compile("invite|used|expired", re.I))).to_be_visible()
    expect(late.get_by_label("Email")).to_have_value("late@example.com")

    late.goto(admin("reset", email))
    late.get_by_label("New password").fill("a brand new password")
    late.get_by_role("button", name="Save password").click()
    expect(late.get_by_role("heading", name="Password changed")).to_be_visible()
    late.get_by_role("link", name="Sign in").click()
    sign_in(late, email, "a brand new password")
    expect(late.get_by_role("heading", name="New handwriting")).to_be_visible(timeout=30000)


def test_reset_links_that_have_expired(visit, server_url, shot):
    page = visit(f"{server_url}/#/reset/no-such-token")
    page.get_by_label("New password").fill("another long password")
    page.get_by_role("button", name="Save password").click()
    expect(page.get_by_role("alert").filter(has_text=re.compile("expired|already used"))).to_be_visible()
    shot(page, "reset")


def test_local_studios_have_no_accounts(open_page, studio_url, give_hand):
    page = open_page(studio_url, "laptop")
    give_hand(page, "Local")
    page.goto(f"{studio_url}/#/hands")
    expect(page.get_by_role("link", name="Handwritings")).to_be_visible()
    expect(page.get_by_role("link", name="Account")).to_have_count(0)


def test_carrying_on_with_a_phone(visit, server_url, give_hand, write, shot):
    page = visit(server_url, "laptop")
    join(page, server_url)
    hand = give_hand(page, "Mine", ["on"])
    page.goto(f"{server_url}/#/hands/{hand}/add/screen")
    page.get_by_role("button", name="Use a phone or iPad instead").click()
    dialog = page.get_by_role("dialog")
    code = dialog.get_by_alt_text("Code that opens this page on another device")
    expect(code).to_be_visible()
    assert code.evaluate("(img) => img.decode().then(() => img.naturalWidth)") > 50
    shot(page, "phone-code")
    address = dialog.locator("code").inner_text()

    # The other device needs no password, and lands on the canvas for the same handwriting.
    if address.startswith(server_url):
        phone = visit(address)
        expect(phone).to_have_url(re.compile(f"#/hands/{hand}/add/screen"))
        word = phone.locator(".prompt-word")
        expect(word).not_to_have_text(re.compile(r"^\s*$"))
        write(phone, word.inner_text(), pointer="touch")
        phone.get_by_role("button", name="Next").click()
        expect(phone.locator(".written.saved, .written.skipped")).to_have_count(1, timeout=30000)
    page.keyboard.press("Escape")
    expect(dialog).to_have_count(0)


def test_a_studio_other_devices_cannot_reach_says_how_to_change_that(open_page, studio_url, give_hand):
    page = open_page(studio_url, "laptop")
    if page.request.get(f"{studio_url}/api/me").json()["features"]["phone_link"]:
        pytest.skip("This studio already lets other devices in.")
    hand = give_hand(page, "Local", ["on"])
    page.goto(f"{studio_url}/#/hands/{hand}/add/paper")
    page.get_by_role("button", name="Use your phone\u2019s camera").click()
    expect(page.get_by_role("dialog")).to_contain_text("handwrite studio --lan")
