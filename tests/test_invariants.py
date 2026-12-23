"""Random command sequences must never break the rules."""

import random

from app.engine.match import Match, RuleViolation
from app.engine.rules import DIFFICULTIES
from tests.helpers import PLAYERS, make_match


def _check(m: Match, previously_reinforced: dict[tuple[int, int], str]) -> None:
    # Every cell on the board, and only those.
    assert set(m.cells) == set(m.board)
    # Owners are real players, and owned cells never exceed the board.
    owners = [s.owner for s in m.cells.values() if s.owner is not None]
    assert all(o in m.players for o in owners)
    assert len(owners) <= len(m.board)
    # Reinforced cells have an owner.
    assert all(s.owner is not None for s in m.cells.values() if s.reinforced)
    # Reinforced cells never change owner.
    for cell, owner in previously_reinforced.items():
        assert m.cells[cell].reinforced
        assert m.cells[cell].owner == owner
    # Active attempts and player records agree.
    for att in m.attempts.values():
        if att.status == "active":
            assert m.players[att.user_id].active_attempt == att.attempt_id
    for player in m.players.values():
        if player.active_attempt is not None:
            att = m.attempts[player.active_attempt]
            assert att.status == "active" and att.user_id == player.user_id
    # Reveal stays on the board.
    assert m.revealed <= m.board
    # Event log is gapless.
    assert [e.seq for e in m.events] == list(range(1, len(m.events) + 1))


def _run(seed: int, steps: int = 120) -> None:
    rng = random.Random(seed)
    m, clock = make_match(players=PLAYERS, radius=5, match_duration_ms=60_000)
    reinforced: dict[tuple[int, int], str] = {}
    for _ in range(steps):
        clock.advance(rng.randint(0, 2_000))
        uid = rng.choice(PLAYERS)
        roll = rng.random()
        try:
            if roll < 0.45:
                m.select_cell(uid, rng.choice(sorted(m.board)), rng.choice(DIFFICULTIES))
            elif roll < 0.75:
                active = [a for a in m.attempts.values() if a.status == "active"]
                if active:
                    att = rng.choice(active)
                    q = att.question
                    text = str(q.answer if rng.random() < 0.8 else q.answer + 1)
                    m.submit_answer(att.user_id, att.attempt_id, text, clock.now_ms())
            elif roll < 0.80:
                active = [a for a in m.attempts.values() if a.status == "active"]
                if active:
                    att = rng.choice(active)
                    m.cancel_attempt(att.user_id, att.attempt_id)
            elif roll < 0.85:
                m.disconnect(uid)
            elif roll < 0.95:
                m.record_rtt(uid, rng.randint(0, 500))
            else:
                m.tick()
        except RuleViolation:
            pass
        _check(m, reinforced)
        reinforced = {
            c: s.owner for c, s in m.cells.items() if s.reinforced and s.owner is not None
        }


def test_fixed_seed_runs_keep_invariants() -> None:
    for seed in range(200):
        _run(seed)
