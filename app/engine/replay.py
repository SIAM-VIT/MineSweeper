"""Replay a recorded match. Every command is applied at its recorded time.

The runtime records each command it receives, with the clock time it was applied at. Replaying
the same commands on a match built from the same seed, players, config and start time gives the
same state and the same events. Commands the engine rejected are replayed too, and rejected
again, so the replay ends in the same state.
"""

from __future__ import annotations

import contextlib
from dataclasses import dataclass, field
from typing import Any

from .match import Event, Match, RuleViolation
from .rules import RulesConfig

KINDS = ("select_cell", "submit_answer", "cancel_attempt", "disconnect", "record_rtt", "tick")


@dataclass(frozen=True)
class Command:
    at_ms: int
    kind: str
    user_id: str
    args: dict[str, Any] = field(default_factory=dict)


class ReplayClock:
    def __init__(self, start_ms: int) -> None:
        self.t = start_ms

    def now_ms(self) -> int:
        return self.t


def apply(match: Match, cmd: Command) -> list[Event]:
    """Run one command on the match. Raises RuleViolation if the rules refuse it."""
    a = cmd.args
    if cmd.kind == "select_cell":
        return match.select_cell(cmd.user_id, tuple(a["cell"]), a["difficulty"])
    if cmd.kind == "submit_answer":
        return match.submit_answer(cmd.user_id, a["attempt_id"], a["answer"], a["received_ms"])
    if cmd.kind == "cancel_attempt":
        return match.cancel_attempt(cmd.user_id, a["attempt_id"])
    if cmd.kind == "disconnect":
        return match.disconnect(cmd.user_id)
    if cmd.kind == "record_rtt":
        match.record_rtt(cmd.user_id, a["rtt_ms"])
        return []
    if cmd.kind == "tick":
        return match.tick()
    raise ValueError(f"unknown command kind: {cmd.kind!r}")


def replay(
    seed: str,
    config: RulesConfig,
    player_ids: list[str],
    started_at_ms: int,
    commands: list[Command],
) -> Match:
    clock = ReplayClock(started_at_ms)
    match = Match(seed, config, clock, player_ids)
    for cmd in commands:
        clock.t = cmd.at_ms
        with contextlib.suppress(RuleViolation):
            apply(match, cmd)
    return match