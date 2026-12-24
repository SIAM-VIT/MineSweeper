"""Every SQL statement for the game lives here.

Functions take a connection that the caller has put inside a transaction, so the caller
decides when to commit.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass

from sqlalchemy import insert, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.engine.replay import Command
from app.engine.rules import RulesConfig

from .tables import match_events, match_players, matches, users


class DuplicateUsername(Exception):
    pass


class EventGapError(Exception):
    """Sequence numbers are missing, so some events were lost and the replay is incomplete."""


@dataclass(frozen=True)
class UserRecord:
    id: str
    username: str
    password_hash: str


@dataclass(frozen=True)
class MatchRecord:
    id: str
    seed: str
    config: RulesConfig
    started_at_ms: int
    player_ids: list[str]  # in seat order


@dataclass(frozen=True)
class EventRecord:
    match_id: str
    seq: int
    command: Command


async def create_user(
    conn: AsyncConnection, user_id: str, username: str, password_hash: str
) -> None:
    try:
        # A savepoint keeps the outer transaction usable after a duplicate name.
        async with conn.begin_nested():
            await conn.execute(
                insert(users).values(
                    id=user_id,
                    username=username,
                    username_key=username.lower(),
                    password_hash=password_hash,
                )
            )
    except IntegrityError as exc:
        raise DuplicateUsername(username) from exc


async def get_user_by_username(conn: AsyncConnection, username: str) -> UserRecord | None:
    row = (
        await conn.execute(
            select(users.c.id, users.c.username, users.c.password_hash).where(
                users.c.username_key == username.lower()
            )
        )
    ).first()
    if row is None:
        return None
    return UserRecord(id=row.id, username=row.username, password_hash=row.password_hash)


async def create_match(
    conn: AsyncConnection,
    *,
    match_id: str,
    seed: str,
    config: RulesConfig,
    started_at_ms: int,
    player_ids: list[str],
) -> None:
    await conn.execute(
        insert(matches).values(
            id=match_id,
            seed=seed,
            grid_radius=config.grid_radius,
            config=asdict(config),
            started_at_ms=started_at_ms,
        )
    )
    await conn.execute(
        insert(match_players),
        [
            {"match_id": match_id, "user_id": uid, "seat": seat}
            for seat, uid in enumerate(player_ids)
        ],
    )


async def load_match(conn: AsyncConnection, match_id: str) -> MatchRecord | None:
    row = (
        await conn.execute(
            select(matches.c.seed, matches.c.config, matches.c.started_at_ms).where(
                matches.c.id == match_id
            )
        )
    ).first()
    if row is None:
        return None
    seats = (
        await conn.execute(
            select(match_players.c.user_id)
            .where(match_players.c.match_id == match_id)
            .order_by(match_players.c.seat)
        )
    ).scalars()
    return MatchRecord(
        id=match_id,
        seed=row.seed,
        config=RulesConfig(**row.config),
        started_at_ms=row.started_at_ms,
        player_ids=list(seats),
    )


async def append_events(conn: AsyncConnection, records: list[EventRecord]) -> None:
    if not records:
        return
    await conn.execute(
        insert(match_events),
        [
            {
                "match_id": r.match_id,
                "seq": r.seq,
                "at_ms": r.command.at_ms,
                "kind": r.command.kind,
                "user_id": r.command.user_id,
                "args": r.command.args,
            }
            for r in records
        ],
    )


async def read_commands(conn: AsyncConnection, match_id: str) -> list[Command]:
    """All commands of a match, in sequence order. Raises EventGapError on a missing seq."""
    rows = (
        await conn.execute(
            select(
                match_events.c.seq,
                match_events.c.at_ms,
                match_events.c.kind,
                match_events.c.user_id,
                match_events.c.args,
            )
            .where(match_events.c.match_id == match_id)
            .order_by(match_events.c.seq)
        )
    ).all()
    commands: list[Command] = []
    for expected, row in enumerate(rows, start=1):
        if row.seq != expected:
            raise EventGapError(f"match {match_id}: expected seq {expected}, found {row.seq}")
        commands.append(Command(at_ms=row.at_ms, kind=row.kind, user_id=row.user_id, args=row.args))
    return commands


def make_event_sink(engine: AsyncEngine) -> Callable[[list[EventRecord]], Awaitable[None]]:
    """A sink for EventWriter: each batch is written in one transaction."""

    async def sink(batch: list[EventRecord]) -> None:
        async with engine.begin() as conn:
            await append_events(conn, batch)

    return sink


async def set_match_status(conn: AsyncConnection, match_id: str, status: str) -> None:
    await conn.execute(update(matches).where(matches.c.id == match_id).values(status=status))


async def running_match_ids(conn: AsyncConnection) -> list[str]:
    rows = await conn.execute(
        select(matches.c.id).where(matches.c.status == "running").order_by(matches.c.created_at)
    )
    return list(rows.scalars())