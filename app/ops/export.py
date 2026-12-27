"""Export finished matches to a JSON Lines file, and restore them from one.

The file holds, for each exported match, the users who played in it, then the match header,
then its events in sequence order. Password hashes are included so that restored players can
log in again. Treat an export file like the database itself.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, TextIO

from sqlalchemy.ext.asyncio import AsyncEngine

from app.engine.replay import Command
from app.engine.rules import RulesConfig
from app.persistence.repository import (
    EventRecord,
    append_events,
    create_match,
    create_user,
    finished_match_ids,
    get_users,
    load_match,
    match_status,
    read_event_records,
    set_match_status,
)


@dataclass(frozen=True)
class ImportSummary:
    users_created: int
    matches_restored: int
    matches_skipped: int


def _open_private(path: Path) -> TextIO:
    """Create or truncate `path` so only its owner can read it. Password hashes are inside."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.chmod(path, 0o600)  # an existing file keeps its old mode through O_TRUNC
    return os.fdopen(fd, "w", encoding="utf-8")


def _write(out: TextIO, record: dict[str, Any]) -> None:
    out.write(json.dumps(record, separators=(",", ":")) + "\n")


async def export_finished(engine: AsyncEngine, path: Path) -> int:
    """Write every finished match to `path`. Returns the number of matches written."""
    exported = 0
    seen_users: set[str] = set()
    with _open_private(path) as out:
        async with engine.connect() as conn:
            for match_id in await finished_match_ids(conn):
                record = await load_match(conn, match_id)
                status = await match_status(conn, match_id)
                if record is None or status is None:
                    continue
                for user in await get_users(conn, record.player_ids):
                    if user.id not in seen_users:
                        seen_users.add(user.id)
                        _write(
                            out,
                            {
                                "record": "user",
                                "id": user.id,
                                "username": user.username,
                                "password_hash": user.password_hash,
                            },
                        )
                _write(
                    out,
                    {
                        "record": "match",
                        "id": record.id,
                        "seed": record.seed,
                        "config": asdict(record.config),
                        "started_at_ms": record.started_at_ms,
                        "status": status,
                        "players": record.player_ids,
                    },
                )
                for event in await read_event_records(conn, match_id):
                    _write(
                        out,
                        {
                            "record": "event",
                            "match_id": event.match_id,
                            "seq": event.seq,
                            "at_ms": event.command.at_ms,
                            "kind": event.command.kind,
                            "user_id": event.command.user_id,
                            "args": event.command.args,
                        },
                    )
                exported += 1
    return exported


async def import_file(engine: AsyncEngine, path: Path) -> ImportSummary:
    """Restore users and matches from an export. Matches already in the database are skipped."""
    users_created = restored = skipped = 0
    header: dict[str, Any] | None = None
    events: list[dict[str, Any]] = []
    with path.open(encoding="utf-8") as src:
        for line in src:
            if not line.strip():
                continue
            item = json.loads(line)
            kind = item.get("record")
            if kind == "user":
                users_created += await _ensure_user(engine, item)
            elif kind == "match":
                if header is not None:
                    if await _restore_match(engine, header, events):
                        restored += 1
                    else:
                        skipped += 1
                header, events = item, []
            elif kind == "event" and header is not None and item["match_id"] == header["id"]:
                events.append(item)
            else:
                raise ValueError(f"unexpected record in export: {kind!r}")
    if header is not None:
        if await _restore_match(engine, header, events):
            restored += 1
        else:
            skipped += 1
    return ImportSummary(users_created, restored, skipped)


async def _ensure_user(engine: AsyncEngine, item: dict[str, Any]) -> int:
    async with engine.begin() as conn:
        if await get_users(conn, [item["id"]]):
            return 0
        await create_user(conn, item["id"], item["username"], item["password_hash"])
        return 1


async def _restore_match(
    engine: AsyncEngine, header: dict[str, Any], events: list[dict[str, Any]]
) -> bool:
    """Store one match with its events in one transaction. False if it is already stored."""
    seqs = [e["seq"] for e in events]
    if seqs != list(range(1, len(events) + 1)):
        raise ValueError(f"match {header['id']}: events are missing or out of order")
    records = [
        EventRecord(
            header["id"],
            e["seq"],
            Command(at_ms=e["at_ms"], kind=e["kind"], user_id=e["user_id"], args=e["args"]),
        )
        for e in events
    ]
    async with engine.begin() as conn:
        if await load_match(conn, header["id"]) is not None:
            return False
        await create_match(
            conn,
            match_id=header["id"],
            seed=header["seed"],
            config=RulesConfig(**header["config"]),
            started_at_ms=header["started_at_ms"],
            player_ids=list(header["players"]),
        )
        await set_match_status(conn, header["id"], header["status"])
        await append_events(conn, records)
    return True
