"""Stage 2.4: a recorded match replays into exactly the same state and events."""

import contextlib
import random

import pytest

from app.engine.match import Match, RuleViolation
from app.engine.replay import Command, apply, replay
from app.engine.rules import DIFFICULTIES, RulesConfig
from tests.helpers import PLAYERS, FakeClock

START_MS = 1_000_000
CONFIG = RulesConfig(grid_radius=5, match_duration_ms=60_000)
CELLS = [(q, r) for q in range(-5, 6) for r in range(-5, 6) if max(abs(q), abs(r), abs(q + r)) <= 5]


def _legal_cells(live: Match, uid: str) -> list[tuple[int, int]]:
    """Cells a client would offer: its home tile if it has no cells, else free neighbours."""
    if live.owned_count(uid) == 0:
        return [live.players[uid].home]
    offered: set[tuple[int, int]] = set()
    for owned in live.owned_cells():
        if live.owner_of(owned) == uid:
            for dq, dr in [(1, 0), (1, -1), (0, -1), (-1, 0), (-1, 1), (0, 1)]:
                n = (owned[0] + dq, owned[1] + dr)
                if n in live.revealed and live.owner_of(n) is None:
                    offered.add(n)
    return sorted(offered)


def _session(seed: int, steps: int = 150) -> tuple[Match, list[Command]]:
    """Drive a live match the way clients would, and record every command that was sent.

    Clients act on what they can see, so submits and cancels use attempts the live match
    has actually started. Rejected commands are recorded too, as the runtime does.
    """
    rng = random.Random(seed)
    clock = FakeClock(START_MS)
    live = Match("seed-1", CONFIG, clock, PLAYERS)
    cmds: list[Command] = []
    for _ in range(steps):
        clock.advance(rng.randint(0, 2_000))
        uid = rng.choice(PLAYERS)
        active = [a for a in live.attempts.values() if a.status == "active"]
        roll = rng.random()
        if roll < 0.45:
            # Mostly pick a cell the rules allow, as a real client would; sometimes any cell.
            legal = _legal_cells(live, uid)
            cell = rng.choice(legal) if legal and rng.random() < 0.8 else rng.choice(CELLS)
            cmd = Command(
                clock.now_ms(),
                "select_cell",
                uid,
                {"cell": list(cell), "difficulty": rng.choice(DIFFICULTIES)},
            )
        elif roll < 0.75 and active:
            att = rng.choice(active)
            answer = str(att.question.answer if rng.random() < 0.8 else att.question.answer + 1)
            cmd = Command(
                clock.now_ms(),
                "submit_answer",
                att.user_id,
                {"attempt_id": att.attempt_id, "answer": answer, "received_ms": clock.now_ms()},
            )
        elif roll < 0.80 and active:
            att = rng.choice(active)
            cmd = Command(
                clock.now_ms(), "cancel_attempt", att.user_id, {"attempt_id": att.attempt_id}
            )
        elif roll < 0.85:
            cmd = Command(clock.now_ms(), "disconnect", uid)
        elif roll < 0.95:
            cmd = Command(clock.now_ms(), "record_rtt", uid, {"rtt_ms": rng.randint(0, 500)})
        else:
            cmd = Command(clock.now_ms(), "tick", uid)
        cmds.append(cmd)
        with contextlib.suppress(RuleViolation):
            apply(live, cmd)
    return live, cmds


def _state(m: Match) -> tuple[object, ...]:
    owners = {c: s.owner for c, s in m.cells.items()}
    records = {c: (s.difficulty, s.record_ms, s.reinforced) for c, s in m.cells.items()}
    return (owners, records, m.status, tuple(m.events))


@pytest.mark.parametrize("seed", range(40))
def test_replay_reproduces_live_state_and_events(seed: int) -> None:
    live, cmds = _session(seed)
    replayed = replay("seed-1", CONFIG, list(PLAYERS), START_MS, cmds)
    assert _state(replayed) == _state(live)


def test_sessions_cover_captures_and_rejections() -> None:
    """The comparison above must exercise real captures, not only rejected commands."""
    live, _ = _session(7, steps=400)
    assert any(s.owner is not None for s in live.cells.values())
    assert any(e.type == "attempt_result" and e.payload["outcome"] == "won" for e in live.events)


def test_replay_is_deterministic_for_the_same_log() -> None:
    _, cmds = _session(3)
    a = replay("seed-1", CONFIG, list(PLAYERS), START_MS, cmds)
    b = replay("seed-1", CONFIG, list(PLAYERS), START_MS, cmds)
    assert _state(a) == _state(b)