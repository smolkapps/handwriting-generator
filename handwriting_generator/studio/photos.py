"""Uploaded pages, kept only until they've been learned from.

A photo may be a page of someone's diary, so originals live in the account's own
folder under random names, are never listed, and disappear within the hour.
"""

from __future__ import annotations

import contextlib
import os
import re
import secrets
import time
from pathlib import Path
from typing import List

from ..errors import NotFound

KEEP_SECONDS = 3600
KEEP_COUNT = 10

_ID = re.compile(r"^[0-9a-f]{32}$")


class PhotoBox:
    """One account's photos. Like a ``HandStore``, it can only name files in its own folder."""

    def __init__(self, account_root: Path) -> None:
        self.folder = account_root / "photos"

    def add(self, original: bytes, preview: bytes) -> str:
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.sweep(KEEP_COUNT - 1)
        photo_id = secrets.token_hex(16)
        for name, data in ((f"{photo_id}.jpg", preview), (photo_id, original)):
            fd = os.open(self.folder / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
        return photo_id

    def original(self, photo_id: str) -> bytes:
        return self._read(photo_id, "")

    def preview(self, photo_id: str) -> bytes:
        return self._read(photo_id, ".jpg")

    def delete(self, photo_id: str) -> None:
        if _ID.match(photo_id):
            for name in (photo_id, f"{photo_id}.jpg"):
                (self.folder / name).unlink(missing_ok=True)

    def sweep(self, keep: int = KEEP_COUNT) -> None:
        """Delete everything past its hour, then the oldest beyond ``keep``."""
        found: List[tuple] = []
        with contextlib.suppress(OSError):
            for entry in os.scandir(self.folder):
                with contextlib.suppress(OSError):
                    found.append((entry.stat().st_mtime, entry.name.split(".")[0]))
        newest_first = list(dict.fromkeys(name for _, name in sorted(found, reverse=True)))
        old = {name for mtime, name in found if mtime < time.time() - KEEP_SECONDS}
        for name in old | set(newest_first[keep:]):
            self.delete(name)

    def _read(self, photo_id: str, suffix: str) -> bytes:
        gone = NotFound("That photo is no longer here. Add it again.")
        if not _ID.match(photo_id):
            raise gone
        try:
            with open(self.folder / f"{photo_id}{suffix}", "rb") as fh:
                if os.fstat(fh.fileno()).st_mtime < time.time() - KEEP_SECONDS:
                    raise gone
                return fh.read()
        except FileNotFoundError:
            raise gone from None
