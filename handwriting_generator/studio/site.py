"""Localized public pages and Studio shell. No account data enters these pages."""
from hashlib import sha256
from functools import lru_cache, partial
from html import escape
from pathlib import Path
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET
import json

from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, PlainTextResponse, Response
from starlette.routing import Route

STATIC = Path(__file__).with_name("static")
CATALOGS = STATIC / "locales"
REGISTRY = json.loads((CATALOGS / "index.json").read_text(encoding="utf-8"))
DEFAULT = REGISTRY["default"]
LANGUAGES = REGISTRY["languages"]
CODES = {code.lower(): code for code in LANGUAGES}
PAGES = ("landing", "support", "privacy")
LOCALE_COOKIE = "handwriting_language"


@lru_cache(maxsize=len(LANGUAGES))
def catalog(code):
    return json.loads((CATALOGS / f"{code}.json").read_text(encoding="utf-8"))


def match_locale(value):
    if not value:
        return None
    tag = value.lower()
    if tag in CODES:
        return CODES[tag]
    base, _, extension = tag.partition("-")
    if base == "zh":
        return "zh-Hant" if extension.split("-")[0] in ("hant", "tw", "hk", "mo") else "zh-Hans"
    if base == "iw":
        return "he"
    return next((code for code in LANGUAGES if code.lower().split("-")[0] == base), None)


def studio_locale(request):
    saved = match_locale(request.query_params.get("lang")) or match_locale(request.cookies.get(LOCALE_COOKIE))
    if saved:
        return saved
    weighted = []
    for preference in request.headers.get("accept-language", "").split(","):
        tag, _, weight = preference.partition(";")
        try:
            quality = float(weight.strip().removeprefix("q=")) if weight else 1
        except ValueError:
            continue
        if 0 < quality <= 1:
            weighted.append((quality, tag.strip()))
    return next((code for _, tag in sorted(weighted, key=lambda p: -p[0]) if (code := match_locale(tag))), DEFAULT)


async def studio_shell(request, template):
    code = studio_locale(request)
    start = catalog(code)["shell"]
    html = template.read_text(encoding="utf-8")
    for name, value in {**start, "lang": code, "dir": LANGUAGES[code]["dir"]}.items():
        html = html.replace("{{" + name + "}}", escape(value))
    html = html.replace('href="manifest.webmanifest"', f'href="{code}/manifest.webmanifest"', 1)
    tag = f'"{sha256(html.encode()).hexdigest()}"'
    headers = {"Content-Language": code, "Vary": "Accept-Language, Cookie", "ETag": tag}
    seen = request.headers.get("if-none-match", "").split(",")
    response = (Response(status_code=304, headers=headers) if any(etag.strip().removeprefix("W/") in (tag, "*") for etag in seen)
                else HTMLResponse(html, headers=headers))
    if match_locale(request.query_params.get("lang")):
        response.set_cookie(LOCALE_COOKIE, code, max_age=31536000, httponly=True,
                            secure=request.url.scheme == "https", samesite="lax")
    return response


def page_path(code, page):
    return f"/{code}/" if page == "landing" else f"/{code}/{page}/"


def alternatives(page):
    return [(code, page_path(code, page)) for code in LANGUAGES] + [("x-default", page_path(DEFAULT, page))]


def language_menu(code, page, label):
    links = "".join(
        f'<li><a href="{page_path(other, page)}" lang="{other}" dir="{data["dir"]}"'
        + (' aria-current="page"' if other == code else '')
        + f'>{escape(data["name"])}</a></li>'
        for other, data in LANGUAGES.items()
    )
    return (f'<details class="language"><summary><span aria-hidden="true">🌐</span> {escape(label)}</summary>'
            f'<ul>{links}</ul></details>')


def render_page(code, page, origin):
    data = catalog(code)
    site, content = data["site"], data["site"][page]
    title, desc = escape(content["title"]), escape(content["description"])
    lang = LANGUAGES[code]
    canonical = escape(origin + page_path(code, page))
    alternates = "".join(f'<link rel="alternate" hreflang="{other}" href="{escape(origin + path)}">\n'
                         for other, path in alternatives(page))
    nav = "".join(f'<a href="{page_path(code, other)}"'
                  + (' aria-current="page"' if other == page else '')
                  + f'>{escape(site[other]["nav"])}</a>' for other in PAGES)
    body = "".join(f"<p>{escape(paragraph)}</p>" for paragraph in content["paragraphs"])
    if page == "privacy" and code != DEFAULT:
        body = (f'<aside class="policy-note">{escape(site["governing"])} '
                f'<a href="{page_path(DEFAULT, page)}" lang="en-US">English</a></aside>{body}')
    action = ""
    if page == "landing":
        action = f'<a class="btn primary" href="/?lang={code}">{escape(site["open_studio"])}</a>'
    if page == "support":
        action = (f'<a href="https://github.com/smolkapps/handwriting-generator/issues">'
                  f'{escape(site["support_link"])}</a>')
    robots = "index,follow" if origin else "noindex"
    return f'''<!doctype html>
<html lang="{code}" dir="{lang['dir']}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>{title}</title>
<meta name="description" content="{desc}">
<meta name="robots" content="{robots}">
<meta name="color-scheme" content="light dark">
<meta name="theme-color" content="#fafafb" media="(prefers-color-scheme: light)">
<meta name="theme-color" content="#141518" media="(prefers-color-scheme: dark)">
<meta name="policy_revision" content="{data['policy_revision']}">
<meta property="og:type" content="website">
<meta property="og:title" content="{title}">
<meta property="og:description" content="{desc}">
<meta property="og:url" content="{canonical}">
<meta property="og:image" content="{escape(origin)}/icons/icon-512.png">
<meta name="twitter:card" content="summary">
<meta name="twitter:title" content="{title}">
<meta name="twitter:description" content="{desc}">
<meta name="twitter:image" content="{escape(origin)}/icons/icon-512.png">
<link rel="canonical" href="{canonical}">
{alternates}<link rel="alternate" type="application/json" href="{page_path(code, page)}index.json">
<link rel="icon" href="/icons/favicon.ico" sizes="48x48">
<link rel="icon" href="/icons/favicon.svg" type="image/svg+xml" sizes="any">
<link rel="apple-touch-icon" href="/icons/apple-touch-icon.png" sizes="180x180">
<link rel="manifest" href="/{code}/manifest.webmanifest">
<link rel="stylesheet" href="/css/base.css">
<link rel="stylesheet" href="/css/site.css">
</head>
<body class="public-site">
<a class="skip-link" href="#main">{escape(data['shell']['skip'])}</a>
<header id="header"><nav aria-label="{escape(site['nav_label'])}">{nav}</nav>{language_menu(code, page, site['language'])}</header>
<main id="main" class="page narrow"><h1>{title}</h1>{body}{action}</main>
</body></html>'''


def sitemap(origin):
    root = ET.Element("urlset", {"xmlns": "http://www.sitemaps.org/schemas/sitemap/0.9",
                               "xmlns:xhtml": "http://www.w3.org/1999/xhtml"})
    for page in PAGES:
        for code in LANGUAGES:
            item = ET.SubElement(root, "url")
            ET.SubElement(item, "loc").text = origin + page_path(code, page)
            for other, uri in alternatives(page):
                ET.SubElement(item, "xhtml:link", rel="alternate", hreflang=other, href=origin + uri)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def public_routes(origin):
    parts = urlsplit(origin or "")
    # Only the configured, credential-free origin belongs in public metadata.
    base = (origin or "").rstrip("/") if parts.scheme in ("http", "https") and parts.hostname and not (
        parts.username is not None or parts.password is not None or parts.query or parts.fragment or parts.path.strip("/")
    ) else ""

    async def page(request, code, name):
        headers = {"Content-Language": code}
        if request.url.path.endswith(".json"):
            data = catalog(code)
            return JSONResponse({"locale": code, "direction": LANGUAGES[code]["dir"],
                                 "url": base + page_path(code, name), "policy_revision": data["policy_revision"],
                                 **data["site"][name]}, headers=headers)
        return HTMLResponse(render_page(code, name, base), headers=headers)

    async def manifest(_request, code):
        data = json.loads((STATIC / "manifest.webmanifest").read_text(encoding="utf-8"))
        copy = catalog(code)["shell"]
        data.update(name=copy["title"], short_name=copy["title"], description=copy["description"],
                    lang=code, dir=LANGUAGES[code]["dir"], id="/", scope="/", start_url=f"/?lang={code}")
        for icon in data["icons"]:
            icon["src"] = "/" + icon["src"]
        return JSONResponse(data, media_type="application/manifest+json", headers={"Content-Language": code})

    async def listing(_request):
        return JSONResponse({"default": DEFAULT, "pages": {
            code: {name: base + page_path(code, name) + "index.json" for name in PAGES} for code in LANGUAGES
        }})

    async def xml(_request):
        return Response(sitemap(base), media_type="application/xml") if base else PlainTextResponse("Not found", 404)

    async def robots(_request):
        text = f"Allow: /\nDisallow: /api/\nSitemap: {base}/sitemap.xml" if base else "Disallow: /"
        return PlainTextResponse(f"User-agent: *\n{text}\n")

    async def llms(request):
        site = catalog(DEFAULT)["site"]
        lines = [f"# {site['landing']['title']}", "", f"> {site['landing']['description']}", "",
                 f"- [JSON index]({base}/index.json)", f"- [Full text]({base}/llms-full.txt)"]
        full = request.url.path.endswith("-full.txt")
        for code, lang in LANGUAGES.items():
            lines.extend(("", f"## {lang['name']} ({code})", ""))
            for name in PAGES:
                doc = catalog(code)["site"][name]
                url = base + page_path(code, name)
                lines.append(f"- [{doc['title']}]({url}) · [JSON]({url}index.json)")
                if full:
                    lines.extend(("", *doc["paragraphs"], ""))
        return PlainTextResponse("\n".join(lines) + "\n")

    # Exact locale routes avoid intercepting Studio assets or API paths.
    return [Route("/index.json", listing), Route("/robots.txt", robots), Route("/sitemap.xml", xml),
            Route("/llms.txt", llms), Route("/llms-full.txt", llms),
            *[Route(f"/{code}/manifest.webmanifest", partial(manifest, code=code)) for code in LANGUAGES],
            *[Route(page_path(code, name) + suffix, partial(page, code=code, name=name))
              for code in LANGUAGES for name in PAGES for suffix in ("", "index.json")]]
