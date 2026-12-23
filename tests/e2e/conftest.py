"""Journeys through the studio in a real browser.

They are skipped unless Playwright is installed::

    pip install playwright && playwright install chromium webkit
    pytest tests/e2e

Each file gets its own studio on an empty temporary folder. To use one that is
already running instead, set ``HANDWRITE_E2E_URL`` (one person's studio) and
``HANDWRITE_E2E_ACCOUNTS_URL`` (a server with open sign-up). Other settings:
``HANDWRITE_E2E_BROWSERS`` (default ``chromium,webkit``) and
``HANDWRITE_E2E_SHOTS``, a folder to save a picture of every screen to.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from . import pen

try:
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import expect, sync_playwright
except ImportError:
    sync_playwright = expect = None

ROOT = Path(__file__).resolve().parents[2]
SIZES = {"laptop": (1366, 900), "tablet": (820, 1180), "phone": (390, 844)}
BROWSERS = [b.strip() for b in os.environ.get("HANDWRITE_E2E_BROWSERS", "chromium,webkit").split(",") if b.strip()]
SHOTS = os.environ.get("HANDWRITE_E2E_SHOTS")
PASSWORD = "a long enough password"

# WebKit reports its own styling of any <select> as a refused stylesheet, even on an otherwise empty page.
# It also reports a request to our own server that was cut off by leaving the page as failing
# "access control checks", which can't apply to a page talking to its own server.
KNOWN_NOISE = re.compile(
    r"Refused to apply a stylesheet because its hash, its nonce, or 'unsafe-inline'"
    r"|127\.0\.0\.1:\d+/api/\S* due to access control checks")


# -- the studio ----------------------------------------------------------------


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="session", autouse=True)
def _needs_playwright():
    if sync_playwright is None:
        pytest.skip("Playwright isn't installed. Run: pip install playwright && playwright install chromium webkit")


def _start(home: Path, command: str, *args: str):
    if importlib.util.find_spec("handwriting_generator.studio.app") is None:
        pytest.skip("handwriting_generator.studio.app isn't here. Set HANDWRITE_E2E_URL to use a running studio.")
    port = _free_port()
    log = open(home / "studio.log", "wb")
    process = subprocess.Popen(
        [sys.executable, "-m", "handwriting_generator", command, "--port", str(port), *args],
        cwd=ROOT, env={**os.environ, "HANDWRITING_HOME": str(home / "hands")}, stdout=log, stderr=log,
    )
    url = f"http://127.0.0.1:{port}"
    for _ in range(200):
        try:
            urllib.request.urlopen(f"{url}/api/me", timeout=2).close()
            return url, process
        except (urllib.error.URLError, OSError):
            if process.poll() is not None:
                break
            time.sleep(0.1)
    process.kill()
    pytest.fail(f"The studio didn't start:\n{(home / 'studio.log').read_text()}")


# One studio per file: starting takes a second, and a whole run would hit the server's upload limits.


@pytest.fixture(scope="module")
def studio_url(tmp_path_factory):
    if url := os.environ.get("HANDWRITE_E2E_URL"):
        yield url.rstrip("/")
        return
    url, process = _start(tmp_path_factory.mktemp("studio"), "studio")
    yield url
    process.terminate()
    process.wait(20)


@pytest.fixture(scope="module")
def server_url(tmp_path_factory):
    if url := os.environ.get("HANDWRITE_E2E_ACCOUNTS_URL"):
        yield url.rstrip("/")
        return
    home = tmp_path_factory.mktemp("server")
    url, process = _start(home, "serve", "--data", str(home / "data"), "--signup", "open")
    yield url
    process.terminate()
    process.wait(20)


@pytest.fixture(scope="module")
def invite_only(tmp_path_factory):
    """A server people can only join by invite: its address, and ``admin("invite")`` for the links its owner prints."""
    if os.environ.get("HANDWRITE_E2E_URL"):
        pytest.skip("Needs a server started here, to print links.")
    home = tmp_path_factory.mktemp("invites")
    url, process = _start(home, "serve", "--data", str(home / "data"), "--signup", "invite")

    def admin(*args):
        done = subprocess.run(
            [sys.executable, "-m", "handwriting_generator", "accounts", "--data", str(home / "data"), *args],
            cwd=ROOT, capture_output=True, text=True, timeout=60, check=True,
        )
        return re.search(r"https?://\S+", done.stdout).group()

    yield url, admin
    process.terminate()
    process.wait(20)


@pytest.fixture
def empty_studio(studio_url):
    """Delete every handwriting first. Never done to a studio someone else started, unless they said it's disposable."""
    if os.environ.get("HANDWRITE_E2E_URL") and not os.environ.get("HANDWRITE_E2E_DISPOSABLE"):
        pytest.skip("This test empties the studio. Set HANDWRITE_E2E_DISPOSABLE=1 if that is fine.")

    def ask(method, path):
        request = urllib.request.Request(studio_url + path, method=method, headers={"X-Studio": "1", "Origin": studio_url})
        with urllib.request.urlopen(request, timeout=30) as answer:
            return answer.read()

    for hand in json.loads(ask("GET", "/api/hands"))["hands"]:
        ask("DELETE", f"/api/hands/{hand['id']}")
    return studio_url


# -- the browser ---------------------------------------------------------------


@pytest.fixture(scope="session")
def _playwright(_needs_playwright):
    with sync_playwright() as p:
        yield p


@pytest.fixture(scope="session", params=BROWSERS)
def browser(request, _playwright):
    try:
        browser = getattr(_playwright, request.param).launch()
    except PlaywrightError as exc:
        pytest.skip(f"{request.param} isn't installed for Playwright: {str(exc).splitlines()[0]}")
    yield browser
    browser.close()


@pytest.fixture
def open_page(browser):
    """``open_page(url, size, dark=False)`` gives a page that fails the test on unexpected console errors."""
    contexts, trouble = [], []

    def open_page(url, size="laptop", *, dark=False, expected=()):
        width, height = SIZES[size]
        touch = size != "laptop"
        context = browser.new_context(
            viewport={"width": width, "height": height}, has_touch=touch, is_mobile=touch,
            device_scale_factor=2 if touch else 1, color_scheme="dark" if dark else "light", locale="en-US",
            accept_downloads=True,
        )
        contexts.append(context)
        page = context.new_page()
        page.set_default_timeout(15000)

        def heard(text):
            if not KNOWN_NOISE.search(text) and not any(re.search(e, text) for e in expected):
                trouble.append(text)

        page.on("console", lambda m: heard(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: heard(str(e)))
        page.size = size
        page.dark = dark
        page.goto(url)
        return page

    yield open_page
    for context in contexts:
        context.close()
    assert not trouble, trouble


@pytest.fixture
def shot(browser):
    """Save a picture of the current screen when a folder for them was given."""

    def shot(page, name, full=False):
        if not SHOTS:
            return
        Path(SHOTS).mkdir(parents=True, exist_ok=True)
        theme = "dark" if page.dark else "light"
        page.wait_for_timeout(350)
        page.screenshot(path=f"{SHOTS}/{name}-{page.size}-{theme}-{browser.browser_type.name}.png", full_page=full)

    return shot


# -- things tests start from ------------------------------------------------------


WORDS = ("quick brown fox jumps over lazy dogs with vexed wizards about five long letters think "
         "happy young zebra June garden Dear Ella Sam Thank you").split()


@pytest.fixture
def give_hand(tmp_path):
    """``give_hand(page, name, words, to_check)`` puts a known handwriting in the page's account."""
    made = []

    def give(page, name="Known hand", words=WORDS, to_check=(), **info):
        made.append(name)
        data = pen.exported_hand(tmp_path / f"seed{len(made)}", name, words, to_check, **info)
        base = page.url.split("#")[0].rstrip("/")
        answer = page.request.post(
            f"{base}/api/hands/import", data=data,
            headers={"X-Studio": "1", "Origin": base, "Content-Type": "application/zip"},
        )
        assert answer.ok, answer.text()
        return answer.json()["id"]

    return give


@pytest.fixture
def write():
    """``write(page, text, pointer="pen")`` draws a word on the canvas with real-looking pointer events."""

    def write(page, text, pointer="pen", palm=False):
        paths = [[list(p) for p in path] for path in pen.strokes(text)]
        page.locator(".ink-canvas canvas").last.evaluate(_DRAW, [paths, pointer, palm])

    return write


# Pointer events as Safari and Chrome send them. A resting palm arrives as wide touches around the pen.
_DRAW = """(canvas, [paths, pointerType, palm]) => {
  const box = canvas.getBoundingClientRect();
  const top = (name) => parseFloat(canvas.parentElement.querySelector(name).style.top);
  const base = top(".baseline"), unit = base - top(".x-line");
  const widest = Math.max(...paths.flat().map((p) => p[0]));
  const scale = Math.min(unit, (box.width - 32) / widest);
  const fire = (type, x, y, more) => canvas.dispatchEvent(new PointerEvent(type, {
    bubbles: true, cancelable: true, pointerId: 7, isPrimary: true, clientX: box.left + x, clientY: box.top + y,
    pointerType, pressure: pointerType === "pen" ? 0.35 + 0.3 * Math.sin(x / 9) ** 2 : 0.5, ...more }));
  const touch = { pointerType: "touch", pointerId: 21, isPrimary: false, pressure: 0, width: 70, height: 80 };
  if (palm) fire("pointerdown", box.width - 30, box.height - 20, touch);
  for (const path of paths) {
    const at = path.map(([x, y]) => [16 + x * scale, base + y * scale]);
    fire("pointerdown", ...at[0]);
    at.slice(1).forEach((p, i) => {
      fire("pointermove", ...p);
      if (palm && i % 7 === 0) fire("pointermove", box.width - 34 + (i % 5), box.height - 22, touch);
    });
    fire("pointerup", ...at.at(-1));
  }
  if (palm) fire("pointerup", box.width - 30, box.height - 20, touch);
}"""


def finger_drag(page, x, y, dx, dy, steps=10):
    """A real touch drag, which the browser may also take as scrolling. Chromium only."""
    if page.context.browser.browser_type.name != "chromium":
        pytest.skip("Only Chromium can be sent real touch input.")
    cdp = page.context.new_cdp_session(page)
    cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x, "y": y}]})
    for i in range(1, steps + 1):
        point = {"x": x + dx * i / steps, "y": y + dy * i / steps}
        cdp.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [point]})
    cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})


def soon(page, check, seconds=10):
    """Wait for something the server does after the page has moved on, such as a save."""
    until = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < until, "it never happened"
        page.wait_for_timeout(50)


def no_sideways_scroll(page):
    extra = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
    assert extra <= 0, f"the page is {extra}px wider than the screen"


__all__ = ["PASSWORD", "WORDS", "expect", "finger_drag", "no_sideways_scroll"]
