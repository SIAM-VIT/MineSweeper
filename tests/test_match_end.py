"""A match must end in the runtime even when the engine raises while ending it."""

import asyncio

import pytest

from app.runtime.match_runtime import SYSTEM_USER
from tests.helpers import FakeClock
from tests.test_match_runtime import HOME_A, Harness

pytestmark = pytest.mark.asyncio


async def test_runtime_ends_when_engine_raises_after_ending() -> None:
    clock = FakeClock(0)
    h = Harness(clock, duration_ms=1000)
    original_end = h.runtime.match._end

    def end_then_fail(out: list) -> None:
        original_end(out)
        raise RuntimeError("failure after the match was ended")

    h.runtime.match._end = end_then_fail  # type: ignore[method-assign]
    h.runtime.start()
    clock.advance(1000)
    h.runtime.submit("tick", SYSTEM_USER, {})
    await asyncio.wait_for(h.runtime._task, timeout=2)  # the loop must stop

    assert h.runtime.status == "ended"
    assert h.runtime.match.status == "ended"
    assert h.statuses == ["ended"]


async def test_failed_status_save_is_logged_and_alerted(caplog) -> None:
    clock = FakeClock(0)
    h = Harness(clock, duration_ms=1000)

    async def broken(status: str) -> None:
        raise OSError("database unavailable")

    h.runtime._set_status = broken
    h.runtime.start()
    clock.advance(1000)
    h.runtime.submit("tick", SYSTEM_USER, {})
    with pytest.raises(OSError):
        await asyncio.wait_for(h.runtime._task, timeout=2)

    assert h.runtime.status == "ended"
    assert any("could not save match status" in r.getMessage() for r in caplog.records)
    assert any(getattr(r, "alert", None) == "match_status_not_saved" for r in caplog.records)


async def test_match_end_reaches_players_when_a_refused_command_ends_the_match() -> None:
    """A command that arrives after the time is up ends the match, then is refused.

    The refusal must not hide the end from the players, and no tick is needed.
    """
    clock = FakeClock(0)
    h = Harness(clock, duration_ms=1000)
    sub = h.runtime.subscribe("a")
    h.runtime.start()
    assert h.runtime._timer is not None
    h.runtime._timer.cancel()  # only the command can end the match here
    clock.advance(1000)
    h.runtime.submit("select_cell", "a", {"cell": list(HOME_A), "difficulty": "easy"})
    await asyncio.wait_for(h.runtime._task, timeout=2)

    types = []
    while not sub.queue.empty():
        types.append(sub.queue.get_nowait()["type"])
    assert "rejected" in types
    assert "match_end" in types
    assert h.runtime.status == "ended"
    assert h.statuses == ["ended"]


class _EveryReadClock:
    """Moves forward on each read, so any second read of the time shows up."""

    def __init__(self) -> None:
        self.t = 1_000

    def now_ms(self) -> int:
        self.t += 1
        return self.t


async def test_events_carry_the_time_the_command_was_stored_with() -> None:
    h = Harness(_EveryReadClock(), duration_ms=600_000)
    sub = h.runtime.subscribe("a")
    h.runtime.start()
    h.runtime.submit("select_cell", "a", {"cell": list(HOME_A), "difficulty": "easy"})
    await asyncio.sleep(0.05)
    await h.flush()

    stored = [r.command.at_ms for r in h.memory.records if r.command.kind == "select_cell"]
    started = []
    while not sub.queue.empty():
        msg = sub.queue.get_nowait()
        if msg["type"] == "attempt_started":
            started.append(msg["first_sent_ms"])
    assert stored and started
    assert started == stored  # a replay sees the stored time, so the two must match
    await h.runtime.stop()
