"""Links a connection to its player's match: snapshot, live events and player commands."""

from __future__ import annotations

import asyncio
from typing import Any

from app.gateway.connection import CLOSE_NORMAL, CLOSE_OVERLOADED, Connection
from app.gateway.protocol import CancelAttempt, Pong, SelectCell, SubmitAnswer
from app.runtime.match_runtime import Subscriber
from app.runtime.registry import MatchRegistry

POLL_SECONDS = 0.5


def rejected(code: str) -> dict[str, Any]:
    return {"seq": None, "type": "rejected", "code": code}


async def attach(conn: Connection, registry: MatchRegistry) -> None:
    """Join the player's match, if they have one. The first message is a snapshot."""
    if conn.user_id is None:
        return
    match_id = registry.match_for_user(conn.user_id)
    runtime = registry.get(match_id) if match_id is not None else None
    if runtime is None:
        return
    await runtime.settled()  # a disconnect queued just before must be applied first
    sub = runtime.subscribe(conn.user_id)
    conn.runtime = runtime
    conn.subscriber = sub
    conn.pump = asyncio.create_task(_pump(conn, sub))


def detach(conn: Connection) -> None:
    """Leave the match. A disconnect voids the player's attempt in progress."""
    if conn.pump is not None:
        conn.pump.cancel()
        conn.pump = None
    if conn.runtime is not None and conn.subscriber is not None:
        conn.runtime.detach(conn.subscriber)
    conn.runtime = None
    conn.subscriber = None


def replace_previous(connections: set[Connection], user_id: str) -> None:
    """A player who connects again replaces the older connection. Only one is live at a time."""
    for old in [c for c in connections if c.user_id == user_id]:
        detach(old)
        old.stop(CLOSE_NORMAL, "replaced by a new connection")
        connections.discard(old)


async def _pump(conn: Connection, sub: Subscriber) -> None:
    """Forward the match's messages to the connection until it is detached."""
    while True:
        try:
            message = await asyncio.wait_for(sub.queue.get(), timeout=POLL_SECONDS)
        except TimeoutError:
            if sub.closed:
                conn.stop(CLOSE_OVERLOADED, "too slow")
                return
            continue
        conn.send(message)


def route(conn: Connection, command: SelectCell | SubmitAnswer | CancelAttempt | Pong) -> None:
    """Send a validated client message to the match. The answer time is taken on receipt."""
    if isinstance(command, Pong):
        if (
            conn.latency.pong_received(command.ts)
            and conn.runtime is not None
            and conn.user_id is not None
        ):
            conn.runtime.submit("record_rtt", conn.user_id, {"rtt_ms": conn.latency.samples[-1]})
        return

    runtime, user_id = conn.runtime, conn.user_id
    if runtime is None or user_id is None:
        conn.send(rejected("not_in_match"))
        return
    if isinstance(command, SelectCell):
        kind = "select_cell"
        args: dict[str, Any] = {"cell": list(command.cell), "difficulty": command.difficulty}
    elif isinstance(command, SubmitAnswer):
        kind = "submit_answer"
        args = {
            "attempt_id": command.attempt_id,
            "answer": command.answer,
            "received_ms": runtime.match.clock.now_ms(),
        }
    else:
        kind = "cancel_attempt"
        args = {"attempt_id": command.attempt_id}
    if not runtime.submit(kind, user_id, args):
        conn.send(rejected("server_busy"))
