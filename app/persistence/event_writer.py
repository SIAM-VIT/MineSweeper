"""Batched writer for match records. Gameplay never waits for the database.

Records go into a bounded queue. A background task drains it in batches. When the queue is
full, `submit` refuses the record, and the runtime must then refuse the command. A batch that
still fails after all retries is logged and counted, and the gap in sequence numbers shows
the loss on replay.
"""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from collections.abc import Awaitable, Callable

from app.core.alerts import alert

log = logging.getLogger(__name__)


class EventWriter[T]:
    def __init__(
        self,
        sink: Callable[[list[T]], Awaitable[None]],
        *,
        max_queue: int,
        batch_size: int,
        flush_interval_s: float,
        max_retries: int,
        retry_backoff_s: float = 0.5,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._sink = sink
        self._queue: deque[T] = deque()
        self._max_queue = max_queue
        self._batch_size = batch_size
        self._flush_interval_s = flush_interval_s
        self._max_retries = max_retries
        self._retry_backoff_s = retry_backoff_s
        self._sleep = sleep
        self._stopping = False
        self._flush_lock = asyncio.Lock()
        self._task: asyncio.Task[None] | None = None
        self.refused = 0
        self.failed_batches = 0
        self.failed_records = 0

    def submit(self, record: T) -> bool:
        """Queue a record. Returns False when the queue is full; the caller must refuse."""
        if len(self._queue) >= self._max_queue:
            self.refused += 1
            return False
        self._queue.append(record)
        return True

    def pending(self) -> int:
        return len(self._queue)

    async def flush(self) -> None:
        """Write everything queued, in batches. Never raises: failures are logged and counted.

        Flushes are serialised. A caller that finds the queue empty still waits for a batch
        another flush is writing, so when this returns, every record submitted before the call
        has been written or counted as failed.
        """
        async with self._flush_lock:
            while self._queue:
                size = min(self._batch_size, len(self._queue))
                batch = [self._queue.popleft() for _ in range(size)]
                await self._write(batch)

    def start(self) -> None:
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        """Stop the background task, then flush whatever is still queued."""
        self._stopping = True
        if self._task is not None:
            await self._task
        await self.flush()

    async def _run(self) -> None:
        while not self._stopping:
            await asyncio.sleep(self._flush_interval_s)
            await self.flush()

    async def _write(self, batch: list[T]) -> None:
        delay = self._retry_backoff_s
        for attempt in range(self._max_retries + 1):
            try:
                await self._sink(batch)
                return
            except Exception:
                if attempt == self._max_retries:
                    break
                log.warning(
                    "event batch write failed; retrying",
                    extra={"attempt": attempt + 1, "records": len(batch)},
                )
                await self._sleep(delay)
                delay *= 2
        self.failed_batches += 1
        self.failed_records += len(batch)
        alert("event_batch_dropped", records=len(batch))
