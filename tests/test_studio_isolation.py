"""One account can never reach another's writing, on any route, now or later.

These tests read the app's own route table. A new route fails here until
``studio_support.CASES`` says how to call it.
"""

from __future__ import annotations

import pytest

from handwriting_generator.studio.site import LANGUAGES

from .studio_support import (
    CASES, HOME, NAMES_NOTHING, NOBODYS, PASSWORD, SIGNED_OUT, Person, browser, make_studio, names_used, route_table,
    send,
)

API = sorted(CASES)
CHANGES = [c for c in API if c[0] not in ("GET", "HEAD")]


@pytest.fixture
def studio(tmp_path):
    return make_studio(tmp_path)


def test_every_route_is_covered(studio):
    table = route_table(studio.app)
    assert {c for c in table if c[1].startswith("/api/")} == set(CASES)
    # Public localization routes may only serve the declared pages and their metadata.
    public = {"/index.html", "/index.json", "/robots.txt", "/sitemap.xml", "/llms.txt", "/llms-full.txt"}
    for code in LANGUAGES:
        public.add(f"/{code}/manifest.webmanifest")
        for page in ("", "support/", "privacy/"):
            prefix = f"/{code}/{page}"
            public.update((prefix, prefix + "index.json"))
    assert {c for c in table if not c[1].startswith("/api/")} == {
        ("GET", "/"), ("GET", "/link.js"), ("GET", "/link/{token}"), ("POST", "/link/{token}"),
    } | {("GET", address) for address in public}
    assert {c for c in CASES if not names_used(c)} == NAMES_NOTHING


@pytest.mark.parametrize("case", [c for c in API if c not in NAMES_NOTHING], ids=" ".join)
def test_someone_elses_things_look_like_nothing_at_all(studio, case):
    ann, eve = Person(studio, "ann@example.com"), Person(studio, "eve@example.com", hand="Mine")
    before = ann.files()
    used = names_used(case)
    # Swap in each of Ann's ids alone, then all of them together.
    for swapped in [{n} for n in used] + [used]:
        theirs = send(eve.web, case, {**eve.ids, **{n: ann.ids[n] for n in swapped}})
        never = send(eve.web, case, {**eve.ids, **{n: NOBODYS[n] for n in swapped}})
        assert theirs.status_code == 404, (swapped, theirs.text)
        assert (theirs.status_code, theirs.content) == (never.status_code, never.content), swapped
    assert ann.files() == before
    assert ann.web.get("/api/me").json()["account"], "still signed in"
    # The same request from its owner works, so the 404 above was about whose it is.
    answer = send(ann.web, case, ann.ids)
    assert answer.status_code < 300 or answer.json()["error"]["code"] == "reader_busy", answer.text


def test_lists_show_only_your_own(studio):
    ann, eve = Person(studio, "ann@example.com"), Person(studio, "eve@example.com", hand="Mine")
    assert [h["name"] for h in eve.web.get("/api/hands").json()["hands"]] == ["Mine"]
    devices = eve.web.get("/api/account/devices").json()["devices"]
    assert [d["id"] for d in devices] == [eve.ids["device"]] != [ann.ids["device"]]


@pytest.mark.parametrize("case", [c for c in API if c not in SIGNED_OUT], ids=" ".join)
def test_signed_out_gets_nothing(studio, case):
    ann = Person(studio, "ann@example.com")
    before = ann.files()
    answer = send(browser(studio), case, ann.ids)
    assert (answer.status_code, answer.json()["error"]["code"]) == (401, "signed_out")
    assert ann.files() == before


@pytest.mark.parametrize("headers", [
    {"X-Studio": ""}, {"Origin": "https://evil.test"}, {"Origin": "null"}, {"Origin": ""},
    {"Origin": "http://hand.test"}, {"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"},
    {"Sec-Fetch-Site": "none"},
], ids=str)
def test_other_websites_cannot_change_anything(studio, headers):
    """Every state-changing route in the table, called as Ann's browser would for another site."""
    ann = Person(studio, "ann@example.com")
    before = ann.files()
    link = ann.web.post("/api/link", json={}).json()["url"].replace(HOME, "")
    for case in sorted(route_table(studio.app)):
        if case[0] == "GET":
            continue
        if case[1] == "/link/{token}":
            if "X-Studio" in headers:
                continue  # a plain form posts this one, and forms can't send headers
            answer = ann.web.post(link, headers=headers)
            assert answer.status_code == 403, case
            assert "set-cookie" not in answer.headers
            continue
        answer = send(ann.web, case, ann.ids, **headers)
        assert (answer.status_code, answer.json()["error"]["code"]) == (403, "cross_origin"), case
    assert ann.files() == before
    assert ann.web.get("/api/me").json()["account"]["name"] == "Someone"


@pytest.mark.parametrize("case", CHANGES, ids=" ".join)
def test_the_studio_itself_can(studio, case):
    """Without this, refusing everything would pass the test above."""
    ann = Person(studio, "ann@example.com")
    for headers in ({}, {"Sec-Fetch-Site": "same-origin"}):
        answer = send(ann.web, case, ann.ids, **headers)
        assert answer.status_code != 403 or answer.json()["error"]["code"] != "cross_origin"


def test_other_websites_cannot_embed_private_images(studio):
    ann = Person(studio, "ann@example.com")
    url = f"/api/hands/{ann.ids['hand']}/words/{ann.ids['word']}/ink.png"
    assert ann.web.get(url).status_code == 200
    assert ann.web.get(url, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert ann.web.get(url).headers["cross-origin-resource-policy"] == "same-origin"


def test_a_shared_computer_never_shows_the_last_persons_writing(studio):
    """Specimens are cached for a year, so two hands must never share an address."""
    ann, eve = Person(studio, "ann@example.com"), Person(studio, "eve@example.com")
    assert ann.ids["hand"] == eve.ids["hand"]
    first, second = (p.web.get("/api/hands").json()["hands"][0]["revision"] for p in (ann, eve))
    assert first != second

    def specimen(person, v):
        return person.web.get(f"/api/hands/diary/specimen.png?text=Hi&v={v}").headers["cache-control"]

    assert "immutable" in specimen(ann, first)
    assert specimen(ann, second) == "private, no-store"

    ann.web.delete("/api/hands/diary")
    ann.web.post("/api/hands", json={"name": "Diary"})
    ann.web.post("/api/hands/diary/strokes", json={"words": [{
        "text": "new", "baseline": 210, "x_height": 40, "pen": 3, "strokes": [[[1, 1, 0, 1], [90, 50, 9, 1]]],
    }]})
    again = ann.web.get("/api/hands/diary").json()["revision"]
    assert again != first and again < 2 ** 53


def test_wrong_ids_of_every_shape_are_just_missing(studio):
    ann = Person(studio, "ann@example.com")
    root = studio.accounts.folder(ann.id)
    for bad in ("..%2f..", "%2e%2e", f"..%2f{root.name}", ".lock", "hand%00", "x" * 300):
        for path in (f"/api/hands/{bad}", f"/api/photos/{bad}/preview.jpg", f"/api/hands/diary/words/{bad}/ink.png"):
            assert ann.web.get(path).status_code == 404, path
    for bad in ("../../x", "..", "/etc", ""):
        answer = ann.web.post("/api/render", json={"text": "Hi", "hand": bad})
        assert answer.status_code == 404, bad


def test_deleting_an_account_removes_every_file(studio):
    ann, eve = Person(studio, "ann@example.com"), Person(studio, "eve@example.com")
    kept = eve.files()
    assert any("ink" in f for f in ann.files()) and any("photos" in f for f in ann.files())
    assert ann.web.request("DELETE", "/api/account", json={"password": "not her password"}).status_code == 403
    assert ann.web.request("DELETE", "/api/account", json={"password": PASSWORD}).status_code == 204
    assert {p.name for p in (studio.config.data / "accounts").iterdir()} == {eve.id}
    assert ann.web.get("/api/hands").status_code == 401
    assert eve.files() == kept

    # A request that was still running writes one more file after the folder is gone.
    late = ann.root / "photos" / "late"
    late.parent.mkdir(parents=True)
    late.write_bytes(b"x")
    unknown = studio.config.data / "accounts" / "restored-from-backup"
    unknown.mkdir()
    studio.sweep()
    assert not ann.root.exists()
    assert unknown.exists(), "only folders of accounts known to be deleted may go"
