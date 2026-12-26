"""Batching, retry, queue cap, and flush on shutdown."""

import asyncio

import pytest

from app.persistence.event_writer import EventWriter

pytestmark = pytest.mark.asyncio


class _Sink:
    """Records each batch it receives. `fail_times` makes the first N calls raise."""

    def __init__(self, fail_times: int = 0) -> None:
        self.batches: list[list[int]] = []
        self.calls = 0
        self._fail_times = fail_times

    async def __call__(self, batch: list[int]) -> None:
        self.calls += 1
        if self.calls <= self._fail_times:
            raise OSError("database unavailable")
        self.batches.append(list(batch))


async def _no_sleep(_: float) -> None:
    return None


def _writer(sink: _Sink, **overrides: int) -> EventWriter[int]:
    options: dict[str, int] = {
        "max_queue": 1_000,
        "batch_size": 200,
        "max_retries": 3,
        **overrides,
    }
    return EventWriter(
        sink,
        flush_interval_s=0.01,
        retry_backoff_s=0.0,
        sleep=_no_sleep,
        **options,
    )


async def test_flush_writes_in_batches_of_the_configured_size() -> None:
    sink = _Sink()
    writer = _writer(sink, batch_size=3)
    for i in range(7):
        assert writer.submit(i)
    await writer.flush()
    assert sink.batches == [[0, 1, 2], [3, 4, 5], [6]]
    assert writer.pending() == 0


async def test_records_keep_their_order() -> None:
    sink = _Sink()
    writer = _writer(sink, batch_size=4)
    for i in range(10):
        writer.submit(i)
    await writer.flush()
    assert [x for batch in sink.batches for x in batch] == list(range(10))


async def test_queue_refuses_records_when_full() -> None:
    writer = _writer(_Sink(), max_queue=2)
    assert writer.submit(1)
    assert writer.submit(2)
    assert not writer.submit(3)
    assert writer.refused == 1
    assert writer.pending() == 2


async def test_failed_batch_is_retried_until_it_succeeds() -> None:
    sink = _Sink(fail_times=2)
    writer = _writer(sink, max_retries=3)
    writer.submit(1)
    await writer.flush()
    assert sink.calls == 3
    assert sink.batches == [[1]]
    assert writer.failed_batches == 0


async def test_batch_that_keeps_failing_is_counted_and_dropped() -> None:
    sink = _Sink(fail_times=100)
    writer = _writer(sink, max_retries=2)
    writer.submit(1)
    writer.submit(2)
    await writer.flush()
    assert sink.calls == 3  # first try plus two retries
    assert writer.failed_batches == 1
    assert writer.failed_records == 2
    assert writer.pending() == 0


async def test_writer_recovers_after_an_outage() -> None:
    sink = _Sink(fail_times=100)
    writer = _writer(sink, max_retries=0)
    writer.submit(1)
    await writer.flush()
    sink.calls = 0
    sink._fail_times = 0
    writer.submit(2)
    await writer.flush()
    assert sink.batches == [[2]]


async def test_background_task_writes_and_stop_flushes_the_rest() -> None:
    sink = _Sink()
    writer = _writer(sink)
    writer.start()
    writer.submit(1)
    await asyncio.sleep(0.05)
    writer.submit(2)  # queued just before shutdown
    await writer.stop()
    assert [x for batch in sink.batches for x in batch] == [1, 2]
    assert writer.pending() == 0


async def test_flush_waits_for_a_batch_another_flush_is_writing() -> None:
    written: list[object] = []
    gate = asyncio.Event()

    async def slow_sink(batch: list[object]) -> None:
        await gate.wait()
        written.extend(batch)

    writer: EventWriter[object] = EventWriter(
        slow_sink, max_queue=10, batch_size=5, flush_interval_s=60, max_retries=0
    )
    writer.submit("record")
    first = asyncio.create_task(writer.flush())  # takes the record out of the queue
    await asyncio.sleep(0)
    second = asyncio.create_task(writer.flush())  # the queue is empty now
    await asyncio.sleep(0.01)
    assert not second.done(), "flush returned while a batch was still being written"

    gate.set()
    await asyncio.wait_for(second, timeout=2)
    await first
    assert written == ["record"]
