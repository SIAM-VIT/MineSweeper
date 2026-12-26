"""One WebSocket connection: an outbound queue drained by its own sender task.

Sending never waits. A client that stops reading fills its queue, and only that connection is
closed. Other connections and the match keep running.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from typing import Any

from fastapi import WebSocket

from app.gateway.latency import LatencyTracker
from app.runtime.match_runtime import MatchRuntime, Subscriber

log = logging.getLogger(__name__)

OUTBOUND_QUEUE_MAX = 200
CLOSE_NORMAL = 1000
CLOSE_OVERLOADED = 1013  # try again later: the client could not keep up
CLOSE_TIMEOUT_SECONDS = 1.0


class Connection:
    def __init__(self, websocket: WebSocket, max_outbound: int = OUTBOUND_QUEUE_MAX) -> None:
        self._websocket = websocket
        self._queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=max_outbound)
        self._sender: asyncio.Task[None] | None = None
        self._close_task: asyncio.Task[None] | None = None
        self._stopped = False
        self.closed = asyncio.Event()
        self.latency = LatencyTracker()
        self.user_id: str | None = None
        self.runtime: MatchRuntime | None = None
        self.subscriber: Subscriber | None = None
        self.pump: asyncio.Task[None] | None = None

    def start(self) -> None:
        self._sender = asyncio.create_task(self._run())

    def send(self, message: dict[str, Any]) -> bool:
        """Queue a message without waiting. Returns False if the connection is closed."""
        if self.closed.is_set():
            return False
        try:
            self._queue.put_nowait(message)
        except asyncio.QueueFull:
            log.warning("outbound queue full; closing connection")
            self.stop(CLOSE_OVERLOADED, "too slow")
            return False
        return True

    def queued(self) -> int:
        return self._queue.qsize()

    def stop(self, code: int = CLOSE_NORMAL, reason: str = "") -> None:
        """Stop sending and start closing the socket. Returns at once; safe to call twice."""
        if self._stopped:
            return
        self._stopped = True
        self.closed.set()
        if self._sender is not None:
            self._sender.cancel()
        self._close_task = asyncio.create_task(self._close(code, reason))

    async def _close(self, code: int, reason: str) -> None:
        with contextlib.suppress(Exception):  # the client may already be gone
            async with asyncio.timeout(CLOSE_TIMEOUT_SECONDS):
                await self._websocket.close(code=code, reason=reason)

    async def _run(self) -> None:
        try:
            while True:
                await self._websocket.send_json(await self._queue.get())
        except Exception:
            # The send failed, so the client has gone. The receive loop ends on its own.
            self.closed.set()
