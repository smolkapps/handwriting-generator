"""What each route does. Shapes are described in ``docs/studio-api.md``.

A handler gets a ``Call`` that is already checked, signed in and size-limited.
It validates the fields, then uses the call's own store. Anything that costs
real time goes to a worker process.
"""

from __future__ import annotations

import asyncio
import functools
import html
import io
import re
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional, Sequence
from urllib.parse import quote

import segno
from starlette.concurrency import run_in_threadpool
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from .. import photo as photo_reader
from ..errors import HandwritingError
from ..hand import MAX_WORD_LETTERS
from . import jobs
from .accounts import LINK_SECONDS, MAX_PASSWORD, Account, fold_email
from .guards import STATUS, Problem

if TYPE_CHECKING:
    from .app import Call

TEXT_CHARS = 20_000
MAX_WORDS, MAX_STROKES, MAX_POINTS = 20, 400, 6000
FAR = 20_000  # no canvas is larger than this, in CSS pixels
# A written word spans a handful of x-heights; the longest real one seen is ~51.
# Far past that the engine resamples the strokes into an enormous view and burns
# tens of seconds, so a scrawl this stretched is refused before it reaches a worker.
STROKE_SPAN = 256
LEARN, RENDER, QUICK = 45, 30, 10  # seconds a worker may take
READ = 75  # the first time ever, macOS spends half a minute preparing its text reader

# burst, seconds to refill, counted per visitor
SIGN_INS = (20, 600)
SIGN_UPS = (20, 3600)
LINKS = (20, 600)
WRONG_LOGINS = (10, 900)  # counted per email
SLOWED_SECONDS = 4

FOREVER = "private, max-age=31536000, immutable"


# -- who am I ------------------------------------------------------------------


async def me(call: Call) -> Response:
    response = JSONResponse(await _me(call, call.account if call.signed_in else None))
    if call.session and call.token:
        call.sign_in(response, call.token)  # the cookie lasts as long as the session it names
    return response


async def _me(call: Call, account: Optional[Account]) -> Dict[str, Any]:
    config = call.studio.config
    return {
        "mode": config.mode,
        "account": account and {"id": account.id, "email": account.email, "name": account.name},
        "signup": config.signup,
        "features": {"read_photos": _can_read_photos(), "phone_link": config.lan or not config.local},
        "limits": {
            "image_bytes": 30 << 20,
            "text_chars": TEXT_CHARS,
            "storage_bytes": config.limits.total_bytes,
            "storage_used": await call.studio.storage_used(account) if account else 0,
        },
    }


@functools.lru_cache(maxsize=1)
def _can_read_photos() -> bool:
    return photo_reader.can_read_text()


# -- accounts ------------------------------------------------------------------


async def sign_in(call: Call) -> Response:
    email, password = _text(call.body, "email", 254), _text(call.body, "password", MAX_PASSWORD)
    studio, name = call.studio, fold_email(email)
    studio.buckets.require("sign-in", call.visitor, *SIGN_INS)
    # Many wrong guesses at one account make sign-in slower for it, never impossible:
    # refusing would let a stranger lock the owner out.
    if studio.buckets.take("wrong-login", name, *WRONG_LOGINS):
        await asyncio.sleep(SLOWED_SECONDS)
    account = await _checking_password(call, studio.accounts.check_login, email, password)
    studio.buckets.give_back("sign-in", call.visitor, *SIGN_INS)
    studio.buckets.give_back("wrong-login", name, *WRONG_LOGINS)
    return await _signed_in(call, account, 200)


def sign_out(call: Call) -> Response:
    if call.token:
        call.studio.accounts.end_session(call.token)
    return call.sign_out(Response(status_code=204))


async def sign_up(call: Call) -> Response:
    signup = call.studio.config.signup
    if signup == "closed":
        raise Problem(403, "signup_closed", "This studio isn't taking new accounts.")
    email, password = _text(call.body, "email", 254), _text(call.body, "password", MAX_PASSWORD)
    name = _text(call.body, "name", 80, default="")
    invite = None if signup == "open" else _text(call.body, "invite", 100, default="")
    call.studio.buckets.require("sign-up", call.visitor, *SIGN_UPS)
    account = await _checking_password(call, call.studio.accounts.sign_up, email, password, name, invite)
    return await _signed_in(call, account, 201)


async def reset_password(call: Call) -> None:
    token, password = _text(call.body, "token", 100), _text(call.body, "new_password", MAX_PASSWORD)
    call.studio.buckets.require("links", call.visitor, *LINKS)
    await _checking_password(call, call.studio.accounts.reset_password, token, password)


async def update_account(call: Call) -> Response:
    name = _text(call.body, "name", 80, default=None)
    email = _text(call.body, "email", 254, default=None)
    new_password = _text(call.body, "new_password", MAX_PASSWORD, default=None)
    account, accounts = call.account, call.studio.accounts
    if email is not None and fold_email(email) == account.email:
        email = None  # a form that sends every field isn't asking to change them all
    if email is not None or new_password is not None:
        password = _text(call.body, "password", MAX_PASSWORD)
        await _checking_password(call, accounts.check_password, account.id, password)
    changed = await _checking_password(call, accounts.update, account.id, name, email, new_password)
    if new_password is not None:  # every session is gone, this device's included
        return await _signed_in(call, changed, 200)
    return JSONResponse(await _me(call, changed))


async def delete_account(call: Call) -> Response:
    password = _text(call.body, "password", MAX_PASSWORD)
    accounts = call.studio.accounts
    await _checking_password(call, accounts.check_password, call.account.id, password)
    await run_in_threadpool(accounts.delete, call.account.id)
    return call.sign_out(Response(status_code=204))


def list_devices(call: Call) -> Dict[str, Any]:
    return {"devices": [
        {
            "id": d["id"], "label": d["label"], "current": d["id"] == call.session,
            "last_seen": datetime.fromtimestamp(d["last_seen"], timezone.utc).isoformat(timespec="milliseconds"),
        }
        for d in call.studio.accounts.devices(call.account.id)
    ]}


def remove_device(call: Call) -> None:
    call.studio.accounts.remove_device(call.account.id, call.path["device"])


async def _checking_password(call: Call, work: Callable[..., Any], *args: Any) -> Any:
    """Password checks are slow on purpose, so only so many visitors may be running one."""
    with call.studio.logins.hold(call.visitor):
        return await run_in_threadpool(work, *args)


async def _signed_in(call: Call, account: Account, status: int) -> Response:
    token = await run_in_threadpool(
        call.studio.accounts.start_session, account.id, _device(call), replacing=call.token)
    return call.sign_in(JSONResponse(await _me(call, account), status), token)


def _device(call: Call) -> str:
    agent = call.request.headers.get("user-agent", "")
    devices = (
        ("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android device"), ("CrOS", "Chromebook"),
        ("Windows", "Windows computer"), ("Macintosh", "Mac"), ("Linux", "Linux computer"),
    )
    browsers = (("Edg", "Edge"), ("Firefox", "Firefox"), ("FxiOS", "Firefox"), ("Chrome", "Chrome"),
                ("CriOS", "Chrome"), ("Safari", "Safari"))
    device = next((label for mark, label in devices if mark in agent), "Unknown device")
    browser = next((label for mark, label in browsers if mark in agent), "")
    return f"{browser} on {device}" if browser else device


# -- another device ------------------------------------------------------------


def make_link(call: Call) -> Dict[str, Any]:
    config = call.studio.config
    if config.local and not config.lan:
        raise Problem(409, "phone_link_off", "Other devices can't reach this studio. Restart it with --lan.")
    hand = _text(call.body, "hand", 64, default=None)
    way = _choice(call.body, "to", ("screen", "paper", "existing"), "screen")
    if hand is not None:
        call.store.open(hand)
    where = f"#/hands/{quote(hand)}/add/{way}" if hand else ""
    token = call.studio.accounts.new_token("link", LINK_SECONDS, call.account.id, where)
    url = f"{config.base_url()}/link/{token}"
    svg = io.BytesIO()  # with its namespace, so it also works as the source of an <img>
    segno.make(url, error="m").save(svg, kind="svg", scale=4, border=3, light="#fff", xmldecl=False, nl=False)
    return {"url": url, "qr_svg": svg.getvalue().decode(), "expires_in": LINK_SECONDS}


def link_page(call: Call) -> Response:
    """Show a button that spends the link, and press it from a script.

    Chat apps open links to draw previews. They only ever fetch, so opening the
    page must not use up the token. Someone already signed in has to press the
    button themselves: a link from a stranger shouldn't quietly swap their account.
    """
    script = "" if call.signed_in else '<script src="/link.js" defer></script>'
    return _page(
        "Open the studio on this device?",
        f'<form method="post"><button>Open the studio</button></form>{script}', 200,
    )


def link_script(_request: Any) -> Response:
    # Some previewers run scripts, but not in a page anyone can see.
    return Response(
        'const open = () => document.visibilityState === "visible" && document.forms[0].submit();\n'
        'document.addEventListener("visibilitychange", open, { once: true });\nopen();\n',
        media_type="text/javascript",
    )


def use_link(call: Call) -> Response:
    call.studio.buckets.require("links", call.visitor, *LINKS)
    used = call.studio.accounts.use_link(call.path["token"], _device(call), call.token)
    if used is None:
        raise Problem(410, "bad_link", "This link has expired or was already used. Make a new one in the studio.")
    session, where = used
    return call.sign_in(RedirectResponse(f"/{where or ''}", 303, {"Cache-Control": "no-store"}), session)


def link_refused(exc: HandwritingError) -> Response:
    status = exc.status if isinstance(exc, Problem) else STATUS.get(exc.code, 400)
    response = _page("This link can't be used", f"<p>{html.escape(str(exc))}</p>", status)
    if getattr(exc, "retry_after", None):
        response.headers["Retry-After"] = str(exc.retry_after)
    return response


def _page(title: str, content: str, status: int) -> Response:
    return HTMLResponse(
        f'<!doctype html><html lang="en"><meta charset="utf-8"><title>{title}</title>'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<meta name="color-scheme" content="light dark"><meta name="robots" content="noindex">'
        '<link rel="stylesheet" href="/css/base.css">'
        f'<main class="notice"><h1>{title}</h1>{content}</main></html>',
        status,
        # Under no-referrer, browsers send "Origin: null" with a form, and over plain
        # http on a home network that header is all there is to check.
        {"Cache-Control": "no-store", "Referrer-Policy": "same-origin"},
    )


# -- hands ---------------------------------------------------------------------


async def list_hands(call: Call) -> Dict[str, Any]:
    return {"hands": await _quick(call, jobs.summaries, call.store)}


def create_hand(call: Call) -> Response:
    b = call.body
    hand = call.store.create(
        _text(b, "name", 200), writer=_text(b, "writer", 200, default=""),
        side=_text(b, "side", 20, default=""), style=_text(b, "style", 20, default=""),
    )
    return JSONResponse(jobs.summary(call.store, hand), 201)


async def show_hand(call: Call) -> Dict[str, Any]:
    return await _quick(call, jobs.detail, call.store, call.path["hand"])


def update_hand(call: Call) -> Dict[str, Any]:
    changes = {k: _text(call.body, k, 200, default=None) for k in ("name", "writer", "side", "style")}
    hand = call.store.open(call.path["hand"])
    hand.update_info(**changes)
    return jobs.summary(call.store, hand)


def delete_hand(call: Call) -> None:
    call.store.delete(call.path["hand"])


async def export_hand(call: Call) -> Response:
    data = await _heavy(call, RENDER, jobs.export_hand, call.store, call.path["hand"])
    return _download(data, "application/zip", f"{call.path['hand']}.zip")


async def import_hand(call: Call) -> Response:
    return JSONResponse(await _heavy(call, RENDER, jobs.import_hand, call.store, call.body), 201)


async def specimen(call: Call) -> Response:
    text = _prose(_text(call.request.query_params, "text", 200)).strip()
    if not text:
        raise HandwritingError("Give some text to show.")
    height, ink = _query_int(call, "height", 64, 16, 400), _ink(call.request.query_params, "#000000")
    png, revision = await _quick(call, jobs.specimen, call.store, call.path["hand"], text, height, ink)
    return _revisioned(call, png, revision)


# -- words ---------------------------------------------------------------------


async def list_words(call: Call) -> Dict[str, Any]:
    query = call.request.query_params
    status, letter = _choice(query, "status", ("", "ok", "review"), ""), _text(query, "letter", 1, default="")
    offset, limit = _query_int(call, "offset", 0, 0, 10 ** 6), _query_int(call, "limit", 60, 1, 200)
    return await _quick(call, jobs.words, call.store, call.path["hand"], status, letter, offset, limit)


async def word_ink(call: Call) -> Response:
    png = await _quick(call, jobs.word_ink, call.store, call.path["hand"], call.path["word"])
    return _png(png, {"Cache-Control": FOREVER})


async def letter(call: Call) -> Response:
    png, revision = await _quick(
        call, jobs.letter, call.store, call.path["hand"], call.path["word"], call.path["index"],
    )
    return _revisioned(call, png, revision)


async def edit_word(call: Call) -> Dict[str, Any]:
    body = call.body
    text = _text(body, "text", MAX_WORD_LETTERS, default=None)
    if text is not None:
        text = _one_word(text)
    cuts = None
    if body.get("cuts") is not None:
        cuts = [_number(c, "cuts", -FAR, FAR) for c in _list(body["cuts"], "cuts", MAX_WORD_LETTERS + 1)]
    if text is None and cuts is None and _choice(body, "status", ("ok",), None) is None:
        raise HandwritingError("Send new cuts, new text, or a status of ok.")
    return await _quick(call, jobs.edit_word, call.store, call.path["hand"], call.path["word"], cuts, text)


def delete_word(call: Call) -> None:
    call.store.open(call.path["hand"]).remove_word(call.path["word"])


def delete_source(call: Call) -> Dict[str, Any]:
    return {"removed": call.store.open(call.path["hand"]).remove_source(call.path["source"])}


# -- adding writing ------------------------------------------------------------


async def next_prompts(call: Call) -> Dict[str, Any]:
    count, longest = _query_int(call, "count", 8, 1, 50), _query_int(call, "max_letters", 12, 1, MAX_WORD_LETTERS)
    skip = _text(call.request.query_params, "skip", 4000, default="").split()
    return {"words": await _quick(call, jobs.next_words, call.store, call.path["hand"], count, skip, longest)}


async def passage(call: Call) -> Dict[str, Any]:
    return {"lines": await _quick(call, jobs.passage, call.store, call.path["hand"])}


async def learn_strokes(call: Call) -> Dict[str, Any]:
    source = _text(call.body, "source", 32, default=None)
    words = await run_in_threadpool(_stroke_words, call.body)
    return await _heavy(call, LEARN, jobs.learn_strokes, call.store, call.path["hand"], words, source)


async def add_photo(call: Call) -> Dict[str, Any]:
    jpeg, width, height = await _heavy(call, QUICK, jobs.photo_preview, call.body)
    photo_id = await run_in_threadpool(call.photos.add, call.body, jpeg)
    return {"id": photo_id, "width": width, "height": height}


def photo_preview(call: Call) -> Response:
    return Response(call.photos.preview(call.path["photo"]), media_type="image/jpeg")


async def photo_text(call: Call) -> Dict[str, Any]:
    crop, turn = _area(call.body)
    return {"text": await _heavy(call, READ, jobs.photo_text, call.photos, call.path["photo"], crop, turn)}


async def learn_photo(call: Call) -> Dict[str, Any]:
    body, photo_id = call.body, _text(call.body, "photo", 64)
    where = (call.store, call.photos, call.path["hand"], photo_id)
    if _flag(body, "sheet"):
        result = await _heavy(call, LEARN, jobs.learn_sheet, *where)
    else:
        text = _prose(_text(body, "text", TEXT_CHARS))
        result = await _heavy(call, LEARN, jobs.learn_photo, *where, text, *_area(body))
    if result["added"]:  # otherwise they may want to correct the text and try again
        await run_in_threadpool(call.photos.delete, photo_id)
    return result


async def sheet(call: Call) -> Response:
    style = _choice(call.request.query_params, "style", ("print", "cursive"), "print")
    return _download(await _quick(call, jobs.sheet_pdf, style), "application/pdf", "handwriting-sheet.pdf")


# -- writing -------------------------------------------------------------------


async def render(call: Call) -> Response:
    page = _whole(call.body.get("page_index", 0), "page_index", 0, jobs.MAX_PAGES - 1)
    png, pages = await _heavy(call, RENDER, jobs.preview, call.store, *_writing(call.body), page)
    return _png(png, {"X-Page-Count": str(pages)})


async def export(call: Call) -> Response:
    fmt = _choice(call.body, "format", ("pdf", "png"), None)
    if fmt is None:
        raise HandwritingError("Choose a format: pdf, png.")
    page = _whole(call.body.get("page_index", 0), "page_index", 0, jobs.MAX_PAGES - 1)
    data = await _heavy(call, RENDER, jobs.export, call.store, *_writing(call.body), fmt, page)
    return _download(data, "application/pdf" if fmt == "pdf" else "image/png", f"handwriting.{fmt}")


def _writing(body: Dict[str, Any]) -> tuple:
    """The hand, text and options shared by render and export. The engine checks the ranges."""
    options: Dict[str, Any] = {k: _text(body, k, 20) for k in ("page", "paper") if body.get(k) is not None}
    options["ink"] = _ink(body, "#1b2a6b")
    for k in ("size", "variation", "line_spacing", "margin"):
        if body.get(k) is not None:
            options[k] = _number(body[k], k, -1000, 1000)
    if body.get("seed") is not None:
        options["seed"] = _whole(body["seed"], "seed", 0, 2 ** 32 - 1)
    options["transparent"] = _flag(body, "transparent")
    return _text(body, "hand", 64, default=None), _prose(_text(body, "text", TEXT_CHARS)), options


# -- workers and responses -----------------------------------------------------


async def _heavy(call: Call, seconds: float, job: Callable[..., Any], *args: Any) -> Any:
    return await call.studio.heavy.run(call.account.id, seconds, job, *args)


async def _quick(call: Call, job: Callable[..., Any], *args: Any) -> Any:
    return await call.studio.quick.run(call.account.id, QUICK, job, *args)


def _png(data: bytes, headers: Optional[Dict[str, str]] = None) -> Response:
    return Response(data, media_type="image/png", headers=headers)


def _revisioned(call: Call, png: bytes, revision: int) -> Response:
    """Cache for good only when the address names exactly this revision."""
    current = call.request.query_params.get("v") == str(revision)
    return _png(png, {"Cache-Control": FOREVER} if current else None)


def _download(data: bytes, kind: str, filename: str) -> Response:
    return Response(data, media_type=kind, headers={"Content-Disposition": f'attachment; filename="{filename}"'})


# -- checking fields -----------------------------------------------------------


_REQUIRED: Any = object()


def _text(source: Any, name: str, longest: int, default: Any = _REQUIRED) -> Any:
    value, called = source.get(name), f"The {name.replace('_', ' ')}"
    if value is None:
        if default is _REQUIRED:
            raise HandwritingError(f"{called} is missing.")
        return default
    if not isinstance(value, str):
        raise HandwritingError(f"{called} must be text.")
    if len(value) > longest:
        raise HandwritingError(f"{called} can be at most {longest:,} characters.")
    if any("\ud800" <= c <= "\udfff" for c in value):  # half an emoji, which can't be stored
        raise HandwritingError(f"{called} contains a broken character.")
    return value


def _prose(text: str) -> str:
    """Drop invisible control characters that come along when pasting."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return "".join(c for c in text if c >= " " and c != "\x7f" or c in "\n\t")


def _one_word(text: str) -> str:
    text = text.strip()
    if not text or not text.isprintable() or any(c.isspace() for c in text):
        raise HandwritingError("Each word needs text, without spaces.")
    return text


def _choice(source: Any, name: str, choices: Sequence[str], default: Any) -> Any:
    value = source.get(name)
    if value is None:
        return default
    if value not in choices:
        raise HandwritingError(f"{name} must be one of: {', '.join(c for c in choices if c)}.")
    return value


def _flag(body: Dict[str, Any], name: str) -> bool:
    value = body.get(name)
    if value is not None and not isinstance(value, bool):
        raise HandwritingError(f"{name} must be true or false.")
    return bool(value)


def _number(value: Any, name: str, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise HandwritingError(f"{name} must be a number.")
    if not low <= value <= high:  # also false for infinity and NaN
        raise HandwritingError(f"{name} must be from {low:g} to {high:g}.")
    return float(value)


def _whole(value: Any, name: str, low: int, high: int) -> int:
    whole = isinstance(value, int) or isinstance(value, float) and value.is_integer()
    if isinstance(value, bool) or not whole:
        raise HandwritingError(f"{name} must be a whole number.")
    if not low <= value <= high:
        raise HandwritingError(f"{name} must be from {low} to {high}.")
    return int(value)


def _query_int(call: Call, name: str, default: int, low: int, high: int) -> int:
    value = call.request.query_params.get(name)
    if value is None:
        return default
    if not re.fullmatch(r"-?[0-9]{1,12}", value):
        raise HandwritingError(f"{name} must be a whole number.")
    return _whole(int(value), name, low, high)


def _list(value: Any, name: str, most: int) -> List[Any]:
    if not isinstance(value, list):
        raise HandwritingError(f"{name} must be a list.")
    if len(value) > most:
        raise HandwritingError(f"{name} can have at most {most:,} entries.")
    return value


def _ink(source: Any, default: str) -> str:
    ink = _text(source, "ink", 7, default=default)
    if not re.fullmatch(r"#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})", ink):
        raise HandwritingError("ink must be a colour like #1b2a6b.")
    return ink


def _area(body: Dict[str, Any]) -> tuple:
    turn = _whole(body.get("turn") or 0, "turn", 0, 270)
    if turn % 90:
        raise HandwritingError("turn must be 0, 90, 180 or 270.")
    if body.get("crop") is None:
        return None, turn
    crop = [_number(v, "crop", 0, 1) for v in _list(body["crop"], "crop", 4)]
    if len(crop) != 4 or crop[0] >= crop[2] or crop[1] >= crop[3]:
        raise HandwritingError("crop must be [left, top, right, bottom], as fractions of the photo.")
    return crop, turn


def _stroke_words(body: Dict[str, Any]) -> List[Dict[str, Any]]:
    words = _list(body.get("words"), "words", MAX_WORDS)
    if not words:
        raise HandwritingError("words is empty.")
    return [_stroke_word(w) for w in words]


def _stroke_word(word: Any) -> Dict[str, Any]:
    if not isinstance(word, dict):
        raise HandwritingError("Each entry in words must be an object.")
    strokes = _list(word.get("strokes"), "strokes", MAX_STROKES)
    if sum(len(s) for s in strokes if isinstance(s, list)) > MAX_POINTS:
        raise HandwritingError(f"A word can have at most {MAX_POINTS:,} points.")
    x_height = _number(word.get("x_height"), "x_height", 2, 4000)
    drawn = [[_point(p) for p in _list(s, "Each stroke", MAX_POINTS)] for s in strokes]
    _not_too_stretched(drawn, x_height)
    return {
        "text": _one_word(_text(word, "text", MAX_WORD_LETTERS)),
        "baseline": _number(word.get("baseline"), "baseline", -FAR, FAR),
        "x_height": x_height,
        "pen": _number(word.get("pen"), "pen", 0.1, 200),
        "strokes": drawn,
    }


def _not_too_stretched(strokes: List[List[List[float]]], x_height: float) -> None:
    xs = [p[0] for s in strokes for p in s]
    if not xs:
        return  # no points at all is handled later as "nothing was written"
    ys = [p[1] for s in strokes for p in s]
    if max(max(xs) - min(xs), max(ys) - min(ys)) > STROKE_SPAN * x_height:
        raise HandwritingError("Those strokes are spread too far apart for their size.")


def _point(point: Any) -> List[float]:
    if not isinstance(point, list) or len(point) != 4:
        raise HandwritingError("Each point must be [x, y, milliseconds, pressure].")
    x, y, ms, pressure = point
    return [
        _number(x, "x", -FAR, FAR), _number(y, "y", -FAR, FAR),
        _number(ms, "milliseconds", 0, 1e9), _number(pressure, "pressure", 0, 1),
    ]
