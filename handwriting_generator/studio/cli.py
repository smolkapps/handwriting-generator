"""``handwrite studio``, ``handwrite serve`` and ``handwrite accounts``."""

from __future__ import annotations

import argparse
import contextlib
import errno
import ipaddress
import logging
import os
import socket
import sys
import threading
import webbrowser
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, List, Optional
from urllib.parse import urlsplit

from ..errors import HandwritingError
from ..hand import HandStore, Limits, default_home

if TYPE_CHECKING:
    from .accounts import Accounts

DEFAULT_PORT = 8765


def add_commands(sub: Any) -> None:
    """Register the studio's commands on the main parser."""
    s = sub.add_parser("studio", help="open the app on this computer")
    s.add_argument("--open", action="store_true", help="open it in your browser")
    s.add_argument("--lan", action="store_true", help="let phones and tablets on your network in, by one-time link")
    s.add_argument("--port", type=_port, help=f"default: {DEFAULT_PORT}, or the next free one")
    s.set_defaults(run=_studio)

    v = sub.add_parser("serve", help="run the app on a server, with an account for each person")
    v.add_argument("--data", required=True, metavar="DIR", help="where accounts and handwriting are kept")
    v.add_argument("--host", default="127.0.0.1", help="address to listen on (default: %(default)s)")
    v.add_argument("--port", type=_port, default=DEFAULT_PORT, help="default: %(default)s")
    v.add_argument("--public-url", metavar="URL", help="the address people open, such as https://hand.example.com")
    v.add_argument("--signup", choices=("open", "invite", "closed"), default="invite", help="default: %(default)s")
    v.add_argument("--proxy", action="append", default=[], metavar="ADDR",
                   help="address or network of your reverse proxy, whose X-Forwarded headers to believe; repeatable")
    v.add_argument("--storage-mb", type=int, default=500, metavar="N", help="per account (default: %(default)s)")
    v.add_argument("--insecure", action="store_true", help="allow passwords over plain http")
    v.set_defaults(run=_serve)

    a = sub.add_parser("accounts", help="manage the accounts on a server")
    a.add_argument("--data", required=True, metavar="DIR", help="the same folder as handwrite serve")
    actions = a.add_subparsers(dest="action", metavar="action", required=True)
    actions.add_parser("invite", help="print a link that creates one account").set_defaults(run=_invite)
    actions.add_parser("list", help="show every account").set_defaults(run=_list)
    for name, run, text in (
        ("reset", _reset, "print a link that sets a new password"),
        ("disable", _disable, "sign someone out and keep them out"),
        ("enable", _enable, "let them back in"),
        ("delete", _delete, "delete an account and all its handwriting"),
    ):
        p = actions.add_parser(name, help=text)
        p.add_argument("email")
        if name == "delete":
            p.add_argument("--yes", action="store_true", help="don't ask")
        p.set_defaults(run=run)


# -- running -------------------------------------------------------------------


def _studio(a: argparse.Namespace) -> None:
    from .accounts import LINK_SECONDS, LOCAL
    from .app import Config, Studio

    if a.lan and lan_address() is None:
        raise HandwritingError("This computer doesn't seem to be on a network. Connect to one, or leave out --lan.")
    sock = _listen_nearby("0.0.0.0" if a.lan else "127.0.0.1", a.port)
    port = sock.getsockname()[1]
    if a.port is None and port != DEFAULT_PORT:
        print(f"Port {DEFAULT_PORT} is in use, so this studio is on {port}.")
    here = f"http://127.0.0.1:{port}"
    studio = Studio(Config(
        data=default_home().resolve(), lan=a.lan, limits=Limits(total_bytes=20 << 30),
        # Looked up each time, because laptops change networks.
        base_url=lambda: f"http://{lan_address() or '127.0.0.1'}:{port}",
    ))
    print(f"Studio: {here}  (Ctrl-C to stop)")
    if a.lan:
        import segno

        link = studio.accounts.new_token("link", LINK_SECONDS, LOCAL)
        url = f"{studio.config.base_url()}/link/{link}"
        print(f"On your phone: {url}  (works once, for {LINK_SECONDS // 60} minutes)")
        segno.make(url, error="l").terminal(compact=True)
        print("For another device, choose it in the studio. Only use --lan on a network you trust.")
    if a.open:
        threading.Timer(0.2, webbrowser.open, (here,)).start()
    _run(studio, sock, logging.WARNING)


def _serve(a: argparse.Namespace) -> None:
    from .app import Config, Studio

    origin = _origin(a.public_url)
    encrypted = (origin or "").startswith("https:")
    reachable = not _is_loopback(a.host) or origin is not None and not _is_loopback(urlsplit(origin).hostname or "")
    if reachable and not encrypted and not a.insecure:
        raise HandwritingError(
            "Passwords would cross the network unencrypted. Put the studio behind HTTPS and give its address "
            "with --public-url https://..., or add --insecure if you accept that."
        )
    if a.storage_mb < 1:
        raise HandwritingError("--storage-mb must be at least 1.")
    data = Path(a.data).expanduser().resolve()
    _check_owner(data)
    proxies = tuple(_network(p) for p in a.proxy)
    base = origin or f"http://{f'[{a.host}]' if ':' in a.host else a.host}:{a.port}"
    sock = _listen(a.host, a.port)
    studio = Studio(Config(
        data=data, mode="accounts", signup=a.signup, base_url=lambda: base, origin=origin, proxies=proxies,
        limits=Limits(hands=100, words_per_hand=5000, total_bytes=a.storage_mb << 20),
    ))
    studio.accounts.setting("base_url", base)  # so ``accounts invite`` can print whole links
    print(f"Serving {base} from {data}, sign-up: {a.signup}  (Ctrl-C to stop)", flush=True)
    if encrypted and not proxies:
        print("Note: without --proxy, rate limits treat everyone behind your proxy as one visitor.", flush=True)
    _run(studio, sock, logging.INFO)


def _run(studio: Any, sock: socket.socket, level: int) -> None:
    import uvicorn

    from .app import create_app

    os.umask(0o077)  # everything written from here on is someone's handwriting
    logging.basicConfig(level=level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    # No access log: addresses contain one-time links and the text people are writing.
    # Proxy headers are handled in the app, which knows which addresses to believe.
    server = uvicorn.Server(uvicorn.Config(
        create_app(studio), log_config=None, log_level="warning", access_log=False, proxy_headers=False,
        server_header=False, timeout_graceful_shutdown=10,
    ))
    with contextlib.suppress(KeyboardInterrupt):  # the normal way to stop
        server.run(sockets=[sock])


# -- accounts ------------------------------------------------------------------


def _invite(a: argparse.Namespace) -> None:
    from .accounts import INVITE_SECONDS

    accounts = _open_accounts(a)
    token = accounts.new_token("invite", INVITE_SECONDS)
    print(f"{accounts.setting('base_url')}/#/join/{token}  (creates one account, within {INVITE_SECONDS // 86400} days)")


def _reset(a: argparse.Namespace) -> None:
    from .accounts import RESET_SECONDS

    accounts = _open_accounts(a)
    token = accounts.new_token("reset", RESET_SECONDS, accounts.find(a.email).id)
    print(f"{accounts.setting('base_url')}/#/reset/{token}  (works once, within {RESET_SECONDS // 3600} hours)")


def _list(a: argparse.Namespace) -> None:
    accounts = _open_accounts(a)
    rows = accounts.list()
    if not rows:
        print("No accounts yet. Invite someone with: handwrite accounts --data DIR invite")
    for r in rows:
        store = HandStore(accounts.folder(r["id"]))
        seen = datetime.fromtimestamp(r["last_seen"]).strftime("%Y-%m-%d") if r["last_seen"] else "signed out"
        state = "  disabled" if r["disabled"] else ""
        print(f"{r['email']:32s} {len(store.ids()):3d} hands {store.usage_bytes() / 1e6:7.1f} MB  "
              f"last seen {seen}{state}")


def _disable(a: argparse.Namespace) -> None:
    accounts = _open_accounts(a)
    accounts.set_disabled(accounts.find(a.email).id, True)
    print(f"{a.email} is signed out and can't sign in")


def _enable(a: argparse.Namespace) -> None:
    accounts = _open_accounts(a)
    accounts.set_disabled(accounts.find(a.email).id, False)
    print(f"{a.email} can sign in again")


def _delete(a: argparse.Namespace) -> None:
    accounts = _open_accounts(a)
    account = accounts.find(a.email)
    count = len(HandStore(accounts.folder(account.id)).ids())
    question = f"Delete {account.email} and {count} handwritings for good? [y/N] "
    if not a.yes and input(question).strip().lower() != "y":
        raise HandwritingError("Nothing was deleted.")
    accounts.delete(account.id)
    print(f"Deleted {account.email}")


def _open_accounts(a: argparse.Namespace) -> "Accounts":
    from .accounts import Accounts

    data = Path(a.data).expanduser().resolve()
    if not (data / "studio.sqlite3").is_file():
        raise HandwritingError(f"There is no studio in {data}. Start it once with: handwrite serve --data {a.data}")
    _check_owner(data)
    return Accounts(data)


def _check_owner(data: Path) -> None:
    """Files made here by root would lock the service out of its own data."""
    if os.name == "posix" and data.exists() and data.stat().st_uid != os.geteuid():
        import pwd

        with contextlib.suppress(KeyError):
            owner = pwd.getpwuid(data.stat().st_uid).pw_name
            raise HandwritingError(f"{data} belongs to {owner}. Run this as that user: sudo -u {owner} handwrite ...")
        raise HandwritingError(f"{data} belongs to another user. Run this as that user.")


# -- addresses -----------------------------------------------------------------


def lan_address() -> Optional[str]:
    """This computer's address on the network around it, or None.

    The route to the internet usually shows it. With a VPN on, that is the VPN's
    address, which a phone in the same room can't reach, so prefer a real network
    interface when there is one.
    """
    route = None
    with contextlib.suppress(OSError), socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(("192.0.2.1", 9))  # picks a route without sending anything
        route = s.getsockname()[0]
    real = _interface_addresses()
    address = route if route in real or not real else real[0]
    return None if address is None or _is_loopback(address) or address == "0.0.0.0" else address


def _interface_addresses() -> List[str]:
    """IPv4 addresses of wired and wireless interfaces, going by their usual names."""
    request = {"darwin": 0xC0206921, "linux": 0x8915}.get(sys.platform)  # SIOCGIFADDR
    if request is None:
        return []
    import fcntl

    found = []
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        for _, name in socket.if_nameindex():
            if name.startswith(("en", "eth", "wl")):
                with contextlib.suppress(OSError):  # it has no address
                    reply = fcntl.ioctl(s, request, name.encode()[:15].ljust(40, b"\0"))
                    found.append(socket.inet_ntoa(reply[20:24]))
    return [a for a in found if not a.startswith("169.254.")]


def _listen_nearby(host: str, port: Optional[int]) -> socket.socket:
    if port is not None:
        return _listen(host, port)
    for candidate in range(DEFAULT_PORT, DEFAULT_PORT + 20):
        with contextlib.suppress(HandwritingError):
            return _listen(host, candidate)
    raise HandwritingError(f"Ports {DEFAULT_PORT} to {DEFAULT_PORT + 19} are all in use. Choose one with --port.")


def _listen(host: str, port: int) -> socket.socket:
    busy = HandwritingError(f"Port {port} is already in use. Choose another with --port.")
    # macOS lets two programs share a port when one listens on every address, and
    # which of them answers is then a surprise. Asking first avoids that.
    with contextlib.suppress(OSError), socket.create_connection(("127.0.0.1", port), timeout=0.3):
        raise busy
    try:
        family, kind, proto, _, address = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)[0]
    except socket.gaierror:
        raise HandwritingError(f"{host} isn't an address on this computer.") from None
    sock = socket.socket(family, kind, proto)
    try:
        if os.name == "posix":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(address)
        sock.listen(2048)
    except PermissionError:
        sock.close()
        raise HandwritingError(f"This user isn't allowed to listen on port {port}. Choose one above 1023.") from None
    except OSError as exc:
        sock.close()
        if exc.errno == errno.EADDRINUSE:
            raise busy from None
        raise HandwritingError(f"Can't listen on {host}: {exc.strerror}.") from None
    return sock


def _port(text: str) -> int:
    port = int(text)
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError("a port is from 1 to 65535")
    return port


def _is_loopback(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host == "localhost"


def _network(text: str) -> Any:
    try:
        return ipaddress.ip_network(text, strict=False)
    except ValueError:
        raise HandwritingError(f"--proxy needs an IP address or network, not {text!r}.") from None


def _origin(url: Optional[str]) -> Optional[str]:
    if url is None:
        return None
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.path.strip("/") or parts.query:
        raise HandwritingError("--public-url must be a whole address without a path, such as https://hand.example.com.")
    return f"{parts.scheme}://{parts.netloc}".lower()
