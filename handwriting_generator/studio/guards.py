"""Refusals, rate limits and caps on work in flight."""

from __future__ import annotations

import contextlib
import math
import time
from typing import Callable, Dict, Iterator, Optional, Tuple

from ..errors import HandwritingError

# What each engine error means over HTTP. Codes not listed here are a plain 400.
STATUS = {
    "not_found": 404, "limit": 409, "unreadable_image": 422, "too_slow": 422, "too_big": 422, "reader_busy": 503,
}


class Problem(HandwritingError):
    """A refusal with its HTTP status. Like its parent, the message is for the user."""

    def __init__(self, status: int, code: str, message: str, retry_after: Optional[float] = None) -> None:
        super().__init__(message)
        self.status, self.code = status, code
        self.retry_after = None if retry_after is None else max(1, math.ceil(retry_after))


class Buckets:
    """Token buckets in memory. Each key may spend ``burst`` at once, refilled over ``seconds``."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._full_at: Dict[Tuple[str, str], float] = {}  # when each used bucket is full again

    def take(self, name: str, key: str, burst: int, seconds: float) -> float:
        """Spend one token and return 0, or spend nothing and return the seconds to wait."""
        now, each = self._clock(), seconds / burst
        full_at = max(now, self._full_at.get((name, key), now)) + each
        wait = full_at - now - seconds
        if wait > 1e-6:
            return wait
        if len(self._full_at) > 20_000:  # full buckets carry no information
            self._full_at = {k: t for k, t in self._full_at.items() if t > now}
        self._full_at[name, key] = full_at
        return 0.0

    def give_back(self, name: str, key: str, burst: int, seconds: float) -> None:
        if (name, key) in self._full_at:
            self._full_at[name, key] -= seconds / burst

    def require(self, name: str, key: str, burst: int, seconds: float) -> None:
        wait = self.take(name, key, burst, seconds)
        if wait:
            raise Problem(429, "slow_down", f"That's a lot at once. Try again in {_spell(wait)}.", wait)


class Slots:
    """Caps how much is in flight, per account and altogether.

    Only used from the event loop, so plain counters are enough.
    """

    def __init__(self, per_key: int, total: int) -> None:
        self.per_key, self.total = per_key, total
        self._held: Dict[str, int] = {}

    @contextlib.contextmanager
    def hold(self, key: str) -> Iterator[None]:
        if self._held.get(key, 0) >= self.per_key:
            raise Problem(429, "slow_down", "Still working on your last requests. Try again in a moment.", 2)
        if sum(self._held.values()) >= self.total:
            raise Problem(503, "busy", "The studio is busy right now. Try again in a moment.", 5)
        self._held[key] = self._held.get(key, 0) + 1
        try:
            yield
        finally:
            self._held[key] -= 1
            if not self._held[key]:
                del self._held[key]


def _spell(seconds: float) -> str:
    seconds = math.ceil(seconds)
    if seconds < 90:
        return "a second" if seconds <= 1 else f"{seconds} seconds"
    return f"{math.ceil(seconds / 60)} minutes"
