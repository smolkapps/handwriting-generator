"""Local mode signs in whoever is at this computer, and nobody else. Links bring in the rest."""

from __future__ import annotations

import pytest

from .studio_support import HOME, PASSWORD, Person, browser, make_studio

HERE = "http://127.0.0.1:8765"
LAN = "http://192.0.2.20:8765"


@pytest.fixture
def studio(tmp_path):
    return make_studio(tmp_path, mode="local", lan=True, base_url=lambda: LAN)


def at_home(studio, base=HERE, ip="127.0.0.1", **headers):
    return browser(studio, base=base, ip=ip, **headers)


def signed_in(web):
    return web.get("/api/me").json()["account"] is not None


def new_link(studio, **body):
    return at_home(studio).post("/api/link", json=body).json()["url"].replace(LAN, "")


@pytest.mark.parametrize("base,ip", [
    (HERE, "127.0.0.1"), ("http://localhost:8765", "127.0.0.1"), ("http://[::1]:8765", "::1"),
    ("http://LOCALHOST", "::ffff:127.0.0.1"),
])
def test_this_computer_needs_no_sign_in(studio, base, ip):
    web = at_home(studio, base, ip)
    assert web.get("/api/me").json()["account"] == {"id": "local", "email": None, "name": ""}
    assert web.post("/api/hands", json={"name": "Mine"}).status_code == 201


@pytest.mark.parametrize("host", [
    "evil.test:8765", "localhost.evil.test", "127.0.0.1.evil.test", "evil.test", "", "192.0.2.20:8765",
    "[::1].evil.test", "localhost@evil.test", "127.0.0.2",
])
def test_a_rebound_domain_is_not_this_computer(studio, host):
    """evil.test can resolve to 127.0.0.1, and its page then counts as same-origin with us."""
    web = at_home(studio, Host=host, Origin=f"http://{host}")
    assert not signed_in(web)
    assert web.get("/api/hands").status_code == 401
    assert web.post("/api/hands", json={"name": "x"}).status_code == 401


@pytest.mark.parametrize("header,value", [
    ("X-Forwarded-For", "127.0.0.1"), ("X-Forwarded-For", ""), ("Forwarded", "for=127.0.0.1"),
    ("X-Forwarded-Host", "localhost"), ("X-Forwarded-Proto", "http"), ("X-Real-IP", "127.0.0.1"),
    ("Via", "1.1 tunnel"), ("CF-Connecting-IP", "127.0.0.1"), ("Tailscale-User-Login", "a@b.c"),
])
def test_a_tunnel_on_this_computer_is_someone_else(studio, header, value):
    """The tunnel connects from 127.0.0.1 and may rewrite Host, but carries a stranger's request."""
    web = at_home(studio, **{header: value})
    assert not signed_in(web)
    assert web.get("/api/hands").status_code == 401


@pytest.mark.parametrize("ip", ["192.0.2.30", "10.0.0.5", "::", "testclient"])
def test_other_devices_are_signed_out_whatever_they_claim(studio, ip):
    assert not signed_in(at_home(studio, LAN, ip))
    assert not signed_in(at_home(studio, HERE, ip)), "Host is easy to fake from another machine"


def test_a_server_never_signs_in_by_address(tmp_path):
    server = make_studio(tmp_path, origin=None)
    assert not signed_in(at_home(server))


def test_a_phone_gets_in_with_a_link_and_shares_the_same_hands(studio):
    home = at_home(studio)
    home.post("/api/hands", json={"name": "My cursive"})
    made = home.post("/api/link", json={"hand": "my-cursive"}).json()
    assert made["url"].startswith(LAN + "/link/") and made["expires_in"] == 600
    assert made["qr_svg"].startswith('<svg xmlns="http://www.w3.org/2000/svg"'), "it is shown with <img>"

    phone = at_home(studio, LAN, "192.0.2.30")
    opened = phone.post(made["url"].replace(LAN, ""))
    assert (opened.status_code, opened.headers["location"]) == (303, "/#/hands/my-cursive/add/screen")
    assert [h["id"] for h in phone.get("/api/hands").json()["hands"]] == ["my-cursive"]
    assert phone.post("/api/hands", json={"name": "From the phone"}).status_code == 201

    devices = home.get("/api/account/devices").json()["devices"]
    assert [d["current"] for d in devices] == [False]
    home.delete(f"/api/account/devices/{devices[0]['id']}")
    assert not signed_in(phone)


def test_links_work_once(studio):
    link = new_link(studio)
    first, second = at_home(studio, LAN, "192.0.2.30"), at_home(studio, LAN, "192.0.2.31")
    assert first.post(link).headers["location"] == "/"
    again = second.post(link)
    assert again.status_code == 410 and "set-cookie" not in again.headers
    assert "already used" in again.text
    assert signed_in(first) and not signed_in(second)


def test_links_expire(studio):
    link = new_link(studio)
    studio.clock.now += 601
    phone = at_home(studio, LAN, "192.0.2.30")
    assert phone.post(link).status_code == 410
    assert not signed_in(phone)


def test_previewing_a_link_does_not_use_it_up(studio):
    link = new_link(studio)
    previewer = at_home(studio, LAN, "192.0.2.40")
    for _ in range(3):
        page = previewer.get(link)
        assert page.status_code == 200 and "set-cookie" not in page.headers
    assert previewer.head(link).status_code == 200
    assert not signed_in(previewer)
    assert at_home(studio, LAN, "192.0.2.30").post(link).status_code == 303


def test_the_link_page_works_with_and_without_scripts(studio):
    page = at_home(studio, LAN, "192.0.2.30").get(new_link(studio))
    assert '<form method="post"><button>' in page.text
    assert '<script src="/link.js" defer></script>' in page.text, "inline scripts are blocked by the CSP"
    # With no-referrer the form would send "Origin: null", and be refused, on plain http.
    assert page.headers["referrer-policy"] == "same-origin"
    assert page.headers["cache-control"] == "no-store"
    script = at_home(studio, LAN, "192.0.2.30").get("/link.js")
    assert "javascript" in script.headers["content-type"] and "submit()" in script.text
    assert "x" * 43 not in at_home(studio, LAN, "192.0.2.30").get("/link/" + "x" * 43).text


def test_a_strangers_link_does_not_quietly_swap_accounts(tmp_path):
    studio = make_studio(tmp_path)
    ann, eve = Person(studio, "ann@example.com"), Person(studio, "eve@example.com")
    link = eve.web.post("/api/link", json={}).json()["url"].replace(HOME, "")
    page = ann.web.get(link)
    assert "<button>" in page.text and "<script" not in page.text


def test_guessing_links_is_limited(studio):
    phone = at_home(studio, LAN, "192.0.2.30")
    answers = [phone.post("/link/" + "x" * 43).status_code for _ in range(21)]
    assert answers == [410] * 20 + [429]


def test_no_links_when_nothing_can_reach_us(tmp_path):
    studio = make_studio(tmp_path, mode="local")
    web = at_home(studio)
    assert web.get("/api/me").json()["features"]["phone_link"] is False
    answer = web.post("/api/link", json={})
    assert (answer.status_code, answer.json()["error"]["code"]) == (409, "phone_link_off")


def test_a_link_only_names_your_own_hand(studio):
    assert at_home(studio).post("/api/link", json={"hand": "nope"}).status_code == 404


@pytest.mark.parametrize("method,path", [
    ("POST", "/api/session"), ("POST", "/api/accounts"), ("PATCH", "/api/account"), ("DELETE", "/api/account"),
    ("POST", "/api/password-reset"),
])
def test_there_are_no_accounts_to_manage_locally(studio, method, path):
    answer = at_home(studio).request(method, path, json={"password": PASSWORD, "email": "a@b.co"})
    assert (answer.status_code, answer.json()["error"]["code"]) == (404, "not_found")
    assert studio.config.data.is_dir(), "deleting 'the account' would have been the whole folder"
