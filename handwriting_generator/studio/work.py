"""Runs engine calls in worker processes that can be stopped.

The standard process pool can't stop one runaway call, and one crash breaks all
of it. Here every worker has its own pipe: a call that overruns or dies costs
only its own process, and the next call starts a fresh one.
"""

from __future__ import annotations

import asyncio
import contextlib
import multiprocessing
import os
import queue
import signal
import sys
import traceback
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict, List, Optional, Tuple

from ..errors import HandwritingError
from .guards import STATUS, Problem, Slots

MEMORY_BYTES = 3 << 30  # per worker, enforced on Linux
LONGEST_WAIT = 30.0     # seconds in the queue before giving up
_STARTUP = 60.0         # a cold start on a small server imports numpy and scipy from disk


class WorkFailed(Exception):
    """A bug or a crash in a worker. ``str()`` is for the log, never for the user."""


def cpu_count() -> int:
    with contextlib.suppress(AttributeError):  # respects containers and cpusets, on Linux
        return len(os.sched_getaffinity(0))
    return os.cpu_count() or 1


def describe(exc: BaseException) -> str:
    """What failed and where, without the message, which may quote someone's writing."""
    parts = []
    seen: Optional[BaseException] = exc
    while seen is not None and len(parts) < 4:
        frames = traceback.extract_tb(seen.__traceback__)[-12:]
        where = " < ".join(f"{os.path.basename(f.filename)}:{f.lineno} {f.name}" for f in reversed(frames))
        number = f" errno={seen.errno}" if isinstance(seen, OSError) else ""
        parts.append(str(seen) if isinstance(seen, WorkFailed) else f"{type(seen).__name__}{number} at {where}")
        seen = seen.__cause__ or seen.__context__
    return " | caused by ".join(parts)


class _Turns:
    """Whose call runs next when there are more calls than workers.

    The account with the fewest running goes first, then the one served longest
    ago, so nobody waits behind someone else's queue. No account holds more than
    ``most`` workers, so a newcomer finds one free. Only used from the event loop.
    """

    def __init__(self, size: int, most: int) -> None:
        self._free, self._most = size, most
        self._clock = 0
        self._served: Dict[str, int] = {}  # when each account last had a turn
        self._running: List[str] = []
        self._waiting: List[Tuple[str, "asyncio.Future[None]"]] = []

    def join(self, account: str) -> "asyncio.Future[None]":
        turn = asyncio.get_running_loop().create_future()
        self._waiting.append((account, turn))
        self._deal()
        return turn

    def leave(self, account: str, turn: "asyncio.Future[None]") -> None:
        if turn.done():
            self._free += 1
            self._running.remove(account)
            self._deal()
        else:
            self._waiting.remove((account, turn))
        if account not in self._running and all(a != account for a, _ in self._waiting):
            self._served.pop(account, None)

    def _deal(self) -> None:
        def patience(place: int) -> Tuple[int, int]:
            account = self._waiting[place][0]
            return self._running.count(account), self._served.get(account, 0)

        while self._free and self._waiting:
            place = min(range(len(self._waiting)), key=patience)
            account, turn = self._waiting[place]
            if self._running.count(account) >= self._most:
                return
            del self._waiting[place]
            self._free -= 1
            self._running.append(account)
            self._clock += 1
            self._served[account] = self._clock
            turn.set_result(None)


class WorkPool:
    """``size`` workers. ``share`` caps how many of them one account may use at once."""

    def __init__(self, size: int, *, per_account: int, waiting: int, share: Optional[int] = None) -> None:
        self.size = size
        self._slots = Slots(per_account, size + waiting)
        self._turns = _Turns(size, max(1, share or size))
        self._threads = ThreadPoolExecutor(size, thread_name_prefix="work")
        self._workers = [_Worker() for _ in range(size)]
        # Last in, first out: a busy studio grows to full size, a quiet one keeps one warm worker.
        self._idle: "queue.LifoQueue[_Worker]" = queue.LifoQueue()
        for w in self._workers:
            self._idle.put(w)
        self._closed = False

    def warm(self, fn: Callable[[], Any]) -> None:
        """Start one worker in the background, so the first person doesn't wait for it."""
        self._threads.submit(self._work, _STARTUP, fn, ())

    async def run(self, account_id: str, seconds: float, fn: Callable[..., Any], *args: Any) -> Any:
        with self._slots.hold(account_id):
            turn = self._turns.join(account_id)
            try:
                await asyncio.wait({turn}, timeout=LONGEST_WAIT)
                if not turn.done():
                    raise _busy()
                loop = asyncio.get_running_loop()
                return await loop.run_in_executor(self._threads, self._work, seconds, fn, args)
            finally:
                self._turns.leave(account_id, turn)

    def close(self) -> None:
        self._closed = True
        self._threads.shutdown(wait=False, cancel_futures=True)
        for w in self._workers:
            w.kill()
        self._threads.shutdown(wait=True)
        for w in self._workers:
            w.stop()

    def _work(self, seconds: float, fn: Callable[..., Any], args: Tuple[Any, ...]) -> Any:
        if self._closed:
            raise _busy()
        worker = self._idle.get_nowait()  # there are as many workers as threads
        try:
            return worker.call(seconds, fn, args)
        finally:
            self._idle.put(worker)


def _busy() -> Problem:
    return Problem(503, "busy", "The studio is busy right now. Try again in a moment.", 5)


class _Worker:
    def __init__(self) -> None:
        self._process: Any = None
        self._pipe: Any = None

    def call(self, seconds: float, fn: Callable[..., Any], args: Tuple[Any, ...]) -> Any:
        answered = False
        try:
            if self._process is None or not self._process.is_alive():
                self.stop()
                self._start()
            self._pipe.send((fn, args))
            if not self._pipe.poll(seconds):
                raise Problem(
                    STATUS["too_slow"], "too_slow",
                    "That took too long, so it was stopped. Try a smaller photo or less text.",
                )
            outcome, value = self._pipe.recv()
            answered = True
        except (EOFError, OSError) as exc:
            raise WorkFailed(f"worker died during {getattr(fn, '__name__', 'a call')}") from exc
        finally:
            if not answered:
                self.stop()
        if outcome == "done":
            return value
        if outcome == "refused":
            code, message = value
            raise Problem(STATUS.get(code, 400), code, message)
        raise WorkFailed(value)

    def _start(self) -> None:
        # One thread per worker: the pool already uses every core.
        for name in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
            os.environ.setdefault(name, "1")
        ctx = multiprocessing.get_context("spawn")
        self._pipe, theirs = ctx.Pipe()
        self._process = ctx.Process(target=_serve, args=(theirs,), daemon=True)
        self._process.start()
        theirs.close()  # so the pipe reports the end if the worker dies
        if not self._pipe.poll(_STARTUP):
            raise WorkFailed("worker didn't start")
        self._pipe.recv()

    def kill(self) -> None:
        process = self._process
        if process is None or process.pid is None:
            return
        if os.name == "posix":
            # The worker leads its own group, so programs it started (a text reader) go too.
            with contextlib.suppress(OSError):
                os.killpg(process.pid, signal.SIGKILL)
        with contextlib.suppress(OSError):
            process.kill()

    def stop(self) -> None:
        self.kill()
        if self._process is not None:
            self._process.join()
            self._process = None
        if self._pipe is not None:
            self._pipe.close()
            self._pipe = None


def _serve(pipe: Any) -> None:
    """Runs in the worker process: answer calls until the studio goes away."""
    if os.name == "posix":
        os.setsid()  # also keeps Ctrl-C in the terminal from reaching the worker directly
    if sys.platform == "linux":
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (MEMORY_BYTES, MEMORY_BYTES))
    pipe.send("ready")
    while True:
        try:
            fn, args = pipe.recv()
        except EOFError:
            return
        try:
            answer = ("done", fn(*args))
        except HandwritingError as exc:
            answer = ("refused", (exc.code, str(exc)))
        except MemoryError:
            answer = ("refused", ("too_big", "That was too much to handle at once. Try a smaller photo or less text."))
        except Exception as exc:
            answer = ("failed", describe(exc))
        pipe.send(answer)
        del answer, fn, args
