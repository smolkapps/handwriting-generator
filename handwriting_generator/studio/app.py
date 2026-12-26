"""Builds the web app: routes, request checks, error mapping, response headers.

Every request takes the same path: check where it came from, work out whose it
is, read the body under a cap, then hand a ``Call`` to a function in ``api``.
The call carries a store and a photo box made for that one account, which is
the only way a handler can reach any handwriting.
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import ipaddress
import json
import logging
import mimetypes
import re
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Dict, List, Optional, Sequence, Tuple, Union

import anyio
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import MutableHeaders
from starlette.exceptions import HTTPException
from starlette.middleware import Middleware
from starlette.requests import ClientDisconnect, Request
from starlette.responses import JSONResponse, PlainTextResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from ..errors import HandwritingError
from ..hand import HandStore, Limits
from . import api, jobs, site
from .accounts import SESSION_SECONDS, Account, Accounts
from .guards import STATUS, Buckets, Problem, Slots
from .photos import PhotoBox
from .work import WorkPool, cpu_count, describe

log = logging.getLogger("handwriting.studio")

STATIC = Path(__file__).with_name("static")

JSON_BYTES = 6 << 20
SIGNED_OUT_BYTES = 16 << 10  # nobody needs more than this to sign in
IMAGE_BYTES = 30 << 20
ARCHIVE_BYTES = 64 << 20
BODY_SECONDS = 300
SWEEP_SECONDS = 300
COUNTING = 60  # seconds, for an account with hundreds of thousands of words on a slow disk

_SAFE = ("GET", "HEAD")
_LOCAL_HOST = re.compile(r"(localhost|127\.0\.0\.1|\[::1\])(:[0-9]+)?", re.IGNORECASE)
_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
        "manifest-src 'self'; font-src 'self'; img-src 'self' blob: data:; "
        "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Permissions-Policy": (
        "accelerometer=(), autoplay=(), camera=(), display-capture=(), geolocation=(), gyroscope=(), "
        "hid=(), magnetometer=(), microphone=(), midi=(), payment=(), serial=(), usb=()"
    ),
}

# Windows takes these from the registry, where other programs sometimes break them.
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("application/manifest+json", ".webmanifest")


@dataclass(frozen=True)
class Config:
    data: Path
    mode: str = "local"  # or "accounts"
    signup: str = "closed"  # or "invite", "open"
    lan: bool = False
    base_url: Callable[[], str] = lambda: "http://127.0.0.1:8765"  # what other devices should open
    origin: Optional[str] = None  # the only origin people use, when it is known
    proxies: Tuple[Any, ...] = ()  # networks whose X-Forwarded headers are believed
    limits: Limits = field(default_factory=Limits)

    @property
    def local(self) -> bool:
        return self.mode == "local"


class Studio:
    """What handlers share: configuration, accounts, workers and rate limits."""

    def __init__(
        self, config: Config, *, accounts: Optional[Accounts] = None, buckets: Optional[Buckets] = None,
        heavy: Optional[WorkPool] = None, quick: Optional[WorkPool] = None,
    ) -> None:
        cores = cpu_count()
        size = max(1, min(cores - 1, 16))
        self.config = config
        self.accounts = accounts or Accounts(config.data)
        self.buckets = buckets or Buckets()
        # Learning and rendering can take many seconds, so the small images a page is made of
        # get workers of their own and never wait behind them.
        # With several people here, one worker is always left for someone else.
        self.heavy = heavy or WorkPool(
            size, per_account=4, waiting=4 * size, share=size if config.local else size - 1)
        self.quick = quick or WorkPool(max(1, min(cores // 2, 4)), per_account=200, waiting=800)
        self.uploads = Slots(per_key=3, total=16)  # bodies held in memory
        self.logins = Slots(per_key=4, total=24)   # each may wait for a password check
        self.local_account = self.accounts.ensure_local() if config.local else None
        self._stored: Dict[str, Tuple[float, int]] = {}  # account: (good until, bytes)

    def store(self, account: Account) -> HandStore:
        return HandStore(self.accounts.folder(account.id), self.config.limits)

    def photos(self, account: Account) -> PhotoBox:
        return PhotoBox(self.accounts.folder(account.id))

    async def storage_used(self, account: Account) -> int:
        """Bytes of handwriting. Counting a full account's files takes seconds, so
        the longer a count took, the longer it is reused."""
        began = time.monotonic()
        good_until, used = self._stored.get(account.id, (0.0, 0))
        if began >= good_until:
            used = await self.quick.run(account.id, COUNTING, jobs.storage_used, self.store(account))
            if len(self._stored) > 10_000:
                self._stored.clear()
            self._stored[account.id] = (began + 20 * (time.monotonic() - began), used)
        return used

    def sweep(self) -> None:
        for folder in self.accounts.sweep():
            PhotoBox(folder).sweep()
            HandStore(folder).sweep()


class Call:
    """One checked request, and everything its handler is allowed to touch."""

    def __init__(self, request: Request, studio: Studio, account: Optional[Account], session: Optional[str]) -> None:
        self.request, self.studio, self.session = request, studio, session
        self.body: Any = None
        self._account = account

    @property
    def signed_in(self) -> bool:
        return self._account is not None

    @property
    def account(self) -> Account:
        if self._account is None:
            raise Problem(401, "signed_out", "Sign in to continue.")
        return self._account

    @property
    def store(self) -> HandStore:
        return self.studio.store(self.account)

    @property
    def photos(self) -> PhotoBox:
        return self.studio.photos(self.account)

    @property
    def path(self) -> Dict[str, str]:
        return self.request.path_params

    @property
    def visitor(self) -> str:
        """Who to count for rate limits. One home or phone holds a whole IPv6 /64."""
        ip = _address(self.request)
        if ip is None:
            return "unknown"
        return str(ipaddress.ip_network((ip, 64), strict=False)) if ip.version == 6 else str(ip)

    @property
    def token(self) -> Optional[str]:
        return self.request.cookies.get(self._cookie)

    @property
    def _cookie(self) -> str:
        # The prefix makes browsers refuse a cookie planted by a neighbouring subdomain.
        return "__Host-studio" if is_https(self.request, self.studio.config) else "studio"

    def sign_in(self, response: Response, token: str) -> Response:
        response.set_cookie(
            self._cookie, token, max_age=SESSION_SECONDS, path="/", httponly=True, samesite="lax",
            secure=is_https(self.request, self.studio.config),
        )
        return response

    def sign_out(self, response: Response) -> Response:
        response.delete_cookie(
            self._cookie, path="/", httponly=True, samesite="lax",
            secure=is_https(self.request, self.studio.config),
        )
        return response


@dataclass(frozen=True)
class Raw:
    """A body that is a file rather than JSON."""

    types: Tuple[str, ...]
    cap: int
    wrong: str


_IMAGE = Raw(
    ("image/", "application/pdf"), IMAGE_BYTES, "Send one photo or PDF.",
)
_ARCHIVE = Raw(
    ("application/zip", "application/x-zip-compressed"), ARCHIVE_BYTES, "Send an exported handwriting (.zip).",
)

# burst, seconds to refill
LEARNING = ("learn", 150, 300)  # writing on screen saves every word, one every few seconds
UPLOADING = ("upload", 30, 300)
RENDERING = ("render", 90, 45)
LINKING = ("link", 20, 600)
PASSWORDS = ("password", 10, 600)


def _table() -> List[Route]:
    word = "/api/hands/{hand}/words/{word}"
    return [
        _api("GET", "/api/me", api.me, signed_out=True),

        _api("POST", "/api/session", api.sign_in, body="json", signed_out=True, accounts_only=True),
        _api("DELETE", "/api/session", api.sign_out, signed_out=True),
        _api("POST", "/api/accounts", api.sign_up, body="json", signed_out=True, accounts_only=True),
        _api("POST", "/api/password-reset", api.reset_password, body="json", signed_out=True, accounts_only=True),
        _api("PATCH", "/api/account", api.update_account, body="json", accounts_only=True, rate=PASSWORDS),
        _api("DELETE", "/api/account", api.delete_account, body="json", accounts_only=True, rate=PASSWORDS),
        _api("GET", "/api/account/devices", api.list_devices),
        _api("DELETE", "/api/account/devices/{device}", api.remove_device),
        _api("POST", "/api/link", api.make_link, body="json", rate=LINKING),

        _api("GET", "/api/hands", api.list_hands),
        _api("POST", "/api/hands", api.create_hand, body="json"),
        _api("POST", "/api/hands/import", api.import_hand, body=_ARCHIVE, rate=UPLOADING),
        _api("GET", "/api/hands/{hand}", api.show_hand),
        _api("PATCH", "/api/hands/{hand}", api.update_hand, body="json"),
        _api("DELETE", "/api/hands/{hand}", api.delete_hand),
        _api("GET", "/api/hands/{hand}/export", api.export_hand),
        _api("GET", "/api/hands/{hand}/specimen.png", api.specimen),

        _api("GET", "/api/hands/{hand}/words", api.list_words),
        _api("GET", f"{word}/ink.png", api.word_ink),
        _api("GET", f"{word}/letter/{{index:int}}.png", api.letter),
        _api("PATCH", word, api.edit_word, body="json"),
        _api("DELETE", word, api.delete_word),
        _api("DELETE", "/api/hands/{hand}/sources/{source}", api.delete_source),

        _api("GET", "/api/hands/{hand}/prompts", api.next_prompts),
        _api("GET", "/api/hands/{hand}/passage", api.passage),
        _api("POST", "/api/hands/{hand}/strokes", api.learn_strokes, body="json", rate=LEARNING),
        _api("POST", "/api/hands/{hand}/learn", api.learn_photo, body="json", rate=LEARNING),
        _api("POST", "/api/photos", api.add_photo, body=_IMAGE, rate=UPLOADING),
        _api("GET", "/api/photos/{photo}/preview.jpg", api.photo_preview),
        _api("POST", "/api/photos/{photo}/text", api.photo_text, body="json", rate=LEARNING),
        _api("GET", "/api/sheet.pdf", api.sheet),

        _api("POST", "/api/render", api.render, body="json", rate=RENDERING),
        _api("POST", "/api/export", api.export, body="json", rate=RENDERING),

        Route("/link.js", api.link_script, methods=["GET"]),
        _api("GET", "/link/{token}", api.link_page, signed_out=True, page=True),
        _api("POST", "/link/{token}", api.use_link, signed_out=True, page=True),
    ]


def create_app(studio: Studio) -> Starlette:
    static = StaticFiles(directory=STATIC, check_dir=False) if STATIC.is_dir() else None

    async def index(request: Request) -> Response:
        if static is None or not (STATIC / "index.html").is_file():
            return PlainTextResponse("The studio is running, but its web pages aren't installed.\n")
        return await site.studio_shell(request, STATIC / "index.html")

    @contextlib.asynccontextmanager
    async def lifespan(_app: Starlette) -> AsyncIterator[None]:
        studio.heavy.warm(jobs.ready)
        studio.quick.warm(jobs.ready)
        sweeper = asyncio.create_task(_sweep_forever(studio))
        try:
            yield
        finally:
            sweeper.cancel()
            await run_in_threadpool(studio.heavy.close)
            await run_in_threadpool(studio.quick.close)

    app = Starlette(
        routes=[
            *_table(), Route("/", index), Route("/index.html", index),
            *site.public_routes(studio.config.origin), *([Mount("/", static)] if static else []),
        ],
        middleware=[Middleware(_Shell, config=studio.config)],
        exception_handlers={HTTPException: _http_error},
        lifespan=lifespan,
    )
    app.router.redirect_slashes = False  # its redirects would repeat whatever Host was sent
    app.state.studio = studio
    return app


async def _sweep_forever(studio: Studio) -> None:
    while True:
        try:
            await run_in_threadpool(studio.sweep)
        except Exception as exc:
            _log_failure(exc)
        await asyncio.sleep(SWEEP_SECONDS)


# -- one request ---------------------------------------------------------------


def _api(
    method: str, path: str, handler: Callable[[Call], Any], *, body: Union[None, str, Raw] = None,
    signed_out: bool = False, accounts_only: bool = False, page: bool = False,
    rate: Optional[Tuple[str, int, int]] = None,
) -> Route:
    """A route with its checks. ``page`` marks the two a browser opens directly instead of fetching."""

    async def answer(request: Request) -> Response:
        studio: Studio = request.app.state.studio
        _check_origin(request, studio.config, page)
        if accounts_only and studio.config.local:
            raise Problem(404, "not_found", "This studio runs on one computer and has no accounts.")
        call = await run_in_threadpool(_identify, request, studio)
        if not signed_out:
            account = call.account  # refuses here, before any of the body is read
            if rate:
                studio.buckets.require(rate[0], account.id, *rate[1:])
        if isinstance(body, Raw):
            _check_type(request, body)
            with studio.uploads.hold(call.account.id):
                call.body = await _read(request, body.cap)
                return _respond(await _invoke(handler, call))
        if body == "json":
            if _media_type(request) != "application/json":
                raise Problem(415, "wrong_type", "Send this as application/json.")
            data = await _read(request, SIGNED_OUT_BYTES if signed_out else JSON_BYTES)
            call.body = await run_in_threadpool(_parse, data)
        return _respond(await _invoke(handler, call))

    async def endpoint(request: Request) -> Response:
        try:
            return await answer(request)
        except ClientDisconnect:
            return Response(status_code=400)
        except HandwritingError as exc:
            return api.link_refused(exc) if page else error_response(exc)
        except Exception as exc:
            return _our_fault(exc)

    endpoint.__name__ = handler.__name__
    return Route(path, endpoint, methods=[method])


async def _invoke(handler: Callable[[Call], Any], call: Call) -> Any:
    if inspect.iscoroutinefunction(handler):
        return await handler(call)
    return await run_in_threadpool(handler, call)


def _respond(result: Any) -> Response:
    if isinstance(result, Response):
        return result
    return Response(status_code=204) if result is None else JSONResponse(result)


def _identify(request: Request, studio: Studio) -> Call:
    """Whose request this is. Only someone at this computer may skip signing in, and only in local mode."""
    if studio.config.local and at_this_computer(request):
        return Call(request, studio, studio.local_account, None)
    call = Call(request, studio, None, None)
    session = studio.accounts.session(call.token)
    return Call(request, studio, session.account, session.id) if session else call


def at_this_computer(request: Request) -> bool:
    """True only for a browser on this machine that opened the studio by a local name.

    A web page elsewhere can point its own domain at 127.0.0.1, which the Host
    header gives away. A tunnel or proxy on this machine also connects from
    127.0.0.1, on behalf of someone else, and says so in a forwarding header.
    """
    ip = _address(request)
    if ip is None or not ip.is_loopback:
        return False
    if not _LOCAL_HOST.fullmatch(request.headers.get("host", "")):
        return False
    return not any(
        h in ("forwarded", "via", "true-client-ip", "fastly-client-ip", "fly-client-ip")
        or h.startswith(("x-forwarded", "x-real-", "x-original-", "x-client-", "x-cluster-", "cf-", "tailscale-"))
        for h in request.headers.keys()
    )


def _check_origin(request: Request, config: Config, page: bool) -> None:
    refused = Problem(403, "cross_origin", "That request came from another website, so it was refused.")
    site = request.headers.get("sec-fetch-site")
    if request.method in _SAFE:
        # Another site could otherwise make this browser render things here, unseen.
        if not page and site not in (None, "same-origin", "none"):
            raise refused
        return
    if not page and request.headers.get("x-studio") != "1":  # a form on another site can't set this
        raise Problem(403, "cross_origin", "That request is missing the X-Studio header.")
    if site is not None:
        if site != "same-origin":
            raise refused
        return
    own = config.origin or f"{request.url.scheme}://{request.headers.get('host', '')}"
    if request.headers.get("origin", "").lower() != own.lower():
        raise refused


def is_https(request: Request, config: Config) -> bool:
    return request.url.scheme == "https" or (config.origin or "").startswith("https:")


def _address(request: Request) -> Any:
    return _parse_ip(request.client.host if request.client else "")


def _parse_ip(text: str) -> Any:
    try:
        ip = ipaddress.ip_address(text.strip())
    except ValueError:
        return None
    return getattr(ip, "ipv4_mapped", None) or ip


# -- bodies --------------------------------------------------------------------


def _media_type(request: Request) -> str:
    return request.headers.get("content-type", "").partition(";")[0].strip().lower()


def _check_type(request: Request, raw: Raw) -> None:
    # Browsers send no useful type for files they don't know, such as HEIC on Windows.
    kind = _media_type(request)
    if kind not in ("", "application/octet-stream") and not kind.startswith(raw.types):
        raise Problem(415, "wrong_type", raw.wrong)


async def _read(request: Request, cap: int) -> bytes:
    """Read the body, giving up as soon as it passes ``cap`` whatever its headers claimed."""
    size = f"{cap >> 20} MB" if cap >= 1 << 20 else f"{cap >> 10} KB"
    too_large = Problem(413, "too_large", f"That's too large. The most is {size}.")
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared[:20]) > cap:
        raise too_large
    data = bytearray()
    try:
        with anyio.fail_after(BODY_SECONDS):
            async for chunk in request.stream():
                if len(data) + len(chunk) > cap:
                    raise too_large
                data += chunk
    except TimeoutError:
        raise Problem(408, "too_slow", "The upload took too long. Try again on a better connection.") from None
    return bytes(data)


def _parse(data: bytes) -> Dict[str, Any]:
    def refuse(_name: str) -> None:
        raise ValueError("not JSON")  # NaN and Infinity, which Python would accept

    try:
        body = json.loads(data, parse_constant=refuse)
    except (ValueError, RecursionError):
        raise Problem(400, "invalid", "That request isn't valid JSON.") from None
    if not isinstance(body, dict):
        raise Problem(400, "invalid", "Send a JSON object.")
    return body


# -- errors --------------------------------------------------------------------


def error_response(exc: HandwritingError) -> Response:
    status = exc.status if isinstance(exc, Problem) else STATUS.get(exc.code, 400)
    headers = {}
    if getattr(exc, "retry_after", None):
        headers["Retry-After"] = str(exc.retry_after)
    if status in (408, 413):
        headers["Connection"] = "close"  # the rest of the body is still on its way
    return JSONResponse({"error": {"code": exc.code, "message": str(exc)}}, status, headers)


def _our_fault(exc: BaseException) -> Response:
    message = f"Something went wrong on our side. ({_log_failure(exc)})"
    return JSONResponse({"error": {"code": "server", "message": message}}, 500)


def _log_failure(exc: BaseException) -> str:
    failure = secrets.token_hex(4)
    log.error("failure %s: %s", failure, describe(exc))
    return failure


async def _http_error(_request: Request, exc: Exception) -> Response:
    status = exc.status_code if isinstance(exc, HTTPException) else 500
    code, message = {
        404: ("not_found", "There's nothing at this address."),
        405: ("not_allowed", "That can't be done at this address."),
    }.get(status, ("invalid", "That request didn't make sense."))
    headers = getattr(exc, "headers", None)
    return JSONResponse({"error": {"code": code, "message": message}}, status, headers)


class _Shell:
    """Outermost layer: proxy headers in, security headers out, and nothing unexpected gets past it."""

    def __init__(self, app: Any, config: Config) -> None:
        self.app, self.config = app, config

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        _believe_proxy(scope, self.config.proxies)
        began, status = time.monotonic(), 0
        is_api = scope["path"].startswith("/api/")
        https = is_https(Request(scope), self.config)

        async def send_dressed(message: Any) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                headers = MutableHeaders(scope=message)
                for name, value in _HEADERS.items():
                    headers.setdefault(name, value)
                headers.setdefault("Cache-Control", "private, no-store" if is_api else "no-cache")
                if https:
                    headers.setdefault("Strict-Transport-Security", "max-age=31536000")
            await send(message)

        try:
            await self.app(scope, receive, send_dressed)
        except Exception as exc:
            if status:  # too late for an error page; make the server cut the connection
                raise RuntimeError(f"response cut short ({_log_failure(exc)})") from None
            await _our_fault(exc)(scope, receive, send_dressed)
        # The handler's name, never the address: addresses hold tokens and people's text.
        name = getattr(scope.get("endpoint"), "__name__", None)
        if name:
            log.info("%s %d %d ms", name, status, (time.monotonic() - began) * 1000)


def _believe_proxy(scope: Any, proxies: Sequence[Any]) -> None:
    """Take the visitor's address and scheme from a proxy the operator named, and from nobody else."""
    def trusted(ip: Any) -> bool:
        return ip is not None and any(ip.version == net.version and ip in net for net in proxies)

    client = scope.get("client")
    if not proxies or not client or not trusted(_parse_ip(client[0])):
        return
    headers = Request(scope).headers
    # Each proxy appends who it heard from, so read from the right and stop at the first stranger.
    for part in reversed(",".join(headers.getlist("x-forwarded-for")).split(",")):
        ip = _parse_ip(part)
        if ip is None:
            break
        scope["client"] = (str(ip), 0)
        if not trusted(ip):
            break
    if headers.get("x-forwarded-proto", "").strip().lower() in ("http", "https"):
        scope["scheme"] = headers["x-forwarded-proto"].strip().lower()
