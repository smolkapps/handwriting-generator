"""Accounts, sessions, invites and one-time links, in one SQLite file.

Handwriting is never stored here. Tokens are 256 random bits and only their
SHA-256 is kept, so a stolen copy of this file signs nobody in.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import os
import re
import secrets
import shutil
import sqlite3
import threading
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

from ..errors import HandwritingError, NotFound
from .guards import Problem

SESSION_SECONDS = 90 * 86400
LINK_SECONDS = 600
RESET_SECONDS = 86400
INVITE_SECONDS = 7 * 86400
MIN_PASSWORD, MAX_PASSWORD = 10, 200
LOCAL = "local"

_SCHEMA_VERSION = 1
_SCHEMA = """
CREATE TABLE accounts (
  id TEXT PRIMARY KEY, email TEXT UNIQUE, name TEXT NOT NULL DEFAULT '', password TEXT,
  created INTEGER NOT NULL, disabled INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE sessions (
  id TEXT PRIMARY KEY, token BLOB NOT NULL UNIQUE, label TEXT NOT NULL,
  account TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
  last_seen INTEGER NOT NULL, expires INTEGER NOT NULL
);
CREATE INDEX sessions_by_account ON sessions(account);
CREATE TABLE tokens (
  token BLOB PRIMARY KEY, kind TEXT NOT NULL CHECK (kind IN ('invite', 'reset', 'link')),
  account TEXT REFERENCES accounts(id) ON DELETE CASCADE,
  opens TEXT, expires INTEGER NOT NULL
);
CREATE TABLE deleted (account TEXT PRIMARY KEY, at INTEGER NOT NULL);
CREATE TABLE settings (name TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


@dataclass(frozen=True)
class Account:
    id: str
    email: Optional[str]
    name: str


@dataclass(frozen=True)
class Session:
    id: str
    account: Account


@dataclass(frozen=True)
class ScryptCost:
    """How hard a password is to check. Stored with each one, so it can be raised later."""

    n: int = 2 ** 15
    r: int = 8
    p: int = 3


class Accounts:
    def __init__(
        self, data: Path, *, cost: ScryptCost = ScryptCost(), clock: Callable[[], float] = time.time,
    ) -> None:
        self.data = data
        self._cost, self._clock = cost, clock
        self._hashing = threading.BoundedSemaphore(4)  # each check holds 32 MB for its duration
        self._path = data / "studio.sqlite3"
        data.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.close(os.open(self._path, os.O_CREAT | os.O_RDWR, 0o600))
        with self._db() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version > _SCHEMA_VERSION:
                raise HandwritingError("This data was written by a newer version. Update to use it.")
            if version == 0:
                for statement in _SCHEMA.split(";"):
                    db.execute(statement)
                db.execute(f"PRAGMA user_version = {_SCHEMA_VERSION}")
        self._decoy = self._hash(secrets.token_hex(16))

    # -- accounts --------------------------------------------------------------

    def folder(self, account_id: str) -> Path:
        """Where an account's handwriting lives. The local account shares its folder with the CLI."""
        return self.data if account_id == LOCAL else self.data / "accounts" / account_id

    def ensure_local(self) -> Account:
        with self._db() as db:
            db.execute("INSERT OR IGNORE INTO accounts (id, created) VALUES (?, ?)", (LOCAL, self._now()))
        return Account(LOCAL, None, "")

    def sign_up(self, email: str, password: str, name: str, invite: Optional[str]) -> Account:
        """Create an account, spending ``invite`` in the same step unless it is None."""
        email, name = clean_email(email), clean_name(name)
        check_password(password)
        bad_invite = Problem(403, "bad_invite", "That invitation has expired or was already used. Ask for a new one.")
        if invite is not None and not self.token_works("invite", invite):
            raise bad_invite  # before the slow password hash
        account, hashed = Account(secrets.token_hex(12), email, name), self._hash(password)
        with self._db() as db:
            if invite is not None and self._spend(db, "invite", invite) is None:
                raise bad_invite
            try:
                db.execute(
                    "INSERT INTO accounts (id, email, name, password, created) VALUES (?, ?, ?, ?, ?)",
                    (account.id, email, name, hashed, self._now()),
                )
            except sqlite3.IntegrityError:
                raise _email_taken() from None
        return account

    def check_login(self, email: str, password: str) -> Account:
        """Takes as long for an unknown email as for a wrong password."""
        with self._db(write=False) as db:
            row = db.execute(
                "SELECT id, email, name, password, disabled FROM accounts WHERE email = ?",
                (fold_email(email),),
            ).fetchone()
        right = self._matches(password, row["password"] if row else self._decoy)
        if not right or row is None:
            raise Problem(401, "wrong_login", "That email and password don't match.")
        if row["disabled"]:
            raise Problem(403, "disabled", "This account is turned off. Ask whoever runs this studio.")
        if not row["password"].startswith(self._cost_prefix()):
            with self._db() as db:
                db.execute(
                    "UPDATE accounts SET password = ? WHERE id = ? AND password = ?",
                    (self._hash(password), row["id"], row["password"]),
                )
        return _account(row)

    def check_password(self, account_id: str, password: str) -> None:
        with self._db(write=False) as db:
            row = db.execute("SELECT password FROM accounts WHERE id = ?", (account_id,)).fetchone()
        if row is None or not self._matches(password, row["password"]):
            raise Problem(403, "wrong_password", "That isn't your current password.")

    def update(
        self, account_id: str, name: Optional[str] = None, email: Optional[str] = None,
        new_password: Optional[str] = None,
    ) -> Account:
        """Change details. A new password signs out every device and cancels unused links."""
        changes: Dict[str, str] = {}
        if name is not None:
            changes["name"] = clean_name(name)
        if email is not None:
            changes["email"] = clean_email(email)
        if new_password is not None:
            check_password(new_password)
            changes["password"] = self._hash(new_password)
        with self._db() as db:
            for column, value in changes.items():
                try:
                    db.execute(f"UPDATE accounts SET {column} = ? WHERE id = ?", (value, account_id))
                except sqlite3.IntegrityError:
                    raise _email_taken() from None
            if new_password is not None:
                _sign_out_everywhere(db, account_id)
            return _account(db.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone())

    def reset_password(self, token: str, new_password: str) -> None:
        check_password(new_password)
        bad = Problem(403, "bad_link", "That link has expired or was already used. Ask for a new one.")
        if not self.token_works("reset", token):
            raise bad
        hashed = self._hash(new_password)
        with self._db() as db:
            row = self._spend(db, "reset", token)
            if row is None:
                raise bad
            db.execute("UPDATE accounts SET password = ? WHERE id = ?", (hashed, row["account"]))
            _sign_out_everywhere(db, row["account"])

    def delete(self, account_id: str) -> None:
        """Remove the account, its sessions and every file it owns."""
        if account_id == LOCAL:
            raise ValueError("the local account is this computer's own data folder")
        with self._db() as db:
            db.execute("DELETE FROM accounts WHERE id = ?", (account_id,))
            db.execute("INSERT OR REPLACE INTO deleted (account, at) VALUES (?, ?)", (account_id, self._now()))
        _remove_folder(self.folder(account_id))

    def set_disabled(self, account_id: str, disabled: bool) -> None:
        with self._db() as db:
            db.execute("UPDATE accounts SET disabled = ? WHERE id = ?", (int(disabled), account_id))
            if disabled:
                _sign_out_everywhere(db, account_id)

    def find(self, email: str) -> Account:
        with self._db(write=False) as db:
            row = db.execute("SELECT * FROM accounts WHERE email = ?", (fold_email(email),)).fetchone()
        if row is None:
            raise NotFound(f"There is no account for {email}.")
        return _account(row)

    def list(self) -> List[Dict[str, Any]]:
        with self._db(write=False) as db:
            rows = db.execute(
                "SELECT a.id, email, name, created, disabled, MAX(last_seen) AS last_seen"
                " FROM accounts a LEFT JOIN sessions s ON s.account = a.id"
                " WHERE email IS NOT NULL GROUP BY a.id ORDER BY created, email"
            ).fetchall()
        return [dict(r) for r in rows]

    # -- sessions --------------------------------------------------------------

    def start_session(self, account_id: str, label: str, replacing: Optional[str] = None) -> str:
        """Sign a device in and return its token. ``replacing`` is the token it held before."""
        with self._db() as db:
            return self._start_session(db, account_id, label, replacing)

    def session(self, token: Optional[str]) -> Optional[Session]:
        """Who holds this token. Using a session keeps it alive for another 90 days."""
        if not token:
            return None
        now, hashed = self._now(), _digest(token)
        with self._db(write=False) as db:
            row = db.execute(
                "SELECT s.id AS session, s.token, s.last_seen, a.id, a.email, a.name FROM sessions s"
                " JOIN accounts a ON a.id = s.account"
                " WHERE s.token = ? AND s.expires > ? AND a.disabled = 0",
                (hashed, now),
            ).fetchone()
        if row is None or not hmac.compare_digest(row["token"], hashed):
            return None
        if now - row["last_seen"] > 300:  # not on every request, which would mean a write each time
            with self._db() as db:
                db.execute(
                    "UPDATE sessions SET last_seen = ?, expires = ? WHERE id = ?",
                    (now, now + SESSION_SECONDS, row["session"]),
                )
        return Session(row["session"], _account(row))

    def end_session(self, token: Optional[str]) -> None:
        with self._db() as db:
            db.execute("DELETE FROM sessions WHERE token = ?", (_digest(token or ""),))

    def devices(self, account_id: str) -> List[Dict[str, Any]]:
        with self._db(write=False) as db:
            rows = db.execute(
                "SELECT id, label, last_seen FROM sessions WHERE account = ? AND expires > ?"
                " ORDER BY last_seen DESC", (account_id, self._now()),
            ).fetchall()
        return [dict(r) for r in rows]

    def remove_device(self, account_id: str, session_id: str) -> None:
        with self._db() as db:
            gone = db.execute("DELETE FROM sessions WHERE id = ? AND account = ?", (session_id, account_id))
            if not gone.rowcount:
                raise NotFound("That device is already signed out.")

    # -- one-time tokens -------------------------------------------------------

    def new_token(self, kind: str, seconds: int, account_id: Optional[str] = None, opens: Optional[str] = None) -> str:
        token = secrets.token_urlsafe(32)
        with self._db() as db:
            if kind == "reset":  # only the newest reset link works
                db.execute("DELETE FROM tokens WHERE kind = 'reset' AND account = ?", (account_id,))
            db.execute(
                "INSERT INTO tokens (token, kind, account, opens, expires) VALUES (?, ?, ?, ?, ?)",
                (_digest(token), kind, account_id, opens, self._now() + seconds),
            )
        return token

    def token_works(self, kind: str, token: str) -> bool:
        with self._db(write=False) as db:
            return self._token_row(db, kind, token) is not None

    def use_link(self, token: str, label: str, replacing: Optional[str]) -> Optional[Tuple[str, Optional[str]]]:
        """Spend a device link. Returns the new session token and the screen to open, or None."""
        with self._db() as db:
            row = self._spend(db, "link", token)
            if row is None:
                return None
            return self._start_session(db, row["account"], label, replacing), row["opens"]

    # -- housekeeping ----------------------------------------------------------

    def setting(self, name: str, value: Optional[str] = None) -> Optional[str]:
        with self._db() as db:
            if value is not None:
                db.execute("INSERT OR REPLACE INTO settings (name, value) VALUES (?, ?)", (name, value))
            row = db.execute("SELECT value FROM settings WHERE name = ?", (name,)).fetchone()
        return row["value"] if row else None

    def sweep(self) -> List[Path]:
        """Drop what has expired and return the folder of every account.

        A request already running when its account was deleted can still write a
        file, so those folders are checked again. Folders of accounts this file
        has never heard of are left alone: they may be a half-restored backup.
        """
        now = self._now()
        with self._db() as db:
            for table in ("sessions", "tokens"):
                db.execute(f"DELETE FROM {table} WHERE expires <= ?", (now,))
            db.execute("DELETE FROM deleted WHERE at < ?", (now - 7 * 86400,))
            ids = [r["id"] for r in db.execute("SELECT id FROM accounts")]
            gone = {r["account"] for r in db.execute("SELECT account FROM deleted")}
        accounts = self.data / "accounts"
        for folder in list(accounts.iterdir()) if accounts.is_dir() else []:
            if folder.name in gone or folder.name.startswith(".deleting-"):
                _remove_folder(folder)
        return [self.folder(i) for i in ids]

    # -- internals -------------------------------------------------------------

    @contextlib.contextmanager
    def _db(self, write: bool = True) -> Iterator[sqlite3.Connection]:
        """One connection per use, so threads and the ``accounts`` command never share one."""
        db = sqlite3.connect(self._path, timeout=10, isolation_level=None)
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA journal_mode = WAL")
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            try:
                yield db
            except BaseException:
                db.execute("ROLLBACK")
                raise
            db.execute("COMMIT")
        finally:
            db.close()

    def _now(self) -> int:
        return int(self._clock())

    def _start_session(self, db: sqlite3.Connection, account_id: str, label: str, replacing: Optional[str]) -> str:
        token, now = secrets.token_urlsafe(32), self._now()
        if replacing:
            db.execute("DELETE FROM sessions WHERE token = ?", (_digest(replacing),))
        db.execute(
            "INSERT INTO sessions (id, token, label, account, last_seen, expires) VALUES (?, ?, ?, ?, ?, ?)",
            (secrets.token_hex(8), _digest(token), label[:80], account_id, now, now + SESSION_SECONDS),
        )
        return token

    def _token_row(self, db: sqlite3.Connection, kind: str, token: str) -> Optional[sqlite3.Row]:
        hashed = _digest(token)
        row = db.execute(
            "SELECT * FROM tokens WHERE token = ? AND kind = ? AND expires > ?", (hashed, kind, self._now()),
        ).fetchone()
        return row if row is not None and hmac.compare_digest(row["token"], hashed) else None

    def _spend(self, db: sqlite3.Connection, kind: str, token: str) -> Optional[sqlite3.Row]:
        """Use up a token. The caller's write transaction keeps two requests from both getting it."""
        row = self._token_row(db, kind, token)
        if row is not None:
            db.execute("DELETE FROM tokens WHERE token = ?", (row["token"],))
        return row

    def _cost_prefix(self) -> str:
        return f"scrypt${self._cost.n}${self._cost.r}${self._cost.p}$"

    def _hash(self, password: str) -> str:
        salt = secrets.token_bytes(16)
        key = self._scrypt(password, salt, self._cost)
        return self._cost_prefix() + "$".join(base64.b64encode(b).decode() for b in (salt, key))

    def _matches(self, password: str, stored: Optional[str]) -> bool:
        if not stored:
            return False
        _, n, r, p, salt, key = stored.split("$")
        found = self._scrypt(password, base64.b64decode(salt), ScryptCost(int(n), int(r), int(p)))
        return hmac.compare_digest(found, base64.b64decode(key))

    def _scrypt(self, password: str, salt: bytes, cost: ScryptCost) -> bytes:
        # The same password can arrive composed or decomposed, depending on the keyboard.
        secret = unicodedata.normalize("NFKC", password).encode("utf-8", "surrogatepass")
        with self._hashing:
            return hashlib.scrypt(
                secret, salt=salt, n=cost.n, r=cost.r, p=cost.p, dklen=32,
                maxmem=256 * cost.n * cost.r,
            )


def clean_email(email: str) -> str:
    email = fold_email(email)
    if len(email) > 254 or not re.fullmatch(r"[^@\s\x00-\x1f]+@[^@\s\x00-\x1f]+\.[^@\s\x00-\x1f]+", email):
        raise HandwritingError("That doesn't look like an email address.")
    return email


def clean_name(name: str) -> str:
    name = " ".join(name.split())
    if len(name) > 80 or not name.isprintable():
        raise HandwritingError("Keep your name under 80 characters.")
    return name


def check_password(password: str) -> None:
    if len(password) < MIN_PASSWORD:
        raise HandwritingError(f"Use a password of at least {MIN_PASSWORD} characters.")
    if len(password) > MAX_PASSWORD:
        raise HandwritingError(f"Use a password of at most {MAX_PASSWORD} characters.")


def fold_email(email: str) -> str:
    return unicodedata.normalize("NFKC", email).strip().casefold()


def _email_taken() -> Problem:
    return Problem(409, "email_taken", "There is already an account with that email.")


def _account(row: sqlite3.Row) -> Account:
    return Account(row["id"], row["email"], row["name"])


def _sign_out_everywhere(db: sqlite3.Connection, account_id: str) -> None:
    db.execute("DELETE FROM sessions WHERE account = ?", (account_id,))
    db.execute("DELETE FROM tokens WHERE account = ?", (account_id,))


def _digest(token: str) -> bytes:
    return hashlib.sha256(token.encode("utf-8", "surrogatepass")).digest()


def _remove_folder(folder: Path) -> None:
    """Rename first, so work still running on the old path fails instead of adding files."""
    doomed = folder.with_name(f".deleting-{folder.name.lstrip('.')}-{secrets.token_hex(4)}")
    with contextlib.suppress(FileNotFoundError):
        folder.rename(doomed)
        shutil.rmtree(doomed)
