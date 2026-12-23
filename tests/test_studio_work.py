"""A runaway or crashing engine call costs one clean error, never the studio."""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import subprocess
import sys
import time

import pytest

from handwriting_generator.errors import LimitReached
from handwriting_generator.studio import api, jobs, work
from handwriting_generator.studio.guards import Problem
from handwriting_generator.studio.work import WorkFailed, WorkPool

from .studio_support import WRITE, Person, make_studio

SECRET = "/srv/private/ann@example.com/diary.png"


# These run inside the worker, so they have to be importable.

def spin(pid_file, *_):
    """The worst case: busy, deaf to polite signals, and with a program of its own running."""
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(8)"])
    with open(pid_file, "w") as fh:
        fh.write(f"{os.getpid()} {child.pid}")
    until = time.monotonic() + 8  # long enough to notice, short enough not to hang a failing run
    while time.monotonic() < until:
        pass


def die(*_):
    os.kill(os.getpid(), signal.SIGKILL)


def leak(*_):
    try:
        raise ValueError(f"can't read {SECRET}")
    except ValueError as exc:
        raise FileNotFoundError(2, "No such file", SECRET) from exc


def full(*_):
    raise LimitReached("Your storage is full.")


def hog(*_):
    return len(bytearray(work.MEMORY_BYTES + (1 << 30)))


@pytest.fixture
def pool():
    pool = WorkPool(1, per_account=3, waiting=1)
    yield pool
    pool.close()


def run(pool, seconds, fn, *args, account="a"):
    return asyncio.run(pool.run(account, seconds, fn, *args))


def alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


def gone_soon(pid):
    deadline = time.monotonic() + 3
    while alive(pid) and time.monotonic() < deadline:
        time.sleep(0.02)
    return not alive(pid)


def test_a_runaway_is_really_stopped(pool, tmp_path):
    assert run(pool, 5, abs, -1) == 1
    began = time.monotonic()
    with pytest.raises(Problem) as caught:
        run(pool, 2, spin, str(tmp_path / "pids"))  # time enough to start its own program on a busy machine
    assert time.monotonic() - began < 6
    assert (caught.value.status, caught.value.code) == (422, "too_slow")
    worker, child = map(int, (tmp_path / "pids").read_text().split())
    assert gone_soon(worker), "the worker is still burning CPU"
    assert gone_soon(child), "so is the program it started"
    assert run(pool, 5, abs, -2) == 2, "the pool still works"


def test_a_crash_is_one_error(pool):
    first = run(pool, 5, os.getpid)
    with pytest.raises(WorkFailed):
        run(pool, 5, die)
    assert run(pool, 5, os.getpid) != first

    # Killed while idle, as the system does when memory runs out.
    os.kill(run(pool, 5, os.getpid), signal.SIGKILL)
    time.sleep(0.05)
    assert run(pool, 5, abs, -3) == 3


def test_a_crash_leaves_other_calls_alone():
    pool = WorkPool(2, per_account=9, waiting=9)

    async def both():
        return await asyncio.gather(
            pool.run("a", 5, time.sleep, 0.4), pool.run("b", 5, die), return_exceptions=True,
        )

    try:
        slept, died = asyncio.run(both())
    finally:
        pool.close()
    assert slept is None and isinstance(died, WorkFailed)


def test_engine_messages_arrive_with_their_status(pool):
    with pytest.raises(Problem, match="Your storage is full.") as caught:
        run(pool, 5, full)
    assert (caught.value.status, caught.value.code) == (409, "limit")


def test_too_much_at_once_is_turned_away(pool):
    """One account may hold three calls; the studio, with one worker and one waiting, two."""
    async def crowd(accounts):
        calls = [pool.run(a, 5, time.sleep, 0.2) for a in accounts]
        results = await asyncio.gather(*calls, return_exceptions=True)
        return [getattr(r, "status", 200) for r in results]

    assert asyncio.run(crowd("abc")) == [200, 200, 503]
    pool._slots.total = 9
    assert asyncio.run(crowd("aaaab")) == [200, 200, 200, 429, 200]
    assert asyncio.run(crowd("a")) == [200], "finished calls free their place"


def test_nobody_waits_forever(pool, monkeypatch):
    monkeypatch.setattr(work, "LONGEST_WAIT", 0.1)

    async def queue_up():
        return await asyncio.gather(
            pool.run("a", 5, time.sleep, 0.4), pool.run("b", 5, abs, -1), return_exceptions=True,
        )

    _, late = asyncio.run(queue_up())
    assert (late.status, late.code) == (503, "busy") and late.retry_after


def finishing_order(pool, calls):
    """Start ``[(account, seconds), ...]`` in order; who finishes when."""
    done = []

    async def one(account, seconds):
        await pool.run(account, 5, time.sleep, seconds)
        done.append(account)

    async def everyone():
        await asyncio.gather(*(one(*call) for call in calls))

    asyncio.run(everyone())
    return "".join(done)


def test_nobody_queues_behind_someone_elses_pile():
    pool = WorkPool(1, per_account=9, waiting=9)
    try:
        assert finishing_order(pool, [("a", 0.05)] * 4 + [("b", 0.05), ("c", 0.05)]) == "abcaaa"
    finally:
        pool.close()


def test_one_account_cannot_take_every_worker():
    pool = WorkPool(2, per_account=9, waiting=9, share=1)
    try:
        asyncio.run(asyncio.wait_for(_both(pool), 30))  # start both workers first
        order = finishing_order(pool, [("a", 0.5), ("a", 0.5), ("b", 0.05)])
    finally:
        pool.close()
    assert order == "baa", "b found a worker free although a had asked for both"


async def _both(pool):
    await asyncio.gather(pool.run("a", 20, time.sleep, 0.1), pool.run("b", 20, time.sleep, 0.1))


def test_someone_who_gives_up_does_not_keep_their_turn(pool, monkeypatch):
    """Whoever stops waiting, by timing out or by closing the tab, frees their place."""
    monkeypatch.setattr(work, "LONGEST_WAIT", 0.1)

    async def crowd():
        first = asyncio.ensure_future(pool.run("a", 5, time.sleep, 0.4))
        await asyncio.sleep(0.02)
        late = asyncio.ensure_future(pool.run("b", 5, abs, -1))
        with pytest.raises(Problem):
            await late
        closed = asyncio.ensure_future(pool.run("b", 5, abs, -1))
        await asyncio.sleep(0.02)
        closed.cancel()
        await asyncio.gather(first, closed, return_exceptions=True)
        return await pool.run("c", 5, abs, -7)

    assert asyncio.run(crowd()) == 7
    turns = pool._turns
    assert turns._free == 1 and not (turns._waiting or turns._running or turns._served)


@pytest.mark.skipif(sys.platform != "linux", reason="the memory limit is only enforced on Linux")
def test_a_memory_hog_is_refused(pool):
    with pytest.raises(Problem) as caught:
        run(pool, 5, hog)
    assert caught.value.code == "too_big"
    assert run(pool, 5, abs, -1) == 1


# The same three failures, seen from the browser.

@pytest.fixture
def ann(tmp_path):
    return Person(make_studio(tmp_path), "ann@example.com")


def render(person):
    return person.web.post("/api/render", json={**WRITE, "hand": person.ids["hand"]})


def test_an_engine_bug_never_shows_its_details(ann, monkeypatch, caplog):
    monkeypatch.setattr(jobs, "preview", leak)
    with caplog.at_level(logging.DEBUG):
        answer = render(ann)
    assert answer.status_code == 500
    message = answer.json()["error"]["message"]
    assert answer.json()["error"]["code"] == "server"
    assert message.startswith("Something went wrong on our side. (")
    assert "/" not in answer.text and "ann" not in answer.text and "Error" not in answer.text
    # The id leads to the place in the code, and the log doesn't quote anyone's data either.
    failure = message[message.index("(") + 1:-1]
    (line,) = [r.getMessage() for r in caplog.records if failure in r.getMessage()]
    assert "FileNotFoundError" in line and "ValueError" in line and "leak" in line
    assert "private" not in caplog.text and "ann@" not in caplog.text


def test_a_bug_outside_the_worker_is_hidden_too(ann, monkeypatch, caplog):
    monkeypatch.setattr(api, "_one_word", leak)
    answer = ann.web.patch(
        f"/api/hands/{ann.ids['hand']}/words/{ann.ids['word']}", json={"text": "x"},
    )
    assert answer.status_code == 500 and "private" not in answer.text + caplog.text
    assert answer.headers["content-security-policy"], "error pages keep the security headers"


def test_a_crashed_or_stuck_render_recovers(ann, monkeypatch, tmp_path):
    real = jobs.preview
    monkeypatch.setattr(jobs, "preview", die)
    assert render(ann).json()["error"]["code"] == "server"
    monkeypatch.setattr(jobs, "preview", spin_for_render)
    monkeypatch.setattr(api, "RENDER", 0.5)
    stuck = render(ann)
    assert (stuck.status_code, stuck.json()["error"]["code"]) == (422, "too_slow")
    monkeypatch.setattr(jobs, "preview", real)
    monkeypatch.setattr(api, "RENDER", 30)
    assert render(ann).status_code == 200


def spin_for_render(*_):
    time.sleep(8)
