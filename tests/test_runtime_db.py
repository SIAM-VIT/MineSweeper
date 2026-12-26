"""Match registry and crash recovery, against PostgreSQL."""

import asyncio

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from app.engine.replay import replay
from app.engine.rules import RulesConfig
from app.persistence.event_writer import EventWriter
from app.persistence.repository import (
    EventRecord,
    create_user,
    load_match,
    make_event_sink,
    read_commands,
)
from app.runtime.clock import WallClock
from app.runtime.registry import MatchRegistry
from tests.helpers import PLAYERS
from tests.test_replay import _state

pytestmark = pytest.mark.asyncio
CONFIG = RulesConfig(grid_radius=5)


async def _users(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        for uid in PLAYERS:
            await create_user(conn, uid, f"user_{uid}", "hash")


def _writer(engine: AsyncEngine) -> EventWriter[EventRecord]:
    writer = EventWriter(
        make_event_sink(engine),
        max_queue=10_000,
        batch_size=50,
        flush_interval_s=0.01,
        max_retries=2,
        retry_backoff_s=0.0,
    )
    writer.start()
    return writer


def _owners(registry: MatchRegistry, match_id: str) -> dict[tuple[int, int], str]:
    rt = registry.get(match_id)
    assert rt is not None
    return {c: s.owner for c, s in rt.match.cells.items()}


async def test_registry_creates_and_removes_six_player_matches(engine: AsyncEngine) -> None:
    await _users(engine)
    writer = _writer(engine)
    registry = MatchRegistry(engine, writer, WallClock(), CONFIG)
    try:
        with pytest.raises(ValueError):
            await registry.create(list(PLAYERS[:5]))
        match_id = await registry.create(list(PLAYERS))
        assert registry.get(match_id) is not None
        assert await registry.remove(match_id) is True
        assert registry.get(match_id) is None
        assert await registry.remove(match_id) is False
    finally:
        await writer.stop()


async def test_crash_mid_match_recovers_to_the_stored_state(engine: AsyncEngine) -> None:
    await _users(engine)
    writer = _writer(engine)
    registry = MatchRegistry(engine, writer, WallClock(), CONFIG)
    match_id = await registry.create(list(PLAYERS))
    rt = registry.get(match_id)
    assert rt is not None
    homes = {uid: rt.match.players[uid].home for uid in PLAYERS}

    # Player a captures its home, then starts a second attempt that is still in progress.
    rt.submit("select_cell", "a", {"cell": list(homes["a"]), "difficulty": "easy"})
    rt.submit("submit_answer", "a", {"attempt_id": "att-1", "answer": "42"})
    rt.submit("select_cell", "a", {"cell": [3, 0], "difficulty": "easy"})
    await asyncio.sleep(0.3)
    owners_before_crash = _owners(registry, match_id)
    assert owners_before_crash[homes["a"]] == "a"
    assert rt.match.players["a"].active_attempt is not None

    # Crash: the match is lost. Every command applied so far is saved first, so the restart
    # can be checked exactly. Commands still queued at a real crash may be lost (about 200 ms).
    await writer.stop()
    await registry.remove(match_id)

    # First restart: the attempt in progress is cancelled, ownership is unchanged.
    writer2 = _writer(engine)
    registry2 = MatchRegistry(engine, writer2, WallClock(), CONFIG)
    try:
        assert await registry2.restore_running() == [match_id]
        rt2 = registry2.get(match_id)
        assert rt2 is not None
        assert rt2.resumed
        assert rt2.snapshot_for("a")["resumed"] is True
        assert _owners(registry2, match_id) == owners_before_crash
        assert rt2.match.players["a"].active_attempt is None

        # The stored log, replayed, gives exactly the restored state.
        await asyncio.sleep(0.2)
        async with engine.connect() as conn:
            record = await load_match(conn, match_id)
            assert record is not None
            stored = await read_commands(conn, match_id)
        rebuilt = replay(
            record.seed, record.config, record.player_ids, record.started_at_ms, stored
        )
        assert _state(rebuilt) == _state(rt2.match)

        # A new attempt starts after the restore and is in progress.
        rt2.submit("select_cell", "c", {"cell": list(homes["c"]), "difficulty": "easy"})
        await asyncio.sleep(0.2)
        assert rt2.match.players["c"].active_attempt is not None
        owners_second = _owners(registry2, match_id)
    finally:
        await registry2.remove(match_id)
        await writer2.stop()

    # Second crash right after that: the attempt started since the first restart is cancelled
    # again, and every cell has the same owner as before.
    writer3 = _writer(engine)
    registry3 = MatchRegistry(engine, writer3, WallClock(), CONFIG)
    try:
        assert await registry3.restore_running() == [match_id]
        rt3 = registry3.get(match_id)
        assert rt3 is not None
        assert rt3.match.players["c"].active_attempt is None
        assert _owners(registry3, match_id) == owners_second
    finally:
        await registry3.remove(match_id)
        await writer3.stop()
