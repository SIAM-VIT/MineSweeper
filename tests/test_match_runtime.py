"""Match runtime without a database. The writer keeps its records in memory."""

import asyncio
import random
from collections.abc import AsyncIterator, Callable
from typing import Any

import pytest
import pytest_asyncio

from app.engine.match import Match
from app.engine.rules import DIFFICULTIES, RulesConfig
from app.persistence.event_writer import EventWriter
from app.persistence.repository import EventRecord
from app.runtime import match_runtime
from app.runtime.clock import WallClock
from app.runtime.match_runtime import MatchRuntime, Subscriber
from tests.helpers import PLAYERS, FakeClock

pytestmark = pytest.mark.asyncio

HOME_A = (4, 0)  # the start tile of player "a" with start distance 4


class Memory:
    def __init__(self) -> None:
        self.records: list[EventRecord] = []

    async def __call__(self, batch: list[EventRecord]) -> None:
        self.records.extend(batch)


class Harness:
    def __init__(self, clock: Any, duration_ms: int = 600_000) -> None:
        self.statuses: list[str] = []
        self.memory = Memory()
        self.writer: EventWriter[EventRecord] = EventWriter(
            self.memory, max_queue=10_000, batch_size=200, flush_interval_s=0.01, max_retries=0
        )
        config = RulesConfig(grid_radius=5, match_duration_ms=duration_ms)
        match = Match("seed-1", config, clock, PLAYERS)
        self.runtime = MatchRuntime(match, "m1", self.writer, next_seq=1, set_status=self._status)

    async def _status(self, status: str) -> None:
        self.statuses.append(status)

    async def settle(self) -> None:
        await asyncio.sleep(0.02)

    async def flush(self) -> None:
        await self.writer.flush()


@pytest_asyncio.fixture
async def made() -> AsyncIterator[Callable[..., Harness]]:
    harnesses: list[Harness] = []

    def make(clock: Any = None, duration_ms: int = 600_000) -> Harness:
        h = Harness(clock or FakeClock(0), duration_ms)
        harnesses.append(h)
        return h

    yield make
    for h in harnesses:
        await h.runtime.stop()


def _drain(sub: Subscriber) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    while not sub.queue.empty():
        out.append(sub.queue.get_nowait())
    return out


async def test_bad_command_is_rejected_and_the_match_keeps_running(
    made: Callable[..., Harness],
) -> None:
    h = made()
    h.runtime.start()
    sub = h.runtime.subscribe("a")
    _drain(sub)

    h.runtime.submit("select_cell", "a", {"cell": [0, 0], "difficulty": "easy"})
    await h.settle()
    rejected = [m for m in _drain(sub) if m["type"] == "rejected"]
    assert [m["code"] for m in rejected] == ["not_home_tile"]

    h.runtime.submit("select_cell", "a", {"cell": list(HOME_A), "difficulty": "easy"})
    await h.settle()
    assert any(m["type"] == "attempt_started" for m in _drain(sub))
    assert h.runtime.status == "running"


async def test_a_command_that_crashes_is_rejected_and_the_match_keeps_running(
    made: Callable[..., Harness], monkeypatch: pytest.MonkeyPatch
) -> None:
    real_apply = match_runtime.apply

    def flaky(match: Match, cmd: Any) -> Any:
        if cmd.kind == "record_rtt":
            raise RuntimeError("boom")
        return real_apply(match, cmd)

    monkeypatch.setattr(match_runtime, "apply", flaky)
    h = made()
    h.runtime.start()
    sub = h.runtime.subscribe("a")
    _drain(sub)

    h.runtime.submit("record_rtt", "a", {"rtt_ms": 10})
    h.runtime.submit("select_cell", "a", {"cell": list(HOME_A), "difficulty": "easy"})
    await h.settle()
    messages = _drain(sub)
    assert [m["code"] for m in messages if m["type"] == "rejected"] == ["internal_error"]
    assert any(m["type"] == "attempt_started" for m in messages)
    assert h.runtime.status == "running"


async def test_an_unrecoverable_failure_aborts_the_match_and_tells_players(
    made: Callable[..., Harness], monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(self: MatchRuntime, pending: Any) -> None:
        raise RuntimeError("loop bug")

    monkeypatch.setattr(MatchRuntime, "_handle", broken)
    h = made()
    h.runtime.start()
    sub = h.runtime.subscribe("a")
    _drain(sub)
    h.runtime.submit("tick", "system", {})
    await h.settle()
    assert h.runtime.status == "aborted"
    assert h.statuses == ["aborted"]
    assert [m["type"] for m in _drain(sub)] == ["match_aborted"]


async def test_match_ends_on_time_with_no_input(made: Callable[..., Harness]) -> None:
    h = made(clock=WallClock(), duration_ms=200)
    h.runtime.start()
    sub = h.runtime.subscribe("a")
    end = await asyncio.wait_for(_next_of_type(sub, "match_end"), timeout=3)
    assert end["result"] in {"winner", "tie", "draw"}
    assert h.runtime.status == "ended"
    assert h.statuses == ["ended"]


async def test_end_waits_for_the_match_clock_when_the_sleep_wakes_early(made) -> None:
    clock = FakeClock(0)
    h = made(clock=clock, duration_ms=200)
    h.runtime.start()
    sub = h.runtime.subscribe("a")
    _drain(sub)
    await asyncio.sleep(0.3)  # the timer wakes at 200 ms, but the match clock still reads 0
    assert h.runtime.status == "running"
    clock.advance(200)  # the clock now reaches the end time
    end = await asyncio.wait_for(_next_of_type(sub, "match_end"), timeout=2)
    assert end["result"] in {"winner", "tie", "draw"}
    assert h.runtime.status == "ended"


async def _next_of_type(sub: Subscriber, kind: str) -> dict[str, Any]:
    while True:
        msg = await sub.queue.get()
        if msg["type"] == kind:
            return msg


async def test_full_match_runs_from_start_to_end_with_simulated_players(
    made: Callable[..., Harness],
) -> None:
    rng = random.Random(5)
    h = made(clock=WallClock(), duration_ms=400)
    h.runtime.start()
    subs = [h.runtime.subscribe(uid) for uid in PLAYERS]
    started = 0
    ended: dict[str, Any] | None = None
    deadline = asyncio.get_running_loop().time() + 3
    while ended is None and asyncio.get_running_loop().time() < deadline:
        player = rng.choice(PLAYERS)
        match = h.runtime.match
        if match.owned_count(player) == 0:
            cell = match.players[player].home  # with no cells, a player can only try home
        else:
            cell = rng.choice(sorted(match.revealed))
        h.runtime.submit(
            "select_cell", player, {"cell": list(cell), "difficulty": rng.choice(DIFFICULTIES)}
        )
        await asyncio.sleep(0.01)
        for sub in subs:
            for msg in _drain(sub):
                started += msg["type"] == "attempt_started"
                if msg["type"] == "match_end":
                    ended = msg
    assert ended is not None, "the match did not end on time"
    assert started > 0
    assert h.statuses == ["ended"]


async def test_stalled_player_does_not_slow_the_others(made: Callable[..., Harness]) -> None:
    h = made()
    h.runtime.start()
    stalled = h.runtime.subscribe("a", max_outbound=1)  # the snapshot fills it; it never reads
    fast = h.runtime.subscribe("b")
    _drain(fast)

    h.runtime.submit("select_cell", "a", {"cell": list(HOME_A), "difficulty": "easy"})
    h.runtime.submit("submit_answer", "a", {"attempt_id": "att-1", "answer": "42"})
    h.runtime.submit("select_cell", "b", {"cell": [-4, 0], "difficulty": "easy"})
    await h.settle()

    assert stalled.closed
    assert h.runtime.status == "running"
    updates = [m for m in _drain(fast) if m["type"] == "cell_update"]
    assert {tuple(m["cell"]) for m in updates} == {HOME_A}  # a captured its home tile
    assert h.runtime.match.owner_of(HOME_A) == "a"


async def test_every_command_reaches_the_writer_in_order(made: Callable[..., Harness]) -> None:
    h = made()
    h.runtime.start()
    h.runtime.submit("select_cell", "a", {"cell": [0, 0], "difficulty": "easy"})  # rejected
    h.runtime.submit("select_cell", "a", {"cell": list(HOME_A), "difficulty": "easy"})
    h.runtime.submit("disconnect", "a", {})
    await h.settle()
    await h.flush()
    assert [r.seq for r in h.memory.records] == [1, 2, 3]
    assert [r.command.kind for r in h.memory.records] == [
        "select_cell",
        "select_cell",
        "disconnect",
    ]


async def test_snapshot_shows_the_live_state(made: Callable[..., Harness]) -> None:
    h = made()
    h.runtime.start()
    h.runtime.submit("select_cell", "a", {"cell": list(HOME_A), "difficulty": "easy"})
    h.runtime.submit("submit_answer", "a", {"attempt_id": "att-1", "answer": "42"})
    await h.settle()
    snap = h.runtime.snapshot_for("a")
    assert snap["type"] == "snapshot"
    assert snap["seq"] == h.runtime.match.events[-1].seq
    assert snap["active_attempt"] is None
    assert {
        "cell": list(HOME_A),
        "owner": "a",
        "difficulty": "easy",
        "record_ms": 300,
        "reinforced": False,
    } in snap["owned"]
    assert snap["players"][0] == {"user_id": "a", "cells": 1, "eliminated": False}
    assert snap["resumed"] is False
    assert snap["time_left_ms"] == 600_000


async def test_unknown_player_cannot_subscribe(made: Callable[..., Harness]) -> None:
    h = made()
    with pytest.raises(KeyError):
        h.runtime.subscribe("stranger")
