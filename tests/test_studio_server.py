"""The real thing: uvicorn in its own process, the command line, and a clean stop."""

from __future__ import annotations

import contextlib
import os
import re
import signal
import socket
import subprocess
import sys
import time

import httpx
import pytest

from handwriting_generator.cli import main
from handwriting_generator.errors import HandwritingError
from handwriting_generator.studio import cli
from handwriting_generator.studio.accounts import Accounts

from .studio_support import CHEAP, PASSWORD, WRITE, Person, make_studio, photo_bytes, strokes


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@contextlib.contextmanager
def running(tmp_path, *command):
    """Run ``handwrite`` until the block ends, then stop it the way systemd would."""
    port, log = free_port(), tmp_path / "output.txt"
    env = {**os.environ, "HANDWRITING_HOME": str(tmp_path / "home"), "PYTHONUNBUFFERED": "1"}
    with open(log, "w") as out:
        server = subprocess.Popen(
            [sys.executable, "-m", "handwriting_generator", *command, "--port", str(port)],
            stdout=out, stderr=subprocess.STDOUT, env=env,
        )
    base = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 15
        while True:
            with contextlib.suppress(httpx.TransportError):
                httpx.get(base, timeout=2)
                break
            assert server.poll() is None and time.monotonic() < deadline, log.read_text()
            time.sleep(0.05)
        yield base, server, log
    finally:
        if server.poll() is None:
            server.send_signal(signal.SIGTERM)
        with contextlib.suppress(subprocess.TimeoutExpired):
            server.wait(10)
        server.kill()


def device(base):
    return httpx.Client(base_url=base, headers={"X-Studio": "1", "Origin": base}, timeout=20)


def run_accounts(data, *command):
    done = subprocess.run(
        [sys.executable, "-m", "handwriting_generator", "accounts", "--data", str(data), *command],
        capture_output=True, text=True,
    )
    assert done.returncode == 0, done.stderr
    return done.stdout


def children(pid):
    found = subprocess.run(["pgrep", "-P", str(pid)], capture_output=True, text=True).stdout.split()
    return [int(p) for p in found]


def alive(pid):
    with contextlib.suppress(ProcessLookupError):
        os.kill(pid, 0)
        return True
    return False


@pytest.mark.skipif(os.name != "posix", reason="uses pgrep and SIGTERM")
def test_the_whole_journey_on_a_real_server(tmp_path):
    data = tmp_path / "data"
    with running(tmp_path, "serve", "--data", str(data)) as (base, server, log):
        invite = run_accounts(data, "invite")
        token = re.fullmatch(rf"{base}/#/join/([\w-]{{43}})  .*\n", invite)[1]
        ann = device(base)
        form = {"email": "ann@example.com", "password": PASSWORD, "name": "Ann", "invite": token}
        assert ann.post("/api/accounts", json=form).status_code == 201
        assert ann.post("/api/hands", json={"name": "Diary"}).status_code == 201
        assert ann.post("/api/hands/diary/strokes", json=strokes("brown", "fox")).json()["added"]
        page = ann.post("/api/render", json={**WRITE, "text": "Dear journal", "hand": "diary"})
        assert page.content.startswith(b"\x89PNG") and page.headers["x-page-count"] == "1"
        pdf = ann.post("/api/export", json={**WRITE, "hand": "diary", "format": "pdf"})
        assert pdf.content.startswith(b"%PDF") and "handwriting.pdf" in pdf.headers["content-disposition"]
        backup = ann.get("/api/hands/diary/export")
        copy = ann.post("/api/hands/import", content=backup.content, headers={"Content-Type": "application/zip"})
        assert copy.json()["words"] == 2
        photo = ann.post("/api/photos", content=photo_bytes(), headers={"Content-Type": "image/png"}).json()
        assert ann.get(f"/api/photos/{photo['id']}/preview.jpg").content[:2] == b"\xff\xd8"

        link = ann.post("/api/link", json={"hand": "diary"}).json()["url"]
        phone = device(base)
        assert phone.get(link).status_code == 200
        opened = phone.post(link)
        assert opened.status_code == 303 and opened.headers["location"].endswith("/hands/diary/add/screen")
        assert phone.get("/api/me").json()["account"]["email"] == "ann@example.com"

        # A body with no length at all, over a real socket.
        too_much = (bytes(1 << 20) for _ in range(40))
        with contextlib.suppress(httpx.TransportError):  # the server may hang up while we're still sending
            answer = ann.post("/api/photos", content=too_much, headers={"Content-Type": "image/png"})
            assert answer.status_code == 413
        assert ann.get("/api/me").status_code == 200

        assert "ann@example.com" in run_accounts(data, "list")
        assert ann.request("DELETE", "/api/account", json={"password": PASSWORD}).status_code == 204
        assert not list((data / "accounts").iterdir())
        assert phone.get("/api/hands").status_code == 401

        workers = children(server.pid)
        assert workers
        server.send_signal(signal.SIGTERM)
        server.wait(10)
        deadline = time.monotonic() + 3
        while any(map(alive, workers)) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not any(map(alive, workers)), "workers outlived the server"
        said = log.read_text()
    assert "Traceback" not in said
    assert re.search(r"render 200 \d+ ms", said), "the operator can see what is slow"
    for private in ("ann@", "journal", "diary", token, link.rsplit("/", 1)[1], PASSWORD, photo["id"]):
        assert private not in said, "logs must not hold anyone's data"


def test_the_local_studio_opens_without_an_account(tmp_path):
    with running(tmp_path, "studio") as (base, _server, log):
        web = device(base)
        assert web.get("/api/me").json()["mode"] == "local"
        assert web.post("/api/hands", json={"name": "Mine"}).status_code == 201
        assert (tmp_path / "home" / "hands" / "mine" / "hand.json").is_file(), "shared with the command line"
        assert web.get("/api/hands", headers={"Host": "evil.test"}).status_code == 401
        assert base in log.read_text()


# -- starting ------------------------------------------------------------------


@pytest.mark.parametrize("options", [
    ["--host", "0.0.0.0"], ["--host", "0.0.0.0", "--public-url", "http://hand.example.com"],
    ["--public-url", "http://hand.example.com"], ["--host", "::"],
])
def test_serving_passwords_in_the_clear_is_refused(tmp_path, capsys, options):
    assert main(["serve", "--data", str(tmp_path / "d"), *options]) == 1
    assert "--insecure" in capsys.readouterr().err
    assert not (tmp_path / "d").exists()


@pytest.mark.parametrize("options,config", [
    (["--public-url", "https://Hand.example.com/"], ("https://hand.example.com", "invite", 0)),
    (["--host", "0.0.0.0", "--insecure", "--signup", "open"], (None, "open", 0)),
    (["--proxy", "127.0.0.1", "--proxy", "10.0.0.0/8"], (None, "invite", 2)),
])
def test_serve_options_reach_the_app(tmp_path, monkeypatch, options, config):
    started = []
    monkeypatch.setattr(cli, "_run", lambda studio, sock, level: (sock.close(), started.append(studio.config)))
    assert main(["serve", "--data", str(tmp_path / "d"), "--port", str(free_port()), *options]) == 0
    (c,) = started
    assert (c.origin, c.signup, len(c.proxies)) == config
    assert c.limits.total_bytes == 500 << 20 and not c.local


@pytest.mark.parametrize("options,message", [
    (["--proxy", "nginx"], "--proxy"), (["--public-url", "hand.example.com"], "--public-url"),
    (["--public-url", "https://a.example/studio"], "--public-url"), (["--storage-mb", "0"], "--storage-mb"),
])
def test_serve_mistakes_are_explained(tmp_path, capsys, options, message):
    assert main(["serve", "--data", str(tmp_path / "d"), *options]) == 1
    assert message in capsys.readouterr().err


def test_the_next_free_port_is_used_only_when_none_was_chosen(monkeypatch):
    port = free_port()
    monkeypatch.setattr(cli, "DEFAULT_PORT", port)
    with socket.create_server(("127.0.0.1", port)):
        for host in ("127.0.0.1", "0.0.0.0"):  # macOS would happily share the port with the second
            with cli._listen_nearby(host, None) as sock:
                assert port < sock.getsockname()[1] < port + 20
            with pytest.raises(HandwritingError, match=f"Port {port} is already in use"):
                cli._listen_nearby(host, port)


@pytest.mark.parametrize("route,real,expected", [
    ("192.168.1.20", ["192.168.1.20"], "192.168.1.20"),
    ("10.8.0.2", ["192.168.1.20"], "192.168.1.20"),  # a VPN is on, and phones aren't
    ("10.0.0.4", ["192.168.1.20", "10.0.0.4"], "10.0.0.4"),
    ("10.0.0.4", [], "10.0.0.4"), ("127.0.0.1", [], None),
])
def test_phones_are_given_an_address_they_can_reach(monkeypatch, route, real, expected):
    class Routed(socket.socket):
        def connect(self, _address):
            pass

        def getsockname(self):
            return route, 0

    monkeypatch.setattr(cli, "_interface_addresses", lambda: real)
    monkeypatch.setattr(cli.socket, "socket", Routed)
    assert cli.lan_address() == expected


# -- accounts ------------------------------------------------------------------


@pytest.fixture
def cheap(monkeypatch):
    monkeypatch.setattr(Accounts.__init__, "__kwdefaults__", {**Accounts.__init__.__kwdefaults__, "cost": CHEAP})


def test_accounts_are_managed_from_the_command_line(tmp_path, capsys, cheap):
    studio = make_studio(tmp_path)
    studio.accounts.setting("base_url", "https://hand.test")
    ann = Person(studio, "ann@example.com")
    command = ["accounts", "--data", str(studio.config.data)]

    assert main([*command, "list"]) == 0
    assert re.search(r"ann@example.com +1 hands", capsys.readouterr().out)
    assert main([*command, "disable", "Ann@example.com"]) == 0
    assert ann.web.get("/api/hands").status_code == 401
    assert main([*command, "enable", "ann@example.com"]) == 0
    capsys.readouterr()

    assert main([*command, "reset", "ann@example.com"]) == 0
    token = re.match(r"https://hand\.test/#/reset/([\w-]{43}) ", capsys.readouterr().out)[1]
    reset = {"token": token, "new_password": "a different password"}
    assert ann.web.post("/api/password-reset", json=reset).status_code == 204

    assert main([*command, "delete", "ann@example.com", "--yes"]) == 0
    assert not ann.root.exists()
    assert main([*command, "delete", "ann@example.com", "--yes"]) == 1
    assert "no account" in capsys.readouterr().err


def test_deleting_asks_first(tmp_path, monkeypatch, cheap):
    studio = make_studio(tmp_path)
    ann = Person(studio, "ann@example.com")
    monkeypatch.setattr("builtins.input", lambda _q: "")
    assert main(["accounts", "--data", str(studio.config.data), "delete", "ann@example.com"]) == 1
    assert ann.files()


def test_a_mistyped_folder_is_not_turned_into_a_studio(tmp_path, capsys):
    assert main(["accounts", "--data", str(tmp_path / "typo"), "invite"]) == 1
    assert "no studio in" in capsys.readouterr().err
    assert not (tmp_path / "typo").exists()


@pytest.mark.skipif(os.name != "posix", reason="file owners")
def test_running_as_the_wrong_user_is_caught(tmp_path, monkeypatch, capsys):
    """As root it would work, and leave files the service can't open."""
    Accounts(tmp_path, cost=CHEAP)
    monkeypatch.setattr(os, "geteuid", lambda: tmp_path.stat().st_uid + 1)
    assert main(["accounts", "--data", str(tmp_path), "list"]) == 1
    assert "sudo -u" in capsys.readouterr().err


def test_a_slow_storage_count_is_not_repeated_for_every_request(tmp_path):
    """Counting a full account means looking at hundreds of thousands of files."""
    import asyncio

    counts = []

    class Slow:
        async def run(self, account, seconds, job, store):
            counts.append(account)
            await asyncio.sleep(0.05)
            return 1000 + len(counts)

    studio = make_studio(tmp_path, quick=Slow())
    ann = studio.accounts.sign_up("ann@example.com", "correct horse battery", "", None)

    async def ask():
        return [await studio.storage_used(ann) for _ in range(5)]

    assert asyncio.run(ask()) == [1001] * 5
    assert len(counts) == 1


def test_overviews_are_read_again_only_when_a_hand_changes(tmp_path, monkeypatch):
    from handwriting_generator.hand import HandStore
    from handwriting_generator.studio import jobs

    store = HandStore(tmp_path)
    store.create("Print")
    cursive = store.create("Cursive")
    opened = []
    real = HandStore.open
    monkeypatch.setattr(HandStore, "open", lambda self, i: opened.append(i) or real(self, i))
    assert [h["name"] for h in jobs.summaries(store)] == ["Cursive", "Print"]
    assert [h["name"] for h in jobs.summaries(store)] == ["Cursive", "Print"]
    assert sorted(opened) == ["cursive", "print"]
    cursive.update_info(name="Letters")
    assert {h["name"] for h in jobs.summaries(store)} == {"Letters", "Print"}
    assert opened.count("cursive") == 2 and opened.count("print") == 1
    (cursive.path / "hand.json").write_text("{ damaged")
    assert [h["name"] for h in jobs.summaries(store)] == ["Print"], "one bad hand doesn't hide the others"
