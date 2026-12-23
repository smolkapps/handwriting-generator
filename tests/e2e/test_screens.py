"""Every screen at every size, light and dark: nothing overflows, and everything can be named, reached and pressed."""

import re

import pytest

from .conftest import SIZES, expect, no_sideways_scroll

# Things that can be pressed but are too small, or have no name for a screen reader.
_PROBLEMS = """(touch) => {
  const name = (el) => (el.getAttribute("aria-label") || el.labels?.[0]?.textContent || el.textContent
    || el.querySelector("img[alt]")?.alt || "").trim();
  const seen = (el) => el.checkVisibility() && !el.closest("[inert]") && el.getClientRects().length;
  const out = [];
  for (const el of document.querySelectorAll("a[href], button, input, select, textarea, summary")) {
    if (!seen(el) || el.classList.contains("skip-link")) continue;
    if (!name(el) && !el.closest("label")) out.push(`no name: ${el.outerHTML.slice(0, 120)}`);
    const target = el.closest("label.btn, label.choice, .check-field") || el;
    const box = target.getBoundingClientRect();
    const inText = el.matches("p a"); // links inside a sentence are exempt
    const split = el.classList.contains("split-handle"); // the whole drawing picks up the nearest split
    if (touch && !inText && !split && (box.height < 43.5 || box.width < 43.5)) {
      out.push(`${Math.round(box.width)} x ${Math.round(box.height)}: ${name(el).slice(0, 40)}`);
    }
  }
  const ids = [...document.querySelectorAll("[id]")].map((el) => el.id);
  ids.filter((id, i) => ids.indexOf(id) !== i).forEach((id) => out.push(`repeated id ${id}`));
  if (document.querySelectorAll("h1").length !== 1) out.push("needs exactly one h1");
  document.querySelectorAll("img:not([alt])").forEach((el) => out.push(`no alt: ${el.src}`));
  return out;
}"""

SCREENS = {
    "handwritings": "hands", "new": "new", "one": "hands/{hand}", "add-screen": "hands/{hand}/add/screen",
    "add-paper": "hands/{hand}/add/paper", "add-existing": "hands/{hand}/add/existing",
    "check": "hands/{hand}/check", "write": "write?hand={hand}",
}


@pytest.mark.parametrize("dark", [False, True], ids=["light", "dark"])
@pytest.mark.parametrize("size", SIZES)
def test_every_screen(open_page, studio_url, give_hand, shot, size, dark):
    page = open_page(studio_url, size, dark=dark)
    hand = give_hand(page, "Screens", to_check=["brown", "garden"], style="cursive", side="right")
    found = {}
    for name, path in SCREENS.items():
        page.goto(f"{studio_url}/#/{path.format(hand=hand)}")
        expect(page.locator("main h1")).to_have_count(1)
        page.wait_for_timeout(350)
        if name == "write":
            page.get_by_label("Text", exact=True).fill("Thank you for the jam.\n\nSee you soon")
            expect(page.get_by_alt_text("Page 1 of your text")).to_be_visible()
        no_sideways_scroll(page)
        found[name] = page.evaluate(_PROBLEMS, size != "laptop")
        shot(page, f"screen-{name}")
    assert not any(found.values()), found


def test_text_twice_as_large(open_page, studio_url, give_hand, shot):
    """Browser zoom to 200% on a small laptop leaves 683 px: everything still fits and works."""
    page = open_page(studio_url, "laptop")
    hand = give_hand(page, "Zoomed", to_check=["brown"])
    page.set_viewport_size({"width": 683, "height": 450})
    for path in SCREENS.values():
        page.goto(f"{studio_url}/#/{path.format(hand=hand)}")
        page.wait_for_timeout(250)
        no_sideways_scroll(page)


def test_the_first_screen_loads_only_from_the_studio(open_page, studio_url, give_hand):
    page = open_page(studio_url, "phone")
    asked = []
    page.on("request", lambda r: asked.append(r.url))
    page.reload()
    expect(page.locator("main h1")).to_have_count(1)
    page.wait_for_load_state("networkidle")
    away = [u for u in asked if not u.startswith((studio_url, "blob:", "data:"))]
    assert not away, away
    head = page.request.get(studio_url)
    assert "default-src 'none'" in head.headers["content-security-policy"]
    manifest = page.request.get(f"{studio_url}/manifest.webmanifest")
    assert manifest.headers["content-type"].startswith("application/manifest+json")
    for icon in manifest.json()["icons"]:
        answer = page.request.get(f"{studio_url}/{icon['src']}")
        assert answer.ok and answer.headers["content-type"] == icon["type"]
    assert re.search(r"apple-touch-icon", page.content())
