"""Test helpers. The fake clock lives here so the engine stays free of test code."""

from __future__ import annotations

from typing import Any

from app.engine.hexgrid import Cell
from app.engine.match import Event, Match
from app.engine.rules import RulesConfig


class FakeClock:
    def __init__(self, start_ms: int = 0) -> None:
        self.t = start_ms

    def now_ms(self) -> int:
        return self.t

    def advance(self, ms: int) -> None:
        self.t += ms


PLAYERS = ("a", "b", "c", "d", "e", "f")


def make_match(
    players: tuple[str, ...] = PLAYERS,
    radius: int = 5,
    clock: FakeClock | None = None,
    **config: Any,
) -> tuple[Match, FakeClock]:
    clock = clock or FakeClock(0)
    cfg = RulesConfig(grid_radius=radius, **config)
    return Match("seed-1", cfg, clock, players), clock


def reveal_all(match: Match) -> None:
    match._revealed.update(match.board)


def grant(
    match: Match, user_id: str, cell: Cell, difficulty: str = "easy", record_ms: int = 1000
) -> None:
    """Test setup: give a player a cell directly, bypassing the rules under test."""
    state = match.cells[cell]
    state.owner = user_id
    state.difficulty = difficulty
    state.record_ms = record_ms


def start_attempt(
    match: Match, clock: FakeClock, user_id: str, cell: Cell, difficulty: str, at: int
) -> str:
    clock.t = at
    events = match.select_cell(user_id, cell, difficulty)
    started = next(e for e in events if e.type == "attempt_started")
    attempt_id: str = started.payload["attempt_id"]
    return attempt_id


def answer(
    match: Match, user_id: str, attempt_id: str, at: int, correct: bool = True
) -> list[Event]:
    question = match.attempts[attempt_id].question
    text = str(question.answer if correct else question.answer + 1)
    return match.submit_answer(user_id, attempt_id, text, received_ms=at)


def types(events: list[Event]) -> list[str]:
    return [e.type for e in events]
