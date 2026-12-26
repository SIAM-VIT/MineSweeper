"""Per-connection sender: sends never wait, and a client that stops reading is closed alone."""

import asyncio
from typing import Any

import pytest

from app.gateway.connection import CLOSE_OVERLOADED, Connection

pytestmark = pytest.mark.asyncio


class FakeSocket:
    """Stands in for the WebSocket. With stalled=True, sending never completes."""

    def __init__(self, stalled: bool = False, fail: bool = False) -> None:
        self.sent: list[dict[str, Any]] = []
        self.stalled = stalled
        self.fail = fail
        self.closed_with: tuple[int, str] | None = None

    async def send_json(self, message: dict[str, Any]) -> None:
        if self.fail:
            raise RuntimeError("client gone")
        if self.stalled:
            await asyncio.Event().wait()  # never returns: the client is not reading
        self.sent.append(message)

    async def close(self, code: int = 1000, reason: str = "") -> None:
        self.closed_with = (code, reason)


async def _settle() -> None:
    for _ in range(5):
        await asyncio.sleep(0)


async def test_messages_arrive_in_order() -> None:
    socket = FakeSocket()
    conn = Connection(socket, max_outbound=50)  # type: ignore[arg-type]
    conn.start()
    for i in range(10):
        assert conn.send({"seq": i, "type": "cell_update"})
    await _settle()
    assert [m["seq"] for m in socket.sent] == list(range(10))
    conn.stop()
    await _settle()


async def test_a_stalled_client_is_closed_and_a_fast_client_is_unaffected() -> None:
    stalled_socket = FakeSocket(stalled=True)
    fast_socket = FakeSocket()
    stalled = Connection(stalled_socket, max_outbound=5)  # type: ignore[arg-type]
    fast = Connection(fast_socket, max_outbound=5)  # type: ignore[arg-type]
    stalled.start()
    fast.start()

    results = []
    for i in range(20):
        results.append(stalled.send({"seq": i}))  # sending never waits, even when stalled
        assert fast.send({"seq": i})
        await _settle()
    await _settle()

    assert results[-1] is False
    assert stalled.closed.is_set()
    assert stalled_socket.closed_with == (CLOSE_OVERLOADED, "too slow")
    assert not fast.closed.is_set()
    assert [m["seq"] for m in fast_socket.sent] == list(range(20))
    fast.stop()
    await _settle()


async def test_a_failed_send_marks_the_connection_closed() -> None:
    conn = Connection(FakeSocket(fail=True), max_outbound=5)  # type: ignore[arg-type]
    conn.start()
    conn.send({"seq": 1})
    await asyncio.wait_for(conn.closed.wait(), timeout=1)
    assert conn.send({"seq": 2}) is False
    conn.stop()
    await _settle()


async def test_stop_closes_once() -> None:
    socket = FakeSocket()
    conn = Connection(socket, max_outbound=5)  # type: ignore[arg-type]
    conn.start()
    conn.stop(1000, "bye")
    conn.stop(1011, "again")
    await _settle()
    assert socket.closed_with == (1000, "bye")
    assert conn.send({"seq": 1}) is False
