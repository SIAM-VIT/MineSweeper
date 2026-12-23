"""Match state and the rules that change it.

A match always has exactly six players. Each one starts on a fixed tile, placed on a hexagon
around the origin. Nobody joins later and nobody gets a random start.

Each public command returns the events it produced. Every event is also appended to
`Match.events`, so the runtime can read the log even when a command raises RuleViolation.
An event with `to` set is private to one player. An event with `to=None` goes to everyone.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any, Literal

from .clock import Clock
from .hexgrid import Cell, board_cells, distance, neighbors, ring_corners, within
from .questions import Question, check_answer, make_question
from .rules import DIFFICULTIES, RulesConfig, beats, effective_ms, rtt_median

Kind = Literal["claim", "home"]
ORIGIN: Cell = (0, 0)
PLAYERS_PER_MATCH = 6


class RuleViolation(Exception):
    """A command was refused. `code` is stable and safe to send to clients."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Event:
    seq: int
    type: str
    payload: dict[str, Any]
    to: str | None = None


@dataclass
class CellState:
    owner: str | None = None
    difficulty: str | None = None
    record_ms: int | None = None
    reinforced: bool = False


@dataclass
class PlayerState:
    user_id: str
    home: Cell
    cooldown_until: int = 0
    active_attempt: str | None = None
    rtt_samples: list[int] = field(default_factory=list)
    last_hard_capture: Cell | None = None
    eliminated: bool = False


@dataclass
class Attempt:
    attempt_id: str
    user_id: str
    cell: Cell
    difficulty: str
    kind: Kind
    solve_count: int
    question: Question
    first_sent_ms: int
    status: str = "active"


def _jcell(cell: Cell) -> list[int]:
    return [cell[0], cell[1]]


class Match:
    def __init__(
        self, seed: str, config: RulesConfig, clock: Clock, player_ids: Iterable[str]
    ) -> None:
        ids = list(player_ids)
        if len(ids) != PLAYERS_PER_MATCH:
            raise ValueError(f"a match needs exactly {PLAYERS_PER_MATCH} players")
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate player ids")
        homes = ring_corners(config.start_distance)
        self.seed = seed
        self.config = config
        self.clock = clock
        self.board: frozenset[Cell] = frozenset(board_cells(config.grid_radius))
        if any(h not in self.board for h in homes):
            raise ValueError("grid_radius is too small for the starting ring")
        self.cells: dict[Cell, CellState] = {c: CellState() for c in sorted(self.board)}
        # Players take the starting tiles in the order they are given.
        self.players: dict[str, PlayerState] = {
            uid: PlayerState(uid, home=home) for uid, home in zip(ids, homes, strict=True)
        }
        self.attempts: dict[str, Attempt] = {}
        self.events: list[Event] = []
        self.status = "running"
        self.end_at_ms = clock.now_ms() + config.match_duration_ms
        self._revealed: set[Cell] = set()
        self._first_sent: dict[tuple[str, Cell, str, int], int] = {}
        self._solve_counts: dict[tuple[str, Cell, str], int] = {}
        self._seq = 0
        self._attempt_n = 0
        self._sync_reveal([])

    # ----- read-only views -------------------------------------------------

    @property
    def revealed(self) -> frozenset[Cell]:
        return frozenset(self._revealed)

    def owner_of(self, cell: Cell) -> str | None:
        return self.cells[cell].owner

    def owned_cells(self) -> list[Cell]:
        return [c for c, state in self.cells.items() if state.owner is not None]

    def owned_count(self, user_id: str) -> int:
        return sum(1 for state in self.cells.values() if state.owner == user_id)

    # ----- commands --------------------------------------------------------

    def tick(self) -> list[Event]:
        out: list[Event] = []
        self._expire(out)
        return out

    def select_cell(self, user_id: str, cell: Cell, difficulty: str) -> list[Event]:
        out: list[Event] = []
        self._expire(out)
        player = self._active_player(user_id)
        if difficulty not in DIFFICULTIES:
            raise RuleViolation("bad_difficulty")
        if cell not in self.board:
            raise RuleViolation("off_board")
        self._check_cooldown(player)
        if player.active_attempt is not None:
            raise RuleViolation("attempt_in_progress")
        if cell not in self._revealed:
            raise RuleViolation("not_visible")
        state = self.cells[cell]
        if state.reinforced:
            raise RuleViolation("reinforced")

        kind: Kind
        if self.owned_count(user_id) == 0:
            # Without cells, a player can only try their own starting tile.
            if cell != player.home:
                raise RuleViolation("not_home_tile")
            if state.owner is not None:
                raise RuleViolation("home_taken")
            kind = "home"
        else:
            if state.owner == user_id:
                raise RuleViolation("own_cell")
            if not self._adjacent_to_owner(cell, user_id):
                raise RuleViolation("not_adjacent")
            kind = "claim"

        solve_count = self._solve_counts.get((user_id, cell, difficulty), 0)
        first_sent = self._first_sent.setdefault(
            (user_id, cell, difficulty, solve_count), self.clock.now_ms()
        )
        self._attempt_n += 1
        attempt = Attempt(
            attempt_id=f"att-{self._attempt_n}",
            user_id=user_id,
            cell=cell,
            difficulty=difficulty,
            kind=kind,
            solve_count=solve_count,
            question=make_question(self.seed, user_id, cell, difficulty, solve_count),
            first_sent_ms=first_sent,
        )
        self.attempts[attempt.attempt_id] = attempt
        player.active_attempt = attempt.attempt_id
        self._emit(
            out,
            "attempt_started",
            to=user_id,
            attempt_id=attempt.attempt_id,
            cell=_jcell(cell),
            difficulty=difficulty,
            kind=kind,
            prompt=attempt.question.prompt,
            first_sent_ms=first_sent,
        )
        return out

    def submit_answer(
        self, user_id: str, attempt_id: str, answer: str, received_ms: int
    ) -> list[Event]:
        out: list[Event] = []
        self._expire(out)
        attempt = self.attempts.get(attempt_id)
        if attempt is None or attempt.user_id != user_id or attempt.status != "active":
            return out  # duplicate, stale or foreign submissions are ignored
        player = self.players[user_id]

        if not check_answer(attempt.question, answer):
            self._finish_attempt(attempt, "wrong", out)
            player.cooldown_until = received_ms + self.config.cooldown_ms
            self._emit(out, "cooldown", to=user_id, until_ms=player.cooldown_until)
            return out

        # A correct answer always moves the player to a new question next time.
        key = (user_id, attempt.cell, attempt.difficulty)
        self._solve_counts[key] = self._solve_counts.get(key, 0) + 1

        if not self._still_valid(attempt):
            self._finish_attempt(attempt, "void", out)
            return out

        eff = effective_ms(received_ms - attempt.first_sent_ms, self._rtt(user_id), self.config)
        state = self.cells[attempt.cell]
        if state.owner is None:
            won = True
        else:
            assert state.difficulty is not None and state.record_ms is not None
            won = beats(attempt.difficulty, eff, state.difficulty, state.record_ms, self.config)

        if won:
            self._capture(attempt, eff, out)
        self._finish_attempt(attempt, "won" if won else "lost", out, effective_ms=eff)
        self._sync_reveal(out)
        return out

    def cancel_attempt(self, user_id: str, attempt_id: str) -> list[Event]:
        out: list[Event] = []
        self._expire(out)
        attempt = self.attempts.get(attempt_id)
        if attempt is None or attempt.user_id != user_id or attempt.status != "active":
            return out
        self._finish_attempt(attempt, "cancelled", out)  # no cooldown, timer kept
        return out

    def disconnect(self, user_id: str) -> list[Event]:
        out: list[Event] = []
        self._expire(out)
        player = self._player(user_id)
        if player.active_attempt is not None:
            attempt = self.attempts[player.active_attempt]
            self._finish_attempt(attempt, "cancelled", out, reason="disconnected")
        return out

    def record_rtt(self, user_id: str, rtt_ms: int) -> None:
        if rtt_ms < 0:
            raise ValueError("rtt_ms must not be negative")
        samples = self._player(user_id).rtt_samples
        samples.append(rtt_ms)
        del samples[: -self.config.rtt_window]

    # ----- timing ----------------------------------------------------------

    def _expire(self, out: list[Event]) -> None:
        if self.status == "running" and self.clock.now_ms() >= self.end_at_ms:
            self._end(out)

    def _end(self, out: list[Event]) -> None:
        self.status = "ended"
        for attempt in list(self.attempts.values()):
            if attempt.status == "active":
                self._finish_attempt(attempt, "abandoned", out)
        counts = {uid: self.owned_count(uid) for uid in self.players}
        standings = [
            {"user_id": uid, "cells": n}
            for uid, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
        ]
        top = max(counts.values(), default=0)
        if top == 0:
            self._emit(out, "match_end", result="draw", standings=standings)
            return
        leaders = sorted(uid for uid, n in counts.items() if n == top)
        if len(leaders) == 1:
            self._emit(out, "match_end", result="winner", winner=leaders[0], standings=standings)
        else:
            self._emit(out, "match_end", result="tie", tied=leaders, cells=top, standings=standings)

    # ----- capture and reinforcement --------------------------------------

    def _still_valid(self, attempt: Attempt) -> bool:
        state = self.cells[attempt.cell]
        if state.reinforced:
            return False
        if attempt.kind == "claim":
            return state.owner != attempt.user_id and self._adjacent_to_owner(
                attempt.cell, attempt.user_id
            )
        return (
            self.owned_count(attempt.user_id) == 0
            and state.owner is None
            and self.players[attempt.user_id].home == attempt.cell
        )

    def _capture(self, attempt: Attempt, eff: int, out: list[Event]) -> None:
        uid = attempt.user_id
        state = self.cells[attempt.cell]
        previous_owner = state.owner
        state.owner = uid
        state.difficulty = attempt.difficulty
        state.record_ms = eff
        state.reinforced = False
        player = self.players[uid]
        player.eliminated = False
        self._emit(
            out,
            "cell_update",
            cell=_jcell(attempt.cell),
            owner=uid,
            difficulty=attempt.difficulty,
            record_ms=eff,
            reinforced=False,
        )
        for reinforced in self._advance_sequence(player, attempt.cell, attempt.difficulty):
            rec = self.cells[reinforced]
            self._emit(
                out,
                "cell_update",
                cell=_jcell(reinforced),
                owner=uid,
                difficulty=rec.difficulty,
                record_ms=rec.record_ms,
                reinforced=True,
            )
        if previous_owner is not None and previous_owner != uid:
            loser = self.players[previous_owner]
            if self.owned_count(previous_owner) == 0 and not loser.eliminated:
                loser.eliminated = True
                self._emit(out, "player_eliminated", user_id=previous_owner)

    def _advance_sequence(self, player: PlayerState, cell: Cell, difficulty: str) -> list[Cell]:
        """Track consecutive hard captures. Returns cells that become reinforced."""
        if difficulty != "hard":
            player.last_hard_capture = None  # a successful non-hard capture breaks the sequence
            return []
        previous = player.last_hard_capture
        player.last_hard_capture = cell
        if previous is None:
            return []
        if self.config.require_adjacent_hard_sequence and distance(previous, cell) != 1:
            return []
        prev_state = self.cells[previous]
        if prev_state.owner != player.user_id or prev_state.reinforced:
            return []
        prev_state.reinforced = True
        return [previous]

    # ----- reveal ----------------------------------------------------------

    def _sync_reveal(self, out: list[Event]) -> None:
        """Reveal grows and never shrinks: the start disc, plus one ring around every owned cell."""
        anchors = self.owned_cells() or [ORIGIN]
        current = set(within(ORIGIN, self.config.start_distance + 1))
        for anchor in anchors:
            current.update(within(anchor, 1))
        current &= self.board
        new = current - self._revealed
        if new:
            self._revealed |= new
            self._emit(out, "cells_revealed", cells=[_jcell(c) for c in sorted(new)])

    # ----- helpers ---------------------------------------------------------

    def _rtt(self, user_id: str) -> int:
        return rtt_median(self.players[user_id].rtt_samples[-self.config.rtt_window :])

    def _adjacent_to_owner(self, cell: Cell, user_id: str) -> bool:
        return any(n in self.cells and self.cells[n].owner == user_id for n in neighbors(cell))

    def _finish_attempt(
        self, attempt: Attempt, status: str, out: list[Event], **extra: Any
    ) -> None:
        attempt.status = status
        self.players[attempt.user_id].active_attempt = None
        payload: dict[str, Any] = {
            "attempt_id": attempt.attempt_id,
            "outcome": status,
            **extra,
        }
        self._emit(out, "attempt_result", to=attempt.user_id, **payload)

    def _active_player(self, user_id: str) -> PlayerState:
        if self.status != "running":
            raise RuleViolation("match_ended")
        return self._player(user_id)

    def _player(self, user_id: str) -> PlayerState:
        try:
            return self.players[user_id]
        except KeyError:
            raise RuleViolation("unknown_player") from None

    def _check_cooldown(self, player: PlayerState) -> None:
        if player.cooldown_until > self.clock.now_ms():
            raise RuleViolation("cooldown")

    def _emit(self, out: list[Event], type_: str, to: str | None = None, **payload: Any) -> None:
        self._seq += 1
        event = Event(self._seq, type_, payload, to)
        self.events.append(event)
        out.append(event)
