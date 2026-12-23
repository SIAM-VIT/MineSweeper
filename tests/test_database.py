"""Stages 2.2 to 2.4 against a real PostgreSQL: repository, writer and stored replay."""

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from app.engine.replay import Command, replay
from app.persistence.event_writer import EventWriter
from app.persistence.repository import (
    DuplicateUsername,
    EventGapError,
    EventRecord,
    UserRecord,
    append_events,
    create_match,
    create_user,
    get_user_by_username,
    load_match,
    make_event_sink,
    read_commands,
)
from tests.helpers import PLAYERS
from tests.test_replay import CONFIG, START_MS, _session, _state

pytestmark = pytest.mark.asyncio


async def _players_and_match(engine: AsyncEngine, match_id: str = "m1") -> None:
    async with engine.begin() as conn:
        for uid in PLAYERS:
            await create_user(conn, uid, f"user_{uid}", "hash")
        await create_match(
            conn,
            match_id=match_id,
            seed="seed-1",
            config=CONFIG,
            started_at_ms=START_MS,
            player_ids=list(PLAYERS),
        )


async def test_user_is_found_by_name_ignoring_case(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        await create_user(conn, "u1", "Player_One", "hash-1")
    async with engine.connect() as conn:
        found = await get_user_by_username(conn, "player_one")
        missing = await get_user_by_username(conn, "nobody")
    assert found == UserRecord("u1", "Player_One", "hash-1")
    assert missing is None


async def test_duplicate_name_ignoring_case_is_refused(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        await create_user(conn, "u1", "Alpha", "h")
    with pytest.raises(DuplicateUsername):
        async with engine.begin() as conn:
            await create_user(conn, "u2", "ALPHA", "h")


async def test_match_loads_with_its_players_in_seat_order(engine: AsyncEngine) -> None:
    await _players_and_match(engine)
    async with engine.connect() as conn:
        match = await load_match(conn, "m1")
    assert match is not None
    assert match.config == CONFIG
    assert match.player_ids == list(PLAYERS)
    assert match.started_at_ms == START_MS


async def test_events_are_read_back_in_sequence_order(engine: AsyncEngine) -> None:
    await _players_and_match(engine)
    cmds = [
        Command(START_MS + 5, "select_cell", "a", {"cell": [1, 0], "difficulty": "hard"}),
        Command(START_MS + 9, "record_rtt", "b", {"rtt_ms": 40}),
        Command(START_MS + 12, "tick", "c"),
    ]
    async with engine.begin() as conn:
        await append_events(conn, [EventRecord("m1", i + 1, c) for i, c in enumerate(cmds)])
    async with engine.connect() as conn:
        assert await read_commands(conn, "m1") == cmds


async def test_missing_sequence_number_is_detected(engine: AsyncEngine) -> None:
    await _players_and_match(engine)
    tick = Command(START_MS, "tick", "a")
    async with engine.begin() as conn:
        await append_events(conn, [EventRecord("m1", 1, tick), EventRecord("m1", 3, tick)])
    async with engine.connect() as conn:
        with pytest.raises(EventGapError):
            await read_commands(conn, "m1")


async def test_duplicate_sequence_number_is_refused(engine: AsyncEngine) -> None:
    await _players_and_match(engine)
    tick = Command(START_MS, "tick", "a")
    with pytest.raises(IntegrityError):
        async with engine.begin() as conn:
            await append_events(conn, [EventRecord("m1", 1, tick), EventRecord("m1", 1, tick)])


async def test_stored_match_replays_to_the_live_state(engine: AsyncEngine) -> None:
    """Stage 2.4 exit criterion, against the database: the stored log replays exactly."""
    live, cmds = _session(11)
    await _players_and_match(engine)
    async with engine.begin() as conn:
        await append_events(conn, [EventRecord("m1", i + 1, c) for i, c in enumerate(cmds)])
    async with engine.connect() as conn:
        record = await load_match(conn, "m1")
        stored = await read_commands(conn, "m1")
    assert record is not None
    replayed = replay(record.seed, record.config, record.player_ids, record.started_at_ms, stored)
    assert _state(replayed) == _state(live)


async def test_writer_stores_queued_records_in_the_database(engine: AsyncEngine) -> None:
    await _players_and_match(engine)
    writer = EventWriter(
        make_event_sink(engine),
        max_queue=100,
        batch_size=2,
        flush_interval_s=0.01,
        max_retries=0,
    )
    tick = Command(START_MS, "tick", "a")
    for seq in range(1, 6):
        assert writer.submit(EventRecord("m1", seq, tick))
    await writer.flush()
    async with engine.connect() as conn:
        assert len(await read_commands(conn, "m1")) == 5
    assert writer.failed_batches == 0


async def test_writer_survives_an_unreachable_database_and_recovers(engine: AsyncEngine) -> None:
    """Stage 2.3 exit criterion. Port 1 has no server, so every write fails with a real
    connection error. Writes then go to the working database again."""
    await _players_and_match(engine)
    dead = create_async_engine(
        "postgresql+asyncpg://app:app@localhost:1/app_test", poolclass=NullPool
    )
    target = {"engine": dead}

    async def sink(batch: list[EventRecord]) -> None:
        await make_event_sink(target["engine"])(batch)

    async def no_sleep(_: float) -> None:
        return None

    writer = EventWriter(
        sink,
        max_queue=100,
        batch_size=10,
        flush_interval_s=0.01,
        max_retries=1,
        retry_backoff_s=0.0,
        sleep=no_sleep,
    )
    tick = Command(START_MS, "tick", "a")
    for seq in range(1, 4):
        writer.submit(EventRecord("m1", seq, tick))
    await writer.flush()  # must not raise
    assert writer.failed_batches == 1
    assert writer.failed_records == 3

    target["engine"] = engine  # the database is back
    for seq in range(4, 6):
        writer.submit(EventRecord("m1", seq, tick))
    await writer.flush()
    await dead.dispose()

    # Records 1 to 3 were lost while the database was down. The gap shows it.
    async with engine.connect() as conn:
        with pytest.raises(EventGapError):
            await read_commands(conn, "m1")