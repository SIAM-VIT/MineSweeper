"""Export and restore: a restored match replays to the same state as the original."""

import asyncio
from pathlib import Path

import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncEngine

from app.engine.questions import PLACEHOLDER_ANSWER
from app.engine.replay import replay
from app.engine.rules import RulesConfig
from app.ops.export import export_finished, import_file
from app.persistence.event_writer import EventWriter
from app.persistence.repository import EventRecord, load_match, read_commands
from app.persistence.tables import matches, users
from app.runtime.clock import WallClock
from app.runtime.registry import MatchRegistry
from tests.helpers import PLAYERS
from tests.test_replay import _state
from tests.test_runtime_db import _users, _writer

pytestmark = pytest.mark.asyncio
CONFIG = RulesConfig(grid_radius=5, match_duration_ms=1500)


async def _play_one_match(
    engine: AsyncEngine,
) -> tuple[MatchRegistry, EventWriter[EventRecord], str]:
    await _users(engine)
    writer = _writer(engine)
    registry = MatchRegistry(engine, writer, WallClock(), CONFIG)
    match_id = await registry.create(list(PLAYERS))
    runtime = registry.get(match_id)
    assert runtime is not None
    sub = runtime.subscribe("a")
    runtime.submit(
        "select_cell", "a", {"cell": list(runtime.match.players["a"].home), "difficulty": "easy"}
    )
    attempt_id: str | None = None
    while attempt_id is None:
        msg = await asyncio.wait_for(sub.queue.get(), timeout=2)
        if msg["type"] == "attempt_started":
            attempt_id = msg["attempt_id"]
    runtime.submit(
        "submit_answer", "a", {"attempt_id": attempt_id, "answer": str(PLACEHOLDER_ANSWER)}
    )
    while runtime.status == "running":
        await asyncio.sleep(0.02)
    await writer.flush()
    return registry, writer, match_id


async def test_exported_match_restores_to_the_same_state(
    engine: AsyncEngine, tmp_path: Path
) -> None:
    registry, writer, match_id = await _play_one_match(engine)
    try:
        original = registry.get(match_id)
        assert original is not None
        assert original.match.cells[tuple(original.match.players["a"].home)].owner == "a"

        path = tmp_path / "backup.jsonl"
        assert await export_finished(engine, path) == 1

        # Remove the match and its players, then restore them from the file.
        async with engine.begin() as conn:
            await conn.execute(delete(matches))
            await conn.execute(delete(users))
        summary = await import_file(engine, path)
        assert summary.matches_restored == 1
        assert summary.users_created == len(PLAYERS)

        async with engine.connect() as conn:
            record = await load_match(conn, match_id)
            commands = await read_commands(conn, match_id)
        assert record is not None
        replayed = replay(
            record.seed, record.config, record.player_ids, record.started_at_ms, commands
        )
        assert _state(replayed) == _state(original.match)

        again = await import_file(engine, path)
        assert again.matches_restored == 0
        assert again.matches_skipped == 1
    finally:
        await registry.remove(match_id)
        await writer.stop()
