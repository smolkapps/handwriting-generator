"""The browser files fit together and keep to the content security policy. No browser needed."""

from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path

import pytest
from PIL import Image

STATIC = Path(__file__).resolve().parents[1] / "handwriting_generator" / "studio" / "static"
SCRIPTS = sorted(STATIC.glob("js/**/*.js"))
STYLES = sorted(STATIC.glob("css/*.css"))
INDEX = (STATIC / "index.html").read_text(encoding="utf-8")
MANIFEST = json.loads((STATIC / "manifest.webmanifest").read_text(encoding="utf-8"))

IMPORT = re.compile(r'import\s+(?:([\w*\s{},]+?)\s+from\s+)?"([^"]+)"')
EXPORT = re.compile(r"^export\s+(?:async\s+)?(?:function|class|const|let)\s+(\w+)", re.M)


def name_of(path):
    return str(path.relative_to(STATIC))


def test_every_file_the_page_asks_for_exists():
    asked = re.findall(r'<(?:link|script)[^>]+(?:href|src)="([^"]+)"', INDEX)
    assert len(asked) >= 7
    for address in asked:
        assert "//" not in address and not address.startswith("/"), f"{address} must be relative to work under any path"
        assert (STATIC / address).is_file(), address


@pytest.mark.parametrize("script", SCRIPTS, ids=name_of)
def test_imports_resolve(script):
    source = script.read_text(encoding="utf-8")
    for names, address in IMPORT.findall(source):
        target = (script.parent / address).resolve()
        assert address.startswith("."), f"{address} isn't one of our files"
        assert target.is_file(), address
        offered = set(EXPORT.findall(target.read_text(encoding="utf-8")))
        wanted = {n.split(" as ")[0].strip() for n in names.strip("{} \n").split(",") if n.strip()}
        assert wanted <= offered, f"{address} doesn't export {wanted - offered}"
        for name in wanted:
            assert len(re.findall(rf"\b{name}\b", source)) > 1, f"{name} is imported and never used"


def test_every_script_is_used():
    seen, todo = set(), [STATIC / "js" / "main.js"]
    while todo:
        script = todo.pop()
        if script not in seen:
            seen.add(script)
            found = IMPORT.findall(script.read_text(encoding="utf-8"))
            todo += [(script.parent / address).resolve() for _, address in found]
    assert seen == set(SCRIPTS)


def test_a_slow_connection_fetches_every_script_at_once():
    """Found one import at a time, each layer of scripts costs another round trip before anything appears."""
    asked = re.findall(r'<link rel="modulepreload" href="([^"]+)">', INDEX)
    assert sorted(asked) == sorted(name_of(s) for s in SCRIPTS if s.name != "main.js")
    assert "Loading" in re.search(r"<main.*?</main>", INDEX).group(), "something must be on the screen before they arrive"


def test_the_page_knows_exactly_what_the_built_in_font_can_draw():
    """It promised "\u0110or\u0111e" in the built-in style, and the page said "ore"."""
    from handwriting_generator.compose import Scribe
    from handwriting_generator.learn import plain_text

    source = (STATIC / "js/handwriting.js").read_text(encoding="utf-8")
    pattern = "".join(re.findall(r'"([^"]*)"', re.search(r"const DRAWABLE = new RegExp\((.*?)\);", source, re.S).group(1)))
    promised, can_write = re.compile(json.loads(f'"{pattern}"')), Scribe(None).can_write
    typed = [chr(c) for c in range(33, 0x10000) if unicodedata.category(chr(c))[0] not in "CMZ"]
    wrong = [c for c in typed if bool(promised.match(c)) != all(map(can_write, plain_text(c)))]
    assert not wrong, "".join(wrong)


def test_the_page_has_nothing_inline():
    assert not re.search(r"<style|\sstyle=|\son\w+=|javascript:", INDEX)
    assert all("src=" in tag for tag in re.findall(r"<script[^>]*>", INDEX))


@pytest.mark.parametrize("script", SCRIPTS, ids=name_of)
def test_scripts_never_build_markup_or_code_from_text(script):
    source = script.read_text(encoding="utf-8")
    for risky in (r"innerHTML", r"outerHTML", r"insertAdjacentHTML", r"document\.write", r"\beval\(", r"new Function",
                  r'setAttribute\("style"', r"cssText", r"srcdoc", r"\bstyle: [\"`][\w-]+:"):
        assert not re.search(risky, source), risky
    elsewhere = set(re.findall(r"https?://[^\s\"'`]+", source)) - {"http://www.w3.org/2000/svg"}
    assert not elsewhere


@pytest.mark.parametrize("sheet", STYLES, ids=name_of)
def test_styles_load_nothing(sheet):
    assert not re.search(r"@import|url\(|@font-face", sheet.read_text(encoding="utf-8"))


@pytest.mark.parametrize("icon", MANIFEST["icons"], ids=lambda i: i["src"])
def test_manifest_icons(icon):
    with Image.open(STATIC / icon["src"]) as image:
        assert f"{image.width}x{image.height}" == icon["sizes"]
        assert image.format == "PNG" and image.mode == "RGB", "home screen icons must be opaque"
        if icon.get("purpose") == "maskable":  # Android may cut it down to the middle circle
            paper, middle = image.getpixel((0, 0)), image.width / 2
            grey = image.convert("L")
            ink = [(x, y) for x in range(0, image.width, 2) for y in range(0, image.height, 2)
                   if abs(grey.getpixel((x, y)) - sum(paper) / 3) > 60]
            assert ink and max((x - middle) ** 2 + (y - middle) ** 2 for x, y in ink) ** 0.5 <= 0.4 * image.width


def test_installs_to_a_home_screen():
    assert MANIFEST["display"] == "standalone" and MANIFEST["name"] and MANIFEST["short_name"]
    assert {i["sizes"] for i in MANIFEST["icons"]} == {"192x192", "512x512"}
    assert 'rel="apple-touch-icon" href="icons/apple-touch-icon.png" sizes="180x180"' in INDEX
    with Image.open(STATIC / "icons/apple-touch-icon.png") as image:
        assert image.size == (180, 180) and image.mode == "RGB"
    with Image.open(STATIC / "icons/favicon.ico") as image:
        assert {(16, 16), (32, 32)} <= set(image.info["sizes"])
    favicon = (STATIC / "icons/favicon.svg").read_text(encoding="utf-8")
    assert favicon.startswith("<svg") and "<style" not in favicon


def test_text_can_be_read_in_both_themes():
    base = (STATIC / "css/base.css").read_text(encoding="utf-8")
    light, dark = re.findall(r":root \{(.*?)\}", base, re.S)
    assert "prefers-color-scheme: dark" in base

    def colors(block):
        return dict(re.findall(r"--([\w-]+): (#[0-9a-f]{6})", block))

    def brightness(color):
        channels = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
        return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]

    def contrast(a, b):
        high, low = sorted((brightness(a), brightness(b)), reverse=True)
        return (high + 0.05) / (low + 0.05)

    for theme in (colors(light), {**colors(light), **colors(dark)}):
        for ground in ("bg", "surface"):
            for ink in ("text", "muted", "accent", "danger"):
                assert contrast(theme[ink], theme[ground]) >= 4.5, (ink, ground, theme)
            assert contrast(theme["control"], theme[ground]) >= 3, ("control", ground, theme)
        assert contrast(theme["on-accent"], theme["accent"]) >= 4.5
        assert contrast(theme["accent"], theme["accent-tint"]) >= 4.5
        assert contrast(theme["text"], theme["accent-tint"]) >= 4.5


@pytest.mark.parametrize("script", SCRIPTS, ids=name_of)
def test_copy_stays_plain(script):
    source = script.read_text(encoding="utf-8")
    assert "\u2014" not in source, "no em dashes"
    assert not re.search(r"[a-z]!([\"`<])", source), "no exclamation marks"
    assert not re.search(r"\b(simply|just|easily|seamless\w*|powerful)\b[^\n]*[\"`]", re.sub(r"//.*|/\*.*?\*/", "", source))
