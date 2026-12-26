"""Signing in, staying signed in, and being signed out."""

from __future__ import annotations

import hashlib
import sqlite3

import pytest

from handwriting_generator.studio import api
from handwriting_generator.studio.accounts import Accounts, ScryptCost

from .studio_support import CHEAP, HOME, PASSWORD, Clock, Person, browser, make_studio

NEW = "a different password"


@pytest.fixture
def studio(tmp_path):
    return make_studio(tmp_path)


@pytest.fixture(autouse=True)
def waits(monkeypatch):
    """How long each slowed-down sign-in would have waited."""
    waited = []

    async def sleep(seconds):
        waited.append(seconds)

    monkeypatch.setattr(api.asyncio, "sleep", sleep)
    return waited


def sign_in(web, email="ann@example.com", password=PASSWORD):
    return web.post("/api/session", json={"email": email, "password": password})


def signed_in(web):
    return web.get("/api/me").json()["account"] is not None


def code(answer):
    return answer.status_code, answer.json()["error"]["code"]


def test_an_invitation_makes_exactly_one_account(tmp_path):
    studio = make_studio(tmp_path, signup="invite")
    invite = studio.accounts.new_token("invite", 60)
    form = {"email": "ann@example.com", "password": PASSWORD, "name": "Ann"}
    web = browser(studio)
    assert code(web.post("/api/accounts", json=form)) == (403, "bad_invite")
    assert code(web.post("/api/accounts", json={**form, "invite": "guess"})) == (403, "bad_invite")
    assert code(web.post("/api/accounts", json={**form, "email": "nope", "invite": invite})) == (400, "invalid")
    assert web.post("/api/accounts", json={**form, "invite": invite}).status_code == 201, "a typo didn't spend it"
    assert web.get("/api/me").json()["account"]["email"] == "ann@example.com"
    again = {**form, "email": "eve@example.com", "invite": invite}
    assert code(browser(studio).post("/api/accounts", json=again)) == (403, "bad_invite")

    late = studio.accounts.new_token("invite", 60)
    studio.clock.now += 61
    assert code(browser(studio).post("/api/accounts", json={**again, "invite": late})) == (403, "bad_invite")
    # One kind of link must never work as another.
    reset = studio.accounts.new_token("reset", 60, web.get("/api/me").json()["account"]["id"])
    assert code(browser(studio).post("/api/accounts", json={**again, "invite": reset})) == (403, "bad_invite")


def test_closed_means_closed(tmp_path):
    studio = make_studio(tmp_path, signup="closed")
    invite = studio.accounts.new_token("invite", 60)
    answer = browser(studio).post("/api/accounts", json={"email": "a@b.co", "password": PASSWORD, "invite": invite})
    assert code(answer) == (403, "signup_closed")


def test_one_account_per_address_however_it_is_typed(studio):
    Person(studio, "ann@example.com")
    web = browser(studio)
    assert code(web.post("/api/accounts", json={"email": " ANN@Example.com ", "password": PASSWORD})) == (409, "email_taken")
    assert sign_in(web, "Ann@EXAMPLE.com").status_code == 200


@pytest.mark.parametrize("password,ok", [("ninechars", False), ("tencharsss", True), ("x" * 200, True), ("x" * 201, False)])
def test_password_length_is_the_only_rule(studio, password, ok):
    answer = browser(studio).post("/api/accounts", json={"email": "a@b.co", "password": password})
    assert (answer.status_code == 201) is ok, answer.text


def test_an_unknown_email_costs_the_same_as_a_wrong_password(studio, monkeypatch):
    Person(studio, "ann@example.com")
    work = []
    real = hashlib.scrypt

    def counting(*args, **kw):
        work.append((kw["n"], kw["r"], kw["p"]))
        return real(*args, **kw)

    monkeypatch.setattr(hashlib, "scrypt", counting)
    wrong = sign_in(browser(studio), password="not the password")
    cost, work[:] = list(work), []
    unknown = sign_in(browser(studio), email="nobody@example.com", password="not the password")
    assert cost == work == [(CHEAP.n, CHEAP.r, CHEAP.p)]
    assert (wrong.status_code, wrong.content) == (unknown.status_code, unknown.content)
    assert code(wrong) == (401, "wrong_login")


def test_nothing_usable_is_stored(studio):
    ann = Person(studio, "ann@example.com")
    link = ann.web.post("/api/link", json={}).json()["url"].rsplit("/", 1)[1]
    db = sqlite3.connect(studio.config.data / "studio.sqlite3")
    stored = "\n".join(db.iterdump())
    db.close()
    for secret in (PASSWORD, ann.web.cookies["__Host-studio"], link):
        assert secret not in stored


def test_harder_hashing_applies_at_the_next_sign_in(tmp_path):
    old = Accounts(tmp_path, cost=CHEAP)
    account = old.sign_up("ann@example.com", PASSWORD, "", None)

    def stored():
        with sqlite3.connect(tmp_path / "studio.sqlite3") as db:
            return db.execute("SELECT password FROM accounts").fetchone()[0]

    before = stored()
    harder = Accounts(tmp_path, cost=ScryptCost(n=2 ** 5, r=8, p=1))
    with pytest.raises(Exception, match="don't match"):
        harder.check_login("ann@example.com", "wrong password")
    assert stored() == before
    assert harder.check_login("ann@example.com", PASSWORD).id == account.id
    assert stored().startswith("scrypt$32$8$1$")
    assert harder.check_login("ann@example.com", PASSWORD).id == account.id


def test_sessions_slide_and_expire(studio):
    ann = Person(studio, "ann@example.com")
    for _ in range(3):
        studio.clock.now += 80 * 86400
        answer = ann.web.get("/api/me")
        assert answer.json()["account"], "used within 90 days, so still signed in"
        assert "Max-Age=7776000" in answer.headers["set-cookie"], "the cookie has to outlive the visit too"
    studio.clock.now += 91 * 86400
    assert not signed_in(ann.web)


def test_the_cookie_is_locked_down(studio, tmp_path):
    cookie = sign_in_cookie(studio, HOME)
    assert cookie.startswith("__Host-studio=")
    for part in ("HttpOnly", "Secure", "Path=/", "SameSite=lax"):
        assert part in cookie
    plain = make_studio(tmp_path / "plain", origin=None)
    assert "Secure" not in sign_in_cookie(plain, "http://127.0.0.1:8765")


def sign_in_cookie(studio, base):
    answer = browser(studio, base=base).post("/api/accounts", json={"email": "z@example.com", "password": PASSWORD})
    return answer.headers["set-cookie"]


def test_signing_in_replaces_the_session_it_had(studio):
    ann = Person(studio, "ann@example.com")
    before = ann.web.cookies["__Host-studio"]
    assert sign_in(ann.web).status_code == 200
    assert ann.web.cookies["__Host-studio"] != before
    old = browser(studio, Cookie=f"__Host-studio={before}")
    assert not signed_in(old)
    assert len(ann.web.get("/api/account/devices").json()["devices"]) == 1


def test_signing_out_ends_the_session_on_the_server(studio):
    ann = Person(studio, "ann@example.com")
    stolen = browser(studio, Cookie=f"__Host-studio={ann.web.cookies['__Host-studio']}")
    assert signed_in(stolen)
    assert ann.web.delete("/api/session").status_code == 204
    assert not signed_in(stolen)


def test_a_new_password_signs_out_everyone_else(studio):
    ann = Person(studio, "ann@example.com")
    phone = browser(studio)
    sign_in(phone)
    stolen = browser(studio, Cookie=f"__Host-studio={ann.web.cookies['__Host-studio']}")
    link = ann.web.post("/api/link", json={}).json()["url"].replace(HOME, "")
    assert signed_in(phone) and signed_in(stolen)

    change = {"new_password": NEW}
    assert code(ann.web.patch("/api/account", json=change)) == (400, "invalid")
    assert code(ann.web.patch("/api/account", json={**change, "password": "wrong"})) == (403, "wrong_password")
    assert signed_in(phone)
    assert ann.web.patch("/api/account", json={**change, "password": PASSWORD}).status_code == 200

    assert signed_in(ann.web), "the device that made the change stays signed in"
    assert not signed_in(phone)
    assert not signed_in(stolen), "a copy of this device's old cookie is signed out as well"
    assert browser(studio).post(link).status_code == 410, "a link made before the change is cancelled"
    assert code(sign_in(browser(studio))) == (401, "wrong_login")
    assert sign_in(browser(studio), password=NEW).status_code == 200


def test_changing_details_needs_the_password_only_where_it_matters(studio):
    ann, _ = Person(studio, "ann@example.com"), Person(studio, "eve@example.com")
    everything = {"name": "Ann B", "email": "ann@example.com"}
    assert ann.web.patch("/api/account", json=everything).json()["account"]["name"] == "Ann B"
    move = {"email": "ann@new.example"}
    assert code(ann.web.patch("/api/account", json=move)) == (400, "invalid")
    assert ann.web.patch("/api/account", json={**move, "password": PASSWORD}).status_code == 200
    assert sign_in(browser(studio), "ann@new.example").status_code == 200
    taken = {"email": "eve@example.com", "password": PASSWORD}
    assert code(ann.web.patch("/api/account", json=taken)) == (409, "email_taken")


def test_devices_can_be_signed_out_one_by_one(studio):
    ann = Person(studio, "ann@example.com")
    phone = browser(studio)
    sign_in(phone)
    devices = ann.web.get("/api/account/devices").json()["devices"]
    assert [d["label"] for d in devices] == ["Safari on iPhone"] * 2
    other = next(d for d in devices if not d["current"])
    assert ann.web.delete(f"/api/account/devices/{other['id']}").status_code == 204
    assert not signed_in(phone) and signed_in(ann.web)


def test_reset_links_work_once_and_sign_everyone_out(studio):
    ann = Person(studio, "ann@example.com")
    first = studio.accounts.new_token("reset", 60, ann.id)
    second = studio.accounts.new_token("reset", 60, ann.id)
    web = browser(studio)

    def reset(token, password=NEW):
        return web.post("/api/password-reset", json={"token": token, "new_password": password})

    assert code(reset(first)) == (403, "bad_link"), "a newer link replaces it"
    assert code(reset(second, "short")) == (400, "invalid")
    assert reset(second).status_code == 204
    assert code(reset(second)) == (403, "bad_link")
    assert not signed_in(ann.web)
    assert sign_in(web, password=NEW).status_code == 200


def test_a_disabled_account_is_out_until_enabled(studio):
    ann = Person(studio, "ann@example.com")
    link = ann.web.post("/api/link", json={}).json()["url"].replace(HOME, "")
    studio.accounts.set_disabled(ann.id, True)
    assert not signed_in(ann.web)
    assert browser(studio).post(link).status_code == 410
    assert code(sign_in(browser(studio))) == (403, "disabled")
    assert code(sign_in(browser(studio), password="wrong password")) == (401, "wrong_login")
    studio.accounts.set_disabled(ann.id, False)
    assert not signed_in(ann.web), "old sessions don't come back"
    assert sign_in(browser(studio)).status_code == 200


def test_a_deleted_account_is_gone_from_every_device(studio):
    ann = Person(studio, "ann@example.com")
    phone = browser(studio)
    sign_in(phone)
    ann.web.request("DELETE", "/api/account", json={"password": PASSWORD})
    assert not signed_in(phone)
    assert phone.get("/api/hands").status_code == 401
    assert code(sign_in(browser(studio))) == (401, "wrong_login")


def test_guessing_is_limited_by_address(studio):
    Person(studio, "ann@example.com")
    web = browser(studio, ip="198.51.100.9")
    for i in range(api.SIGN_INS[0]):
        assert sign_in(web, f"user{i}@example.com", "wrong password").status_code == 401
    refused = sign_in(web, "ann@example.com")
    assert code(refused) == (429, "slow_down")
    assert 1 <= int(refused.headers["retry-after"]) <= api.SIGN_INS[1]
    assert sign_in(browser(studio, ip="198.51.100.10")).status_code == 200, "others are unaffected"
    studio.clock.now += int(refused.headers["retry-after"])
    assert sign_in(web).status_code == 200


def test_one_household_counts_once_on_ipv6(studio):
    for i in range(api.SIGN_INS[0]):
        sign_in(browser(studio, ip=f"2001:db8:1:2::{i + 1:x}"), "ann@example.com", "wrong password")
    assert sign_in(browser(studio, ip="2001:db8:1:2:ffff::1")).status_code == 429
    assert sign_in(browser(studio, ip="2001:db8:1:3::1")).status_code != 429


def test_strangers_can_slow_an_account_but_never_lock_it(studio, waits):
    Person(studio, "ann@example.com")
    for i in range(api.WRONG_LOGINS[0]):
        sign_in(browser(studio, ip=f"198.51.100.{i}"), password="wrong password")
    assert waits == []
    sign_in(browser(studio, ip="198.51.100.99"), password="wrong password")
    assert waits == [api.SLOWED_SECONDS]
    assert sign_in(browser(studio)).status_code == 200, "the owner still gets in"
    sign_in(browser(studio), email="else@example.com")
    assert len(waits) == 2, "and only that account is slowed"


def test_newer_data_is_not_opened_by_an_older_version(tmp_path):
    Accounts(tmp_path, cost=CHEAP, clock=Clock())
    with sqlite3.connect(tmp_path / "studio.sqlite3") as db:
        db.execute("PRAGMA user_version = 99")
    with pytest.raises(Exception, match="newer version"):
        Accounts(tmp_path, cost=CHEAP)
