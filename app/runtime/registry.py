"""Creates, finds, removes and restores live matches."""

from functools import partial
from uuid import uuid4

from sqlalchemy.ext.asyncio import AsyncEngine

from app.engine.clock import Clock
from app.engine.match import Match
from app.engine.replay import rebuild
from app.engine.rules import RulesConfig
from app.persistence.event_writer import EventWriter
from app.persistence.repository import (
    EventRecord,
    create_match,
    load_match,
    read_commands,
    running_match_ids,
    set_match_status,
)
from app.runtime.match_runtime import MatchRuntime


class MatchRegistry:
    def __init__(
        self,
        engine: AsyncEngine,
        writer: EventWriter[EventRecord],
        clock: Clock,
        config: RulesConfig | None = None,
    ) -> None:
        self._engine = engine
        self._writer = writer
        self._clock = clock
        self._config = config or RulesConfig()
        self._runtimes: dict[str, MatchRuntime] = {}
        self._match_of_user: dict[str, str] = {}

    def get(self, match_id: str) -> MatchRuntime | None:
        return self._runtimes.get(match_id)

    def match_for_user(self, user_id: str) -> str | None:
        return self._match_of_user.get(user_id)

    def active_count(self) -> int:
        return sum(1 for runtime in self._runtimes.values() if runtime.status == "running")

    async def create(self, player_ids: list[str], match_id: str | None = None) -> str:
        """Start a match with exactly six players. The id is given by the lobby, or made here."""
        match_id = match_id or uuid4().hex
        if match_id in self._runtimes:
            raise ValueError(f"match {match_id} already exists")
        seed = uuid4().hex
        match = Match(seed, self._config, self._clock, player_ids)  # checks the player count
        started_at = match.end_at_ms - self._config.match_duration_ms
        async with self._engine.begin() as conn:
            await create_match(
                conn,
                match_id=match_id,
                seed=seed,
                config=self._config,
                started_at_ms=started_at,
                player_ids=player_ids,
            )
        runtime = self._new_runtime(match_id, match, next_seq=1, resumed=False)
        self._activate(match_id, runtime)
        return match_id

    async def remove(self, match_id: str) -> bool:
        """Stop a match and forget it. Its stored log stays in the database."""
        runtime = self._runtimes.pop(match_id, None)
        if runtime is None:
            return False
        for user_id in runtime.match.players:
            if self._match_of_user.get(user_id) == match_id:
                del self._match_of_user[user_id]
        await runtime.stop()
        return True

    async def restore_running(self) -> list[str]:
        """After a restart, rebuild every match that was still running from its stored log."""
        async with self._engine.connect() as conn:
            ids = await running_match_ids(conn)
        restored: list[str] = []
        for match_id in ids:
            if match_id not in self._runtimes:
                await self._restore(match_id)
                restored.append(match_id)
        return restored

    async def _restore(self, match_id: str) -> None:
        async with self._engine.connect() as conn:
            record = await load_match(conn, match_id)
            commands = await read_commands(conn, match_id)
        if record is None:
            raise KeyError(match_id)
        match, clock = rebuild(
            record.seed, record.config, record.player_ids, record.started_at_ms, commands
        )
        clock.live = self._clock
        runtime = self._new_runtime(match_id, match, next_seq=len(commands) + 1, resumed=True)

        # A crash can lose the last ~200 ms of commands, so every attempt in progress is
        # cancelled. Each cancel is applied and saved before the match goes live. A second
        # crash then replays the cancels too, so the state stays the same.
        failed_before = self._writer.failed_batches
        for user_id in list(match.players):
            if match.players[user_id].active_attempt is not None:
                runtime.apply_now("disconnect", user_id, {})
        await self._writer.flush()
        if self._writer.failed_batches != failed_before:
            raise RuntimeError(f"could not save recovery commands for match {match_id}")

        self._activate(match_id, runtime)

    def _new_runtime(
        self, match_id: str, match: Match, *, next_seq: int, resumed: bool
    ) -> MatchRuntime:
        return MatchRuntime(
            match,
            match_id,
            self._writer,
            next_seq=next_seq,
            set_status=partial(self._set_status, match_id),
            resumed=resumed,
        )

    def _activate(self, match_id: str, runtime: MatchRuntime) -> None:
        self._runtimes[match_id] = runtime
        for user_id in runtime.match.players:
            self._match_of_user[user_id] = match_id
        runtime.start()

    async def _set_status(self, match_id: str, status: str) -> None:
        async with self._engine.begin() as conn:
            await set_match_status(conn, match_id, status)