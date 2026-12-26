"""A localized public page leads into a usable Studio and preserves the writing draft."""
import json
from pathlib import Path

import pytest

from .conftest import ROOT, expect, no_sideways_scroll


CATALOGS = ROOT / "handwriting_generator/studio/static/locales"
CANARIES = ["en-US", "de-DE", "zh-Hant", "ar", "he", "my"]


@pytest.mark.parametrize("code", CANARIES)
@pytest.mark.parametrize("size", ["laptop", "phone"])
def test_localized_landing_to_pdf(open_page, studio_url, shot, code, size):
    catalog = json.loads((CATALOGS / f"{code}.json").read_text(encoding="utf-8"))
    messages = catalog["messages"]
    page = open_page(f"{studio_url}/{code}/", size, dark=code == "my")
    expected_direction = "rtl" if code in {"ar", "he"} else "ltr"
    expect(page.locator("html")).to_have_attribute("dir", expected_direction)
    expect(page.get_by_role("heading", level=1)).to_have_text(catalog["site"]["landing"]["title"])
    no_sideways_scroll(page)
    shot(page, f"landing-{code}")
    page.get_by_role("link", name=catalog["site"]["open_studio"], exact=True).click()
    page.goto(f"{studio_url}/#/write")  # the explicit locale survived navigation without a query parameter
    expect(page.locator("html")).to_have_attribute("lang", code)
    expect(page.locator("html")).to_have_attribute("dir", expected_direction)
    area = page.get_by_label(messages["Text"], exact=True)
    area.fill("A note for Sam")
    expect(page.locator(".page-stage img")).to_be_visible()
    no_sideways_scroll(page)
    shot(page, f"studio-{code}")
    with page.expect_download() as downloaded:
        page.get_by_role("button", name=messages["Download PDF"], exact=True).click()
    assert Path(downloaded.value.path()).read_bytes().startswith(b"%PDF-")
    assert downloaded.value.suggested_filename == "A note for Sam.pdf"

    if code != "en-US":
        page.locator("#header .language summary").click()
        page.locator("#header .language a[lang='en-US']").click()
        expect(page.locator("html")).to_have_attribute("lang", "en-US")
        expect(page.get_by_label("Text", exact=True)).to_have_value("A note for Sam")
