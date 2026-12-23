"""A studio with two people in it, and one example request for every route."""

from __future__ import annotations

import io
import json
import time
import warnings

import numpy as np
from PIL import Image

with warnings.catch_warnings():
    warnings.simplefilter("ignore")
    from starlette.testclient import TestClient

from starlette.routing import Route

from handwriting_generator.hand import HandStore, Limits
from handwriting_generator.studio.accounts import Accounts, ScryptCost
from handwriting_generator.studio.app import Config, Studio, create_app
from handwriting_generator.studio.guards import Buckets
from handwriting_generator.studio.work import WorkPool

HOME = "https://hand.test"
PASSWORD = "correct horse battery"
CHEAP = ScryptCost(n=2 ** 4, r=8, p=1)

_pools = None


def pools():
    """Real worker processes, shared by the whole run because each takes a moment to start."""
    global _pools
    if _pools is None:
        _pools = (WorkPool(2, per_account=4, waiting=20), WorkPool(2, per_account=200, waiting=800))
    return _pools


class Clock:
    def __init__(self):
        self.now = time.time()

    def __call__(self):
        return self.now


def make_studio(tmp_path, mode="accounts", heavy=None, quick=None, **config):
    clock = Clock()
    if mode == "accounts":
        config = {"signup": "open", "origin": HOME, "base_url": lambda: HOME, **config}
    config.setdefault("limits", Limits(hands=20, words_per_hand=500, total_bytes=50 << 20))
    studio = Studio(
        Config(data=tmp_path / "data", mode=mode, **config),
        accounts=Accounts(tmp_path / "data", cost=CHEAP, clock=clock), buckets=Buckets(clock),
        heavy=heavy or pools()[0], quick=quick or pools()[1],
    )
    studio.clock = clock
    studio.app = create_app(studio)
    return studio


def browser(studio, *, base=HOME, ip="203.0.113.7", **headers):
    """A browser tab open on the studio: right origin, right header, its own cookies."""
    sent = {"X-Studio": "1", "Origin": base, "User-Agent": "Mozilla/5.0 (iPhone) Safari/604"}
    return TestClient(
        studio.app, base_url=base, client=(ip, 50000), follow_redirects=False,
        headers={**sent, **{k.replace("_", "-"): v for k, v in headers.items()}},
    )


def photo_bytes(size=(320, 200), fmt="PNG"):
    page = np.full(size[::-1], 255, np.uint8)
    page[60:90, 30:-30] = 0
    buf = io.BytesIO()
    Image.fromarray(page).save(buf, fmt)
    return buf.getvalue()


def strokes(*texts):
    line = [[20 + 9.0 * i, 200 - 40.0 * (i % 2), 8 * i, 0.5] for i in range(12)]
    return {"words": [{"text": t, "baseline": 210, "x_height": 40, "pen": 3, "strokes": [line]} for t in texts]}


class Person:
    """Someone signed in, with a hand, a word, a photo and a device to steal."""

    def __init__(self, studio, email, hand="Diary", words=("brown", "fox")):
        self.studio, self.email = studio, email
        self.web = browser(studio)
        made = self.web.post("/api/accounts", json={"email": email, "password": PASSWORD, "name": "Someone"})
        assert made.status_code == 201, made.text
        self.id = made.json()["account"]["id"]
        self.root = studio.accounts.folder(self.id)
        hand = self.web.post("/api/hands", json={"name": hand}).json()["id"]
        learned = self.web.post(f"/api/hands/{hand}/strokes", json=strokes(*words))
        assert learned.status_code == 200, learned.text
        word = learned.json()["added"][0]
        self.ids = {
            "hand": hand, "word": word["id"], "source": word["source"], "index": 0,
            "photo": self.web.post("/api/photos", content=photo_bytes(), headers={"Content-Type": "image/png"}).json()["id"],
            "device": self.web.get("/api/account/devices").json()["devices"][0]["id"],
        }

    def files(self):
        """Everything this person has stored, by content."""
        return {str(p.relative_to(self.root)): p.read_bytes() for p in self.root.rglob("*")
                if p.is_file() and p.name != ".lock"}


NOBODYS = {
    "hand": "no-such-hand", "word": "abcdef012345", "source": "abcdef01", "index": 0,
    "photo": "0123456789abcdef" * 2, "device": "0123456789abcdef",
}


def _zip():
    import tempfile

    with tempfile.TemporaryDirectory() as td:
        return HandStore(td).create("Imported").export()


WRITE = {"text": "Hello", "page": "card-4x6", "seed": 1}

# One valid request per API route. Each is a function of the ids it should name, so the
# isolation test can swap in somebody else's. Adding a route without a line here fails.
CASES = {
    ("GET", "/api/me"): lambda i: {},
    ("POST", "/api/session"): lambda i: {"json": {"email": "ann@example.com", "password": PASSWORD}},
    ("DELETE", "/api/session"): lambda i: {},
    ("POST", "/api/accounts"): lambda i: {"json": {"email": "new@example.com", "password": PASSWORD, "name": ""}},
    ("POST", "/api/password-reset"): lambda i: {"json": {"token": "x" * 43, "new_password": PASSWORD}},
    ("PATCH", "/api/account"): lambda i: {"json": {"name": "New name"}},
    ("DELETE", "/api/account"): lambda i: {"json": {"password": PASSWORD}},
    ("GET", "/api/account/devices"): lambda i: {},
    ("DELETE", "/api/account/devices/{device}"): lambda i: {},
    ("POST", "/api/link"): lambda i: {"json": {"hand": i["hand"]}},
    ("GET", "/api/hands"): lambda i: {},
    ("POST", "/api/hands"): lambda i: {"json": {"name": "Another"}},
    ("POST", "/api/hands/import"): lambda i: {"content": _zip(), "headers": {"Content-Type": "application/zip"}},
    ("GET", "/api/hands/{hand}"): lambda i: {},
    ("PATCH", "/api/hands/{hand}"): lambda i: {"json": {"name": "Renamed"}},
    ("DELETE", "/api/hands/{hand}"): lambda i: {},
    ("GET", "/api/hands/{hand}/export"): lambda i: {},
    ("GET", "/api/hands/{hand}/specimen.png"): lambda i: {"params": {"text": "Hi"}},
    ("GET", "/api/hands/{hand}/words"): lambda i: {},
    ("GET", "/api/hands/{hand}/words/{word}/ink.png"): lambda i: {},
    ("GET", "/api/hands/{hand}/words/{word}/letter/{index}.png"): lambda i: {},
    ("PATCH", "/api/hands/{hand}/words/{word}"): lambda i: {"json": {"status": "ok"}},
    ("DELETE", "/api/hands/{hand}/words/{word}"): lambda i: {},
    ("DELETE", "/api/hands/{hand}/sources/{source}"): lambda i: {},
    ("GET", "/api/hands/{hand}/prompts"): lambda i: {},
    ("GET", "/api/hands/{hand}/passage"): lambda i: {},
    ("POST", "/api/hands/{hand}/strokes"): lambda i: {"json": strokes("jumps")},
    ("POST", "/api/hands/{hand}/learn"): lambda i: {"json": {"photo": i["photo"], "text": "hello"}},
    ("POST", "/api/photos"): lambda i: {"content": photo_bytes(), "headers": {"Content-Type": "image/png"}},
    ("GET", "/api/photos/{photo}/preview.jpg"): lambda i: {},
    ("POST", "/api/photos/{photo}/text"): lambda i: {"json": {}},
    ("GET", "/api/sheet.pdf"): lambda i: {},
    ("POST", "/api/render"): lambda i: {"json": {**WRITE, "hand": i["hand"]}},
    ("POST", "/api/export"): lambda i: {"json": {**WRITE, "hand": i["hand"], "format": "pdf"}},
}

# Routes that name nothing belonging to an account, so there is nothing to swap.
NAMES_NOTHING = {
    ("GET", "/api/me"), ("POST", "/api/session"), ("DELETE", "/api/session"), ("POST", "/api/accounts"),
    ("POST", "/api/password-reset"), ("PATCH", "/api/account"), ("DELETE", "/api/account"),
    ("GET", "/api/account/devices"), ("GET", "/api/hands"), ("POST", "/api/hands"), ("POST", "/api/hands/import"),
    ("POST", "/api/photos"), ("GET", "/api/sheet.pdf"),
}

# Routes that work before signing in.
SIGNED_OUT = {
    ("GET", "/api/me"), ("POST", "/api/session"), ("DELETE", "/api/session"), ("POST", "/api/accounts"),
    ("POST", "/api/password-reset"),
}


def route_table(app):
    """Every (method, path) the app answers, read from the app itself."""
    found = set()
    for r in app.routes:
        if isinstance(r, Route):
            found |= {(m, r.path.replace(":int", "")) for m in r.methods - {"HEAD"}}
    return found


class Named(dict):
    """Ids that remember which of them a request used."""

    def __init__(self, ids):
        super().__init__(ids)
        self.used = set()

    def __getitem__(self, name):
        self.used.add(name)
        return super().__getitem__(name)


def names_used(case):
    ids = Named(NOBODYS)
    send(None, case, ids)
    return ids.used - {"index"}


def send(web, case, ids, **headers):
    """Make the example request for a route, naming ``ids``."""
    method, path = case
    for name in ids:
        if "{%s}" % name in path:
            path = path.replace("{%s}" % name, str(ids[name]))
    kwargs = CASES[case](ids)
    if web is None:
        return None
    kwargs["headers"] = {**kwargs.get("headers", {}), **headers}
    if "json" in kwargs:  # DELETE takes a body here, which only .request() allows
        kwargs["content"] = json.dumps(kwargs.pop("json"))
        kwargs["headers"].setdefault("Content-Type", "application/json")
    return web.request(method, path, **kwargs)
