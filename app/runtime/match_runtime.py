"""One live match: a task that applies commands in order and routes the results to players.

Every command is saved to the writer before it is applied, so the stored log holds everything
the match did, including rejected commands. Sends to players never wait. A player whose
outbound queue is full is disconnected, and the match carries on.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from app.core.alerts import alert
from app.core.metrics import Metrics
from app.engine.match import Event, Match, RuleViolation
from app.engine.replay import Command, apply
from app.persistence.event_writer import EventWriter
from app.persistence.repository import EventRecord
from app.runtime.clock import PinnedClock
from app.runtime.snapshot import snapshot

log = logging.getLogger(__name__)

SYSTEM_USER = "system"
DEFAULT_MAX_PENDING = 1_000
SETTLE_TIMEOUT_SECONDS = 2.0
DEFAULT_MAX_OUTBOUND = 200
# Internal errors in one match are logged per command. This many raises an alert.
MATCH_ERROR_ALERT_AT = 5


@dataclass(eq=False)
class Subscriber:
    user_id: str
    queue: asyncio.Queue[dict[str, Any]]
    closed: bool = False


@dataclass(frozen=True)
class _Pending:
    kind: str
    user_id: str
    args: dict[str, Any]


class MatchRuntime:
    def __init__(
        self,
        match: Match,
        match_id: str,
        writer: EventWriter[EventRecord],
        *,
        next_seq: int,
        set_status: Callable[[str], Awaitable[None]],
        resumed: bool = False,
        max_pending: int = DEFAULT_MAX_PENDING,
        metrics: Metrics | None = None,
    ) -> None:
        self.match = match
        self.match_id = match_id
        self.resumed = resumed
        self.status = match.status
        self._writer = writer
        self._next_seq = next_seq
        self._set_status = set_status
        self._queue: asyncio.Queue[_Pending] = asyncio.Queue(maxsize=max_pending)
        self._subscribers: dict[str, Subscriber] = {}
        self._task: asyncio.Task[None] | None = None
        self._timer: asyncio.Task[None] | None = None
        self._metrics = Metrics() if metrics is None else metrics
        self._clock = PinnedClock(match.clock)
        match.clock = self._clock
        self._internal_errors = 0
        # Events before this index were already sent (or came from a replay before a restart).
        self._routed = len(match.events)

    # ----- players ---------------------------------------------------------

    def subscribe(self, user_id: str, max_outbound: int = DEFAULT_MAX_OUTBOUND) -> Subscriber:
        """Connect a player. Their first message is a snapshot of the match."""
        if user_id not in self.match.players:
            raise KeyError(user_id)
        sub = Subscriber(user_id, asyncio.Queue(maxsize=max_outbound))
        self._subscribers[user_id] = sub
        self._deliver(sub, self.snapshot_for(user_id))
        return sub

    def detach(self, sub: Subscriber) -> None:
        """Disconnect a player. Only the current subscriber counts, so a replaced one is ignored.

        A disconnect voids the player's attempt in progress, and it is queued before any newer
        subscriber can send commands.
        """
        if self._subscribers.get(sub.user_id) is sub:
            del self._subscribers[sub.user_id]
            self.submit("disconnect", sub.user_id, {})

    async def settled(self) -> None:
        """Wait until the commands already queued have been applied, so a snapshot is current."""
        if self.status != "running":
            return
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(SETTLE_TIMEOUT_SECONDS):
                await self._queue.join()

    def submit(self, kind: str, user_id: str, args: dict[str, Any]) -> bool:
        """Queue a command. Returns False when the queue is full; the command is then refused."""
        try:
            self._queue.put_nowait(_Pending(kind, user_id, args))
        except asyncio.QueueFull:
            return False
        return True

    def apply_now(self, kind: str, user_id: str, args: dict[str, Any]) -> None:
        """Apply one command straight away, before the loop starts. Used when restoring."""
        self._handle(_Pending(kind, user_id, args))

    def snapshot_for(self, user_id: str) -> dict[str, Any]:
        return snapshot(self.match, user_id, resumed=self.resumed)

    # ----- lifecycle -------------------------------------------------------

    def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name=f"match-{self.match_id}")
        self._timer = asyncio.create_task(self._end_on_time(), name=f"end-{self.match_id}")

    async def stop(self) -> None:
        """Stop without saving anything more. Used when a match is removed."""
        self._cancel_timer()
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task

    async def _run(self) -> None:
        try:
            while self.status == "running":
                pending = await self._queue.get()
                try:
                    self._handle(pending)
                finally:
                    self._queue.task_done()
        except Exception:
            # Unrecoverable: a bug in the match loop itself, not in one command.
            log.exception(
                "match task failed; marking it aborted", extra={"match_id": self.match_id}
            )
            self.status = "aborted"
        await self._finish()

    async def _end_on_time(self) -> None:
        # The sleep is on the monotonic clock and the match reads wall-clock time, so a sleep
        # can wake a little early. Sleep again until the match clock has reached the end.
        remaining_ms = self.match.end_at_ms - self.match.clock.now_ms()
        while remaining_ms > 0:
            await asyncio.sleep(remaining_ms / 1000)
            remaining_ms = self.match.end_at_ms - self.match.clock.now_ms()
        await self._queue.put(_Pending("tick", SYSTEM_USER, {}))

    def _cancel_timer(self) -> None:
        if self._timer is not None and not self._timer.done():
            self._timer.cancel()

    async def _finish(self) -> None:
        self._cancel_timer()
        if self.status == "aborted":
            for sub in list(self._subscribers.values()):
                self._deliver(sub, {"seq": None, "type": "match_aborted"})
        try:
            await self._set_status(self.status)
        except Exception:
            # The match is over either way. The status is kept in memory and logged for recovery.
            log.exception(
                "could not save match status",
                extra={"match_id": self.match_id, "status": self.status},
            )
            alert("match_status_not_saved", match_id=self.match_id)
            raise

    # ----- one command -----------------------------------------------------

    def _handle(self, pending: _Pending) -> None:
        at = self.match.clock.now_ms()
        args = dict(pending.args)
        if pending.kind == "submit_answer" and "received_ms" not in args:
            args["received_ms"] = at  # set on receipt by the gateway when it is sent
        cmd = Command(at_ms=at, kind=pending.kind, user_id=pending.user_id, args=args)

        if not self._writer.submit(EventRecord(self.match_id, self._next_seq, cmd)):
            self._reject(cmd, "server_busy")
            return
        self._next_seq += 1

        self._clock.pin(at)  # the rules see the stored time, as a replay will
        try:
            apply(self.match, cmd)
        except RuleViolation as exc:
            self._reject(cmd, exc.code)
        except Exception:
            # One bad command must not stop the match. Replay skips it the same way.
            log.exception("command failed; rejected", extra={"match_id": self.match_id})
            self._internal_errors += 1
            if self._internal_errors == MATCH_ERROR_ALERT_AT:
                alert("repeated_match_errors", match_id=self.match_id)
            self._reject(cmd, "internal_error")
        finally:
            self._clock.unpin()
        self._route_pending()

    def _route_pending(self) -> None:
        """Send every engine event that has not been sent yet.

        A refused command can still end the match: the engine checks the clock first. Those
        events come back with the refusal, so they are read from the engine's own log rather
        than from the return value of `apply`.
        """
        self._sync_status()
        events = self.match.events
        while self._routed < len(events):
            event = events[self._routed]
            self._routed += 1
            self._route(event)

    def _sync_status(self) -> None:
        if self.status == "running" and self.match.status != "running":
            self.status = self.match.status

    # ----- routing ---------------------------------------------------------

    def _route(self, event: Event) -> None:
        msg: dict[str, Any] = {"seq": event.seq, "type": event.type, **event.payload}
        if event.to is None:
            targets = list(self._subscribers.values())
        else:
            target = self._subscribers.get(event.to)
            targets = [] if target is None else [target]
        for sub in targets:
            self._deliver(sub, msg)

    def _reject(self, cmd: Command, code: str) -> None:
        self._metrics.mark("rejected_commands")
        sub = self._subscribers.get(cmd.user_id)
        if sub is not None:
            self._deliver(sub, {"seq": None, "type": "rejected", "command": cmd.kind, "code": code})

    def _deliver(self, sub: Subscriber, msg: dict[str, Any]) -> None:
        if sub.closed:
            return
        try:
            sub.queue.put_nowait(msg)
        except asyncio.QueueFull:
            sub.closed = True
            self._metrics.inc("slow_players_disconnected_total")
            if self._subscribers.get(sub.user_id) is sub:
                del self._subscribers[sub.user_id]
            log.warning(
                "player outbound queue full; closing connection",
                extra={"match_id": self.match_id, "user_id": sub.user_id},
            )
