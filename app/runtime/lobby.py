"""Waiting rooms. Players take seats until six are present, then the match starts."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from uuid import uuid4

SEATS = 6

CreateMatch = Callable[[list[str], str], Awaitable[str]]
MatchOf = Callable[[str], str | None]


class AlreadySeated(Exception):
    """The player is already in a waiting room or in a match."""


@dataclass
class Room:
    match_id: str
    players: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class JoinResult:
    match_id: str
    seats_taken: int
    started: bool


class Lobby:
    def __init__(self, create_match: CreateMatch, match_of: MatchOf) -> None:
        self._create = create_match
        self._match_of = match_of
        self._rooms: list[Room] = []
        self._lock = asyncio.Lock()

    def listing(self) -> list[Room]:
        return [Room(room.match_id, list(room.players)) for room in self._rooms]

    def room(self, match_id: str) -> Room | None:
        for room in self._rooms:
            if room.match_id == match_id:
                return Room(room.match_id, list(room.players))
        return None

    async def join(self, user_id: str) -> JoinResult:
        """Take the first free seat. The sixth seat starts the match. Joins are serialised."""
        async with self._lock:
            if self._match_of(user_id) is not None or any(
                user_id in room.players for room in self._rooms
            ):
                raise AlreadySeated(user_id)
            room = next((r for r in self._rooms if len(r.players) < SEATS), None)
            if room is None:
                room = Room(uuid4().hex)
                self._rooms.append(room)
            room.players.append(user_id)
            if len(room.players) < SEATS:
                return JoinResult(room.match_id, len(room.players), started=False)

            self._rooms.remove(room)
            try:
                await self._create(list(room.players), room.match_id)
            except Exception:
                # The match could not be stored. The room keeps its other players.
                room.players.pop()
                self._rooms.insert(0, room)
                raise
            return JoinResult(room.match_id, SEATS, started=True)
