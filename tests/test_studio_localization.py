"""Public URLs have reciprocal metadata and changing UI language preserves the Studio URL."""
import xml.etree.ElementTree as ET

from handwriting_generator.studio.site import DEFAULT, LANGUAGES, PAGES, catalog, page_path

from .studio_support import HOME, browser, make_studio


XML = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9", "xhtml": "http://www.w3.org/1999/xhtml"}


def test_public_routes_are_reciprocal_and_machine_readable(tmp_path):
    client = browser(make_studio(tmp_path))
    sitemap = ET.fromstring(client.get("/sitemap.xml").content)
    urls = {item.findtext("s:loc", namespaces=XML): item for item in sitemap}
    index = client.get("/index.json").json()
    assert set(index["pages"]) == set(LANGUAGES)
    assert len(urls) == len(LANGUAGES) * len(PAGES)
    for code, lang in LANGUAGES.items():
        for page in PAGES:
            path = page_path(code, page)
            url = HOME + path
            response = client.get(path)
            assert response.status_code == 200
            assert response.headers["content-language"] == code
            assert f'<html lang="{code}" dir="{lang["dir"]}">' in response.text
            assert f'<link rel="canonical" href="{url}">' in response.text
            alternatives = {k: HOME + page_path(k, page) for k in LANGUAGES}
            alternatives["x-default"] = HOME + page_path(DEFAULT, page)
            assert {link.attrib["hreflang"]: link.attrib["href"]
                    for link in urls[url].findall("xhtml:link", XML)} == alternatives
            for language, href in alternatives.items():
                assert f'hreflang="{language}" href="{href}"' in response.text
            mirror = client.get(path + "index.json").json()
            assert mirror["url"] == url and mirror["locale"] == code
            assert mirror["paragraphs"] and mirror["policy_revision"] in response.text
            assert index["pages"][code][page] == url + "index.json"
    assert "Sitemap: " + HOME + "/sitemap.xml" in client.get("/robots.txt").text
    assert "/my/support/index.json" in client.get("/llms.txt").text
    assert client.get("/xx/support/").status_code == 404


def test_studio_uses_explicit_locale_then_cookie_then_browser(tmp_path):
    client = browser(make_studio(tmp_path), accept_language="fr;q=.3, zh-TW;q=.9, en;q=0")
    taiwan = client.get("/")
    assert '<html lang="zh-Hant" dir="ltr">' in taiwan.text
    assert f'<p class="loading muted">{catalog("zh-Hant")["shell"]["loading"]}</p>' in taiwan.text
    assert 'rel="manifest" href="zh-Hant/manifest.webmanifest"' in taiwan.text
    manifest = client.get("/zh-Hant/manifest.webmanifest").json()
    assert manifest["lang"] == "zh-Hant" and manifest["start_url"] == "/?lang=zh-Hant"
    assert client.get("/", headers={"If-None-Match": taiwan.headers["etag"]}).status_code == 304
    hebrew = client.get("/?lang=iw-IL", headers={"If-None-Match": taiwan.headers["etag"]})
    assert hebrew.status_code == 200 and '<html lang="he" dir="rtl">' in hebrew.text
    assert "handwriting_language=he" in hebrew.headers["set-cookie"]
    assert client.get("/?lang=invalid").headers["content-language"] == "he"
    assert client.get("/ar/privacy/").headers["content-language"] == "ar"
    assert client.get("/").headers["content-language"] == "he"
    assert client.get("/locales/index.json").json()["default"] == DEFAULT


def test_unconfigured_origin_is_not_advertised_as_public(tmp_path):
    client = browser(make_studio(tmp_path, mode="local"))
    response = client.get("/en-US/")
    assert response.status_code == 200
    assert '<meta name="robots" content="noindex">' in response.text
    assert f'href="{HOME}/en-US/"' not in response.text
    assert client.get("/sitemap.xml").status_code == 404
