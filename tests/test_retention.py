"""Finished matches release their players at once, expire after retention, and stay readable."""

import asyncio
from collections.abc import Callable

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from app.engine.rules import RulesConfig
from app.persistence.event_writer import EventWriter
from app.persistence.repository import EventRecord
from app.runtime.clock import WallClock
from app.runtime.registry import MatchRegistry
from tests.helpers import PLAYERS
from tests.test_runtime_db import _users, _writer

pytestmark = pytest.mark.asyncio
SHORT = RulesConfig(grid_radius=5, match_duration_ms=1000)


async def _until(condition: Callable[[], bool], timeout_s: float = 5.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout_s
    while not condition():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("condition not reached in time")
        await asyncio.sleep(0.02)


async def test_finished_match_releases_players_and_is_dropped_after_retention(
    engine: AsyncEngine,
) -> None:
    await _users(engine)
    writer: EventWriter[EventRecord] = _writer(engine)
    registry = MatchRegistry(engine, writer, WallClock(), SHORT)
    try:
        match_id = await registry.create(list(PLAYERS))
        assert registry.match_for_user(PLAYERS[0]) == match_id
        runtime = registry.get(match_id)
        assert runtime is not None

        await _until(lambda: registry.match_for_user(PLAYERS[0]) is None)
        assert runtime.status == "ended"
        assert registry.active_count() == 0

        assert await registry.evict_finished(retention_s=3600) == []
        assert registry.get(match_id) is runtime  # still held for quick reads

        assert await registry.evict_finished(retention_s=0) == [match_id]
        assert registry.get(match_id) is None
        assert registry.loaded_count() == 0

        stored = await registry.stored_view(match_id)
        assert stored is not None
        assert stored.status == "ended"
        assert stored.players == list(PLAYERS)
        assert stored.results["outcome"] in {"winner", "tie", "draw"}
        assert set(stored.results["cells"]) == set(PLAYERS)
    finally:
        await writer.stop()


async def test_unknown_match_has_no_stored_view(engine: AsyncEngine) -> None:
    writer: EventWriter[EventRecord] = _writer(engine)
    registry = MatchRegistry(engine, writer, WallClock(), SHORT)
    try:
        assert await registry.stored_view("no-such-match") is None
    finally:
        await writer.stop()
