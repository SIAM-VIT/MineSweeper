"""Lobby seats: six per match, no overfill under concurrent joins, and failed starts are safe."""

import asyncio

import pytest

from app.runtime.lobby import SEATS, AlreadySeated, Lobby
from tests.gateway_helpers import FakeRegistry

pytestmark = pytest.mark.asyncio


async def test_concurrent_joins_never_overfill_a_match() -> None:
    fake = FakeRegistry()
    lobby = Lobby(fake.create, fake.match_for_user)
    users = [f"user-{i}" for i in range(20)]
    results = await asyncio.gather(*(lobby.join(u) for u in users))

    started = [r for r in results if r.started]
    assert len(started) == 3  # 18 players make three full matches
    assert all(r.seats_taken == SEATS for r in started)
    for match_id in {r.match_id for r in started}:
        runtime = fake.get(match_id)
        assert runtime is not None
        assert len(runtime.match.players) == SEATS

    waiting = lobby.listing()
    assert len(waiting) == 1
    assert len(waiting[0].players) == 2


async def test_a_player_cannot_take_two_seats() -> None:
    fake = FakeRegistry()
    lobby = Lobby(fake.create, fake.match_for_user)
    await lobby.join("user-1")
    with pytest.raises(AlreadySeated):
        await lobby.join("user-1")


async def test_a_player_in_a_running_match_cannot_join_again() -> None:
    fake = FakeRegistry()
    lobby = Lobby(fake.create, fake.match_for_user)
    for i in range(SEATS):
        await lobby.join(f"user-{i}")
    with pytest.raises(AlreadySeated):
        await lobby.join("user-0")


async def test_a_failed_start_keeps_the_room_and_the_other_players() -> None:
    async def broken_create(players: list[str], match_id: str) -> str:
        raise RuntimeError("database unavailable")

    lobby = Lobby(broken_create, lambda user_id: None)
    for i in range(SEATS - 1):
        await lobby.join(f"user-{i}")
    with pytest.raises(RuntimeError):
        await lobby.join("user-last")
    (room,) = lobby.listing()
    assert room.players == [f"user-{i}" for i in range(SEATS - 1)]
