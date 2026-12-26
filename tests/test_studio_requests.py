"""What the studio accepts, how much of it, and what it says about everything else."""

from __future__ import annotations

import asyncio
import io
import json
import os
import time
import zipfile

import pytest
from PIL import Image

from handwriting_generator.hand import Limits
from handwriting_generator.studio import api, app as studio_app, jobs
from handwriting_generator.studio.photos import KEEP_SECONDS

from .studio_support import HOME, NOBODYS, PHOTO_SAYS, WRITE, Person, browser, make_studio, photo_bytes, strokes

PNG = {"Content-Type": "image/png"}


@pytest.fixture
def studio(tmp_path):
    return make_studio(tmp_path)


@pytest.fixture
def ann(studio):
    return Person(studio, "ann@example.com")


def error(answer):
    return answer.status_code, answer.json()["error"]["code"]


# -- body sizes ----------------------------------------------------------------


def raw_request(person, path, headers, chunks):
    """Speak ASGI directly, because a well-behaved client won't lie about its length.

    Returns the status and how many chunks were taken before the answer.
    """
    taken, sent = [], []

    async def receive():
        if len(taken) == len(chunks):
            return {"type": "http.request", "body": b"", "more_body": False}
        taken.append(1)
        return {"type": "http.request", "body": chunks[len(taken) - 1], "more_body": True}

    async def send(message):
        sent.append(message)

    cookie = f"__Host-studio={person.web.cookies['__Host-studio']}"
    everything = {"host": "hand.test", "origin": HOME, "x-studio": "1", "cookie": cookie, **headers}
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST", "scheme": "https",
        "path": path, "raw_path": path.encode(), "query_string": b"", "root_path": "",
        "headers": [(k.encode(), v.encode()) for k, v in everything.items()],
        "client": ("203.0.113.7", 1), "server": ("hand.test", 443),
    }
    asyncio.run(person.studio.app(scope, receive, send))
    return sent[0]["status"], len(taken)


@pytest.mark.parametrize("path,kind,cap", [
    ("/api/photos", "image/jpeg", studio_app.IMAGE_BYTES),
    ("/api/hands", "application/json", studio_app.JSON_BYTES),
    ("/api/hands/import", "application/zip", studio_app.ARCHIVE_BYTES),
])
@pytest.mark.parametrize("length", [{}, {"content-length": "10"}, {"content-length": "nonsense"}])
def test_oversized_bodies_stop_at_the_cap(ann, path, kind, cap, length):
    """With no Content-Length or a false one, reading still stops at the first byte over."""
    megabyte = bytes(1 << 20)
    status, taken = raw_request(ann, path, {"content-type": kind, **length}, [megabyte] * 200)
    assert status == 413
    assert taken == (cap >> 20) + 1


def test_an_honest_oversized_body_is_refused_unread(ann):
    headers = {"content-type": "image/jpeg", "content-length": str(studio_app.IMAGE_BYTES + 1)}
    assert raw_request(ann, "/api/photos", headers, [b"x"]) == (413, 0)


def test_strangers_cannot_make_us_read_much(studio, ann):
    big = {"email": "a@b.co", "password": "x" * 20_000}
    assert error(browser(studio).post("/api/session", json=big)) == (413, "too_large")
    # Everywhere else they are turned away before any of the body is read.
    ann.web.cookies.clear()
    ann.web.cookies.set("__Host-studio", "nothing")
    for path, kind in (("/api/photos", "image/jpeg"), ("/api/hands", "application/json")):
        assert raw_request(ann, path, {"content-type": kind}, [bytes(1 << 20)] * 5) == (401, 0)


# -- content -------------------------------------------------------------------


@pytest.mark.parametrize("path,kind", [
    ("/api/hands", "text/plain"), ("/api/hands", ""), ("/api/hands", "application/x-www-form-urlencoded"),
    ("/api/photos", "text/html"), ("/api/photos", "multipart/form-data; boundary=x"), ("/api/photos", "application/json"),
    ("/api/hands/import", "image/png"),
])
def test_content_types_are_strict(ann, path, kind):
    answer = ann.web.post(path, content=b'{"name": "x"}', headers={"Content-Type": kind})
    assert error(answer) == (415, "wrong_type")


@pytest.mark.parametrize("kind", ["application/octet-stream", ""])
def test_photos_of_a_type_the_browser_does_not_know_still_work(ann, kind):
    assert ann.web.post("/api/photos", content=photo_bytes(), headers={"Content-Type": kind}).status_code == 200


@pytest.mark.parametrize("body", [
    b"", b"{", b"[]", b"null", b'"x"', b'{"name": NaN}', b"[" * 100_000, b"\xff\xfe", b'{"a": ' + b"9" * 5000 + b"}",
], ids=lambda b: repr(b[:12]))
def test_broken_json_is_explained(ann, body):
    answer = ann.web.post("/api/hands", content=body, headers={"Content-Type": "application/json"})
    assert error(answer) == (400, "invalid")


def word(**changes):
    return {"words": [{**strokes("brown")["words"][0], **changes}]}


POINT = [1, 1, 0, 0.5]


@pytest.mark.parametrize("path,body", [
    ("/api/hands", {}), ("/api/hands", {"name": 7}), ("/api/hands", {"name": ""}), ("/api/hands", {"name": "x" * 81}),
    ("/api/hands", {"name": "x", "side": "middle"}), ("/api/hands", {"name": "\ud800"}),
    ("strokes", {}), ("strokes", {"words": []}), ("strokes", {"words": "x"}), ("strokes", {"words": [1]}),
    ("strokes", strokes(*["a"] * 21)),
    ("strokes", word(text="two words")), ("strokes", word(text="")), ("strokes", word(text="x" * 41)),
    ("strokes", word(baseline="1")), ("strokes", word(baseline=None)), ("strokes", word(baseline=True)),
    ("strokes", word(x_height=0)), ("strokes", word(pen=-1)), ("strokes", word(pen=1e9)),
    ("strokes", word(strokes={})), ("strokes", word(strokes=[1])), ("strokes", word(strokes=[[POINT]] * 401)),
    ("strokes", word(strokes=[[POINT] * 3001] * 2)), ("strokes", word(strokes=[[[1, 1]]])),
    ("strokes", word(strokes=[[[1, 1, 0, 2]]])), ("strokes", word(strokes=[[[1e300, 1, 0, 1]]])),
    ("strokes", word(strokes=[[[1, "1", 0, 1]]])),
    ("learn", {"photo": 1, "text": "x"}), ("learn", {"photo": NOBODYS["photo"]}),
    ("learn", {"photo": NOBODYS["photo"], "sheet": 1}),
    ("learn", {"photo": NOBODYS["photo"], "text": "x", "turn": 45}),
    ("learn", {"photo": NOBODYS["photo"], "text": "x", "crop": [0, 0, 1]}),
    ("learn", {"photo": NOBODYS["photo"], "text": "x", "crop": [0.5, 0, 0.2, 1]}),
    ("learn", {"photo": NOBODYS["photo"], "text": "x", "crop": [0, 0, 1, 7]}),
    ("/api/render", {}), ("/api/render", {"text": 1}), ("/api/render", {"text": "x" * (api.TEXT_CHARS + 1)}),
    ("/api/render", {"text": "x", "size": "big"}), ("/api/render", {"text": "x", "size": 99}),
    ("/api/render", {"text": "x", "page": "billboard"}), ("/api/render", {"text": "x", "page": 1}),
    ("/api/render", {"text": "x", "ink": "red; x"}), ("/api/render", {"text": "x", "seed": 1.5}),
    ("/api/render", {"text": "x", "seed": -1}), ("/api/render", {"text": "x", "transparent": "yes"}),
    ("/api/render", {"text": "x", "page_index": 40}), ("/api/render", {"text": "x", "hand": 5}),
    ("/api/export", {"text": "x"}), ("/api/export", {"text": "x", "format": "exe"}),
    ("word", {}), ("word", {"status": "review"}), ("word", {"cuts": "x"}), ("word", {"cuts": [0, None]}),
    ("word", {"cuts": [0.0] * 42}), ("word", {"cuts": [5, 1]}), ("word", {"text": " "}),
], ids=lambda v: str(v)[:60])
def test_every_wrong_field_is_a_helpful_400(ann, path, body):
    before = ann.files()
    hand = f"/api/hands/{ann.ids['hand']}"
    if path == "word":
        answer = ann.web.request("PATCH", f"{hand}/words/{ann.ids['word']}", json=body)
    else:
        content = json.dumps(body).encode()  # plain json, so a lone surrogate gets through
        url = path if path.startswith("/") else f"{hand}/{path}"
        answer = ann.web.post(url, content=content, headers={"Content-Type": "application/json"})
    assert error(answer) == (400, "invalid"), answer.text
    assert len(answer.json()["error"]["message"]) > 10
    assert ann.files() == before


def test_infinity_is_not_a_number(ann):
    body = b'{"text": "x", "size": 1e999}'
    answer = ann.web.post("/api/render", content=body, headers={"Content-Type": "application/json"})
    assert error(answer) == (400, "invalid")
    body = b'{"text": "x", "seed": 1e999}'
    answer = ann.web.post("/api/render", content=body, headers={"Content-Type": "application/json"})
    assert error(answer) == (400, "invalid")


def test_strokes_spread_far_past_their_size_are_refused():
    """A word whose ink spans thousands of its own x-heights is not handwriting.

    Drawn, it makes the engine resample to an enormous view and spend tens of
    seconds on a tiny request, so it is turned away during field checks instead.
    """
    far = {"text": "ab", "baseline": 0.0, "x_height": 2.0, "pen": 0.1,
           "strokes": [[[-20000.0, -20000.0, 0.0, 0.5], [20000.0, 20000.0, 1.0, 0.5]]]}
    with pytest.raises(api.HandwritingError):
        api._stroke_word(far)
    # A real long word at a normal size is still fine: ratio well under the cap.
    ok = {"text": "ab", "baseline": 200.0, "x_height": 64.0, "pen": 6.0,
          "strokes": [[[0.0, 200.0, 0.0, 0.5], [1500.0, 200.0, 1.0, 0.5]]]}
    assert api._stroke_word(ok)["x_height"] == 64.0


def test_a_sprawling_stroke_word_is_a_fast_400_not_a_slow_worker(ann):
    """The refusal happens in validation, so it never reaches a worker."""
    body = word(x_height=2, strokes=[[[-20000, -20000, 0, 0.5], [20000, 20000, 1, 0.5]]])
    began = time.monotonic()
    answer = ann.web.post(f"/api/hands/{ann.ids['hand']}/strokes", json=body)
    assert error(answer) == (400, "invalid")
    assert time.monotonic() - began < 5, "a validation refusal must not run the engine"


@pytest.mark.parametrize("query", [
    "words?limit=0", "words?limit=x", "words?offset=-1", "words?status=bad", "words?letter=ab",
    "prompts?count=999", "prompts?max_letters=1.5", "specimen.png", "specimen.png?text=Hi&height=9999",
    "specimen.png?text=Hi&ink=url(x)", "specimen.png?text=%00",
])
def test_wrong_queries_are_explained(ann, query):
    assert error(ann.web.get(f"/api/hands/{ann.ids['hand']}/{query}")) == (400, "invalid")


def test_unknown_fields_are_ignored(ann):
    assert ann.web.post("/api/hands", json={"name": "New", "colour": "red"}).status_code == 201


def test_forty_pages_is_the_most(ann):
    per_page = 30  # lines of natural size on US Letter
    text = "a\n" * (per_page * jobs.MAX_PAGES)
    assert ann.web.post("/api/render", json={"text": text[:-1]}).headers["x-page-count"] == "40"
    for path in ("/api/render", "/api/export"):
        answer = ann.web.post(path, json={"text": text + "more", "format": "png"})
        assert error(answer) == (409, "limit") and "40 pages" in answer.text


# -- photos --------------------------------------------------------------------


def test_image_bombs_are_refused_before_decoding(ann):
    buf = io.BytesIO()
    Image.new("1", (30_000, 30_000)).save(buf, "PNG")
    assert buf.tell() < 1 << 20
    began = time.monotonic()
    answer = ann.web.post("/api/photos", content=buf.getvalue(), headers=PNG)
    assert error(answer) == (422, "unreadable_image")
    assert time.monotonic() - began < 3


def test_a_zip_bomb_is_refused(ann):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("hand.json", b"0" * (60 << 20))
    answer = ann.web.post("/api/hands/import", content=buf.getvalue(), headers={"Content-Type": "application/zip"})
    assert error(answer) == (409, "limit")
    assert len(ann.web.get("/api/hands").json()["hands"]) == 1


def photos_in(person):
    return sorted(p.name for p in (person.root / "photos").iterdir())


def test_a_photo_is_deleted_once_it_has_been_learned_from(ann):
    assert len(photos_in(ann)) == 2  # the original and its preview
    learned = ann.web.post(f"/api/hands/{ann.ids['hand']}/learn", json={"photo": ann.ids["photo"], "text": PHOTO_SAYS})
    assert learned.json()["added"]
    assert photos_in(ann) == []


def test_a_photo_stays_while_there_is_something_to_correct(ann, monkeypatch):
    monkeypatch.setattr(jobs, "learn_photo", learned_nothing)
    ann.web.post(f"/api/hands/{ann.ids['hand']}/learn", json={"photo": ann.ids["photo"], "text": "wrong"})
    assert len(photos_in(ann)) == 2


def learned_nothing(*_):
    return {"added": [], "skipped": [{"text": "wrong", "reason": "No match."}], "hand": {}}


def test_photos_last_an_hour_whether_or_not_the_sweep_has_run(studio, ann):
    url = f"/api/photos/{ann.ids['photo']}/preview.jpg"
    assert ann.web.get(url).headers["content-type"] == "image/jpeg"
    old = time.time() - KEEP_SECONDS - 5
    for name in photos_in(ann):
        os.utime(ann.root / "photos" / name, (old, old))
    assert error(ann.web.get(url)) == (404, "not_found")
    studio.sweep()
    assert photos_in(ann) == []


def test_an_eleventh_photo_replaces_the_oldest(ann):
    for age, name in enumerate(photos_in(ann)):
        os.utime(ann.root / "photos" / name, (time.time() - 60 - age,) * 2)
    for _ in range(10):
        assert ann.web.post("/api/photos", content=photo_bytes(), headers=PNG).status_code == 200
    assert len(photos_in(ann)) == 20
    assert ann.ids["photo"] not in photos_in(ann)


def test_stored_files_are_private_to_the_service(ann):
    for p in (ann.root / "photos").iterdir():
        assert p.stat().st_mode & 0o077 == 0
    assert (ann.studio.config.data / "studio.sqlite3").stat().st_mode & 0o077 == 0


# -- limits --------------------------------------------------------------------


def test_storage_is_limited_and_reported(tmp_path):
    ann = Person(make_studio(tmp_path, limits=Limits(total_bytes=25_000)), "ann@example.com")
    limits = ann.web.get("/api/me").json()["limits"]
    assert limits["storage_bytes"] == 25_000 and 0 < limits["storage_used"] < 25_000
    answers = [ann.web.post("/api/hands/diary/strokes", json=strokes("brown")) for _ in range(20)]
    assert error(answers[-1]) == (409, "limit")


@pytest.mark.parametrize("rate,path,body", [
    (studio_app.RENDERING, "/api/render", WRITE), (studio_app.LEARNING, "/api/hands/diary/strokes", {"words": []}),
    (studio_app.LINKING, "/api/link", {}),
])
def test_rates_are_per_account_and_recover(studio, ann, rate, path, body):
    eve = Person(studio, "eve@example.com")
    _, burst, seconds = rate
    studio.clock.now += 1000  # refill whatever setting up used
    for _ in range(burst):
        studio.buckets.require(rate[0], ann.id, burst, seconds)
    refused = ann.web.post(path, json=body)
    assert error(refused) == (429, "slow_down")
    wait = int(refused.headers["retry-after"])
    assert 1 <= wait <= seconds / burst + 1
    assert eve.web.post(path, json=body).status_code != 429
    studio.clock.now += wait
    assert ann.web.post(path, json=body).status_code != 429


# -- responses -----------------------------------------------------------------


def test_every_response_carries_the_security_headers(studio, ann):
    for path in ("/", "/api/me", "/api/nothing", "/nothing", "/link/x", "/link.js"):
        headers = ann.web.get(path).headers
        policy = dict(p.strip().split(" ", 1) for p in headers["content-security-policy"].split(";"))
        assert policy == {
            "default-src": "'none'", "script-src": "'self'", "style-src": "'self'", "connect-src": "'self'",
            "manifest-src": "'self'", "font-src": "'self'", "img-src": "'self' blob: data:",
            "base-uri": "'none'", "form-action": "'self'", "frame-ancestors": "'none'",
        }, path
        assert headers["x-content-type-options"] == "nosniff"
        assert headers["referrer-policy"] == ("same-origin" if path == "/link/x" else "no-referrer")
        assert headers["cross-origin-opener-policy"] == headers["cross-origin-resource-policy"] == "same-origin"
        assert "camera=()" in headers["permissions-policy"]
        assert headers["strict-transport-security"].startswith("max-age=")
    assert ann.web.get("/api/hands").headers["cache-control"] == "private, no-store"


def test_hsts_only_over_https(tmp_path):
    plain = make_studio(tmp_path, origin=None)
    web = browser(plain, base="http://127.0.0.1:8765")
    assert "strict-transport-security" not in web.get("/").headers


def test_images_cache_only_when_they_cannot_change(ann):
    hand = f"/api/hands/{ann.ids['hand']}"
    revision = ann.web.get(hand).json()["revision"]
    ink = f"{hand}/words/{ann.ids['word']}/ink.png"
    letter = f"{hand}/words/{ann.ids['word']}/letter/0.png"
    forever = "private, max-age=31536000, immutable"
    assert ann.web.get(ink).headers["cache-control"] == forever
    assert ann.web.get(f"{letter}?v={revision}").headers["cache-control"] == forever
    for stale in (letter, f"{letter}?v={revision - 1}"):
        assert ann.web.get(stale).headers["cache-control"] == "private, no-store"
    image = Image.open(io.BytesIO(ann.web.get(ink).content)).convert("RGBA")
    assert image.getextrema()[:3] == ((0, 0),) * 3 and image.getextrema()[3] == (0, 255), "black on transparent"


def test_unknown_addresses_and_methods(ann):
    assert error(ann.web.get("/api/nothing")) == (404, "not_found")
    assert ann.web.get("/api/hands/").status_code == 404, "no redirect built from the Host header"
    assert error(ann.web.put("/api/hands", json={})) == (405, "not_allowed")


def test_proxy_headers_count_only_from_the_named_proxy(tmp_path):
    from ipaddress import ip_network

    studio = make_studio(tmp_path, origin=None, proxies=(ip_network("10.0.0.0/24"),))

    def seen_as(peer, **headers):
        seen = []
        studio.buckets.require = lambda name, key, *_: seen.append(key)
        web = browser(studio, ip=peer, base="http://hand.test", **headers)
        answer = web.post("/api/session", json={"email": "a@b.co", "password": "whatever it is"})
        return seen[0], "strict-transport-security" in answer.headers

    https = {"X_Forwarded_Proto": "https", "Sec_Fetch_Site": "same-origin"}
    assert seen_as("203.0.113.5", X_Forwarded_For="1.1.1.1", **https) == ("203.0.113.5", False)
    assert seen_as("10.0.0.1", X_Forwarded_For="203.0.113.5", **https) == ("203.0.113.5", True)
    # A visitor can put anything in front of what the proxy appends.
    assert seen_as("10.0.0.1", X_Forwarded_For="1.1.1.1, 203.0.113.5, 10.0.0.9", **https)[0] == "203.0.113.5"
    assert seen_as("10.0.0.1", X_Forwarded_For="junk", **https)[0] == "10.0.0.1"


def test_the_app_runs_without_its_web_pages(tmp_path, monkeypatch):
    monkeypatch.setattr(studio_app, "STATIC", tmp_path / "nothing")
    web = browser(make_studio(tmp_path))
    assert web.get("/").status_code == 200 and "web pages aren't installed" in web.get("/").text
    assert web.get("/js/main.js").status_code == 404


def test_web_pages_are_revalidated_not_refetched(tmp_path, monkeypatch):
    static = tmp_path / "static"
    (static / "js").mkdir(parents=True)
    (static / "index.html").write_text("<!doctype html>")
    (static / "js" / "main.js").write_text("export {};")
    (static / "app.webmanifest").write_text("{}")
    (tmp_path / "secret.txt").write_text("no")
    monkeypatch.setattr(studio_app, "STATIC", static)
    web = browser(make_studio(tmp_path))
    for path, kind in (("/", "text/html"), ("/js/main.js", "text/javascript"), ("/app.webmanifest", "application/manifest+json")):
        first = web.get(path)
        assert first.headers["content-type"].startswith(kind) and first.headers["cache-control"] == "no-cache"
        assert web.get(path, headers={"If-None-Match": first.headers["etag"]}).status_code == 304
    for path in ("/js", "/..%2fsecret.txt", "/%2e%2e/secret.txt", "/js/..%2f..%2fsecret.txt"):
        assert web.get(path).status_code == 404, path
    assert web.post("/", content=b"").status_code == 405
