"""Races: many simultaneous requests still give exactly one outcome.

Each match applies commands one at a time, and the lobby serialises joins. These tests repeat
the races many times, so a flaky ordering would show up.
"""

import asyncio
from typing import Any

import pytest

from app.engine.questions import PLACEHOLDER_ANSWER
from app.runtime.lobby import SEATS, Lobby
from app.runtime.match_runtime import Subscriber
from tests.gateway_helpers import FakeRegistry
from tests.helpers import FakeClock
from tests.test_match_runtime import HOME_A, Harness

pytestmark = pytest.mark.asyncio
RUNS = 100


async def test_duplicate_answers_capture_a_cell_exactly_once() -> None:
    for _ in range(RUNS):
        harness = Harness(FakeClock(0))
        harness.runtime.start()
        try:
            sub = harness.runtime.subscribe("a")
            harness.runtime.submit("select_cell", "a", {"cell": list(HOME_A), "difficulty": "easy"})
            await harness.runtime.settled()
            started = [m for m in _drain(sub) if m["type"] == "attempt_started"]
            attempt_id = started[0]["attempt_id"]

            for _ in range(50):
                harness.runtime.submit(
                    "submit_answer",
                    "a",
                    {"attempt_id": attempt_id, "answer": str(PLACEHOLDER_ANSWER)},
                )
            await harness.runtime.settled()

            captures = [
                m
                for m in _drain(sub)
                if m["type"] == "cell_update" and list(m["cell"]) == list(HOME_A)
            ]
            assert len(captures) == 1
            assert harness.runtime.match.cells[HOME_A].owner == "a"
        finally:
            await harness.runtime.stop()


async def test_concurrent_joins_never_overfill_across_repeated_runs() -> None:
    for _ in range(RUNS):
        fake = FakeRegistry()
        lobby = Lobby(fake.create, fake.match_for_user)
        results = await asyncio.gather(*(lobby.join(f"user-{i}") for i in range(3 * SEATS + 2)))
        started = {r.match_id for r in results if r.started}
        try:
            assert len(started) == 3
            for match_id in started:
                runtime = fake.get(match_id)
                assert runtime is not None
                assert len(runtime.match.players) == SEATS
            assert len(lobby.listing()) == 1
            assert len(lobby.listing()[0].players) == 2
        finally:
            for match_id in started:
                runtime = fake.get(match_id)
                if runtime is not None:
                    await runtime.stop()


def _drain(sub: Subscriber) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    while not sub.queue.empty():
        out.append(sub.queue.get_nowait())
    return out
