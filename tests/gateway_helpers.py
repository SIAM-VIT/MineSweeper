"""In-memory stand-in for the match registry, so gateway and REST tests need no database."""

from __future__ import annotations

import asyncio
from typing import Any
from uuid import uuid4

from app.engine.match import Match
from app.engine.rules import RulesConfig
from app.persistence.event_writer import EventWriter
from app.runtime.match_runtime import MatchRuntime
from tests.helpers import FakeClock


async def _discard(batch: list[Any]) -> None:
    return None


async def _no_status(status: str) -> None:
    return None


class FakeRegistry:
    def __init__(self, clock: FakeClock | None = None, duration_ms: int = 600_000) -> None:
        self.clock = clock or FakeClock(0)
        self.config = RulesConfig(grid_radius=5, match_duration_ms=duration_ms)
        self._runtimes: dict[str, MatchRuntime] = {}
        self._match_of: dict[str, str] = {}
        self._writer: EventWriter[Any] = EventWriter(
            _discard, max_queue=100_000, batch_size=200, flush_interval_s=1.0, max_retries=0
        )

    async def create(self, player_ids: list[str], match_id: str | None = None) -> str:
        match_id = match_id or uuid4().hex
        match = Match(uuid4().hex, self.config, self.clock, player_ids)
        runtime = MatchRuntime(match, match_id, self._writer, next_seq=1, set_status=_no_status)
        self._runtimes[match_id] = runtime
        for user_id in player_ids:
            self._match_of[user_id] = match_id
        runtime.start()
        return match_id

    def get(self, match_id: str) -> MatchRuntime | None:
        return self._runtimes.get(match_id)

    def match_for_user(self, user_id: str) -> str | None:
        return self._match_of.get(user_id)

    def active_count(self) -> int:
        return sum(1 for rt in self._runtimes.values() if rt.status == "running")

    def loaded_count(self) -> int:
        return len(self._runtimes)

    async def stored_view(self, match_id: str) -> None:
        return None

    async def evict_loop(self, retention_s: float, every_s: float = 30.0) -> None:
        await asyncio.Event().wait()
