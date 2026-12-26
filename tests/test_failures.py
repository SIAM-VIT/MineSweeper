"""Failures during play: the database goes away, and the match keeps going."""

import asyncio

import pytest

from app.engine.match import Match
from app.engine.rules import RulesConfig
from app.persistence.event_writer import EventWriter
from app.runtime.match_runtime import MatchRuntime, Subscriber
from tests.helpers import PLAYERS, FakeClock

pytestmark = pytest.mark.asyncio
CONFIG = RulesConfig(grid_radius=5)
HOME_A = (4, 0)


async def _noop_status(_: str) -> None:
    return None


def _drain(sub: Subscriber) -> list[dict[str, object]]:
    out: list[dict[str, object]] = []
    while not sub.queue.empty():
        out.append(sub.queue.get_nowait())
    return out


async def test_match_keeps_playing_while_the_database_is_down() -> None:
    attempts: list[int] = []

    async def down(batch: list[object]) -> None:
        attempts.append(len(batch))
        raise OSError("database unreachable")

    writer: EventWriter[object] = EventWriter(
        down,
        max_queue=10_000,
        batch_size=50,
        flush_interval_s=0.01,
        max_retries=1,
        retry_backoff_s=0.0,
    )
    writer.start()
    match = Match("seed-1", CONFIG, FakeClock(0), PLAYERS)
    runtime = MatchRuntime(match, "m1", writer, next_seq=1, set_status=_noop_status)
    runtime.start()
    try:
        sub = runtime.subscribe("a")
        runtime.submit("select_cell", "a", {"cell": list(HOME_A), "difficulty": "easy"})
        await asyncio.sleep(0.1)  # several flush attempts fail in this time

        assert attempts, "the writer should have tried to save"
        assert writer.failed_batches >= 1
        assert runtime.status == "running"
        assert any(m["type"] == "attempt_started" for m in _drain(sub))
    finally:
        await runtime.stop()
        await writer.stop()
