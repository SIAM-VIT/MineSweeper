"""Match rules: basics, claiming, timing, reinforcement, starting tiles, and match end."""

import pytest

from app.engine.match import Match, RuleViolation
from tests.helpers import (
    FakeClock,
    answer,
    grant,
    make_match,
    reveal_all,
    start_attempt,
    types,
)


def _code(exc: pytest.ExceptionInfo[RuleViolation]) -> str:
    return exc.value.code


# Basics


def test_new_match_is_empty_and_running() -> None:
    m, _ = make_match(radius=5)
    assert m.status == "running"
    assert len(m.cells) == 91
    assert m.owned_count("a") == 0
    assert all(state.owner is None for state in m.cells.values())


def test_duplicate_players_are_refused() -> None:
    with pytest.raises(ValueError):
        Match("s", make_match()[0].config, FakeClock(), ["a", "a", "c", "d", "e", "f"])


def test_start_zone_is_revealed_at_start() -> None:
    m, _ = make_match(radius=6)
    assert (0, 0) in m.revealed
    assert (5, 0) in m.revealed  # start_distance + 1
    assert (6, 0) not in m.revealed


# Claiming


def test_claim_needs_adjacency() -> None:
    m, clock = make_match()
    reveal_all(m)
    grant(m, "a", (0, 0))
    with pytest.raises(RuleViolation) as exc:
        m.select_cell("a", (3, 0), "easy")
    assert _code(exc) == "not_adjacent"


def test_neutral_claim_is_taken_by_first_correct_answer() -> None:
    m, clock = make_match()
    reveal_all(m)
    grant(m, "a", (0, 0))
    aid = start_attempt(m, clock, "a", (1, 0), "easy", at=0)
    events = answer(m, "a", aid, at=1_000)
    assert m.owner_of((1, 0)) == "a"
    assert "cell_update" in types(events)


def test_wrong_answer_ends_attempt_and_starts_cooldown() -> None:
    m, clock = make_match()
    reveal_all(m)
    grant(m, "a", (0, 0))
    aid = start_attempt(m, clock, "a", (1, 0), "easy", at=0)
    events = answer(m, "a", aid, at=1_000, correct=False)
    assert m.attempts[aid].status == "wrong"
    assert types(events) == ["attempt_result", "cooldown"]
    assert events[1].payload["until_ms"] == 6_000


def test_cooldown_blocks_then_releases_with_same_question() -> None:
    m, clock = make_match()
    reveal_all(m)
    grant(m, "a", (0, 0))
    first = start_attempt(m, clock, "a", (1, 0), "easy", at=0)
    prompt = m.attempts[first].question.prompt
    answer(m, "a", first, at=1_000, correct=False)
    with pytest.raises(RuleViolation) as exc:
        start_attempt(m, clock, "a", (1, 0), "easy", at=3_000)
    assert _code(exc) == "cooldown"
    second = start_attempt(m, clock, "a", (1, 0), "easy", at=6_000)
    assert m.attempts[second].question.prompt == prompt
    assert m.attempts[second].first_sent_ms == 0  # timer was never reset


def test_disconnect_does_not_pause_the_question_clock() -> None:
    m, clock = make_match()
    reveal_all(m)
    grant(m, "a", (0, 0))
    start_attempt(m, clock, "a", (1, 0), "easy", at=0)
    m.disconnect("a")
    aid = start_attempt(m, clock, "a", (1, 0), "easy", at=9_000)
    assert m.attempts[aid].first_sent_ms == 0


def test_cancel_does_not_reset_the_clock_or_cool_down() -> None:
    m, clock = make_match()
    reveal_all(m)
    grant(m, "a", (0, 0))
    first = start_attempt(m, clock, "a", (1, 0), "easy", at=0)
    m.cancel_attempt("a", first)
    assert m.attempts[first].status == "cancelled"
    second = start_attempt(m, clock, "a", (1, 0), "easy", at=4_000)  # no cooldown
    assert m.attempts[second].first_sent_ms == 0


def test_duplicate_submit_is_ignored() -> None:
    m, clock = make_match()
    reveal_all(m)
    grant(m, "a", (0, 0))
    aid = start_attempt(m, clock, "a", (1, 0), "easy", at=0)
    answer(m, "a", aid, at=1_000)
    again = answer(m, "a", aid, at=1_500)
    assert again == []
    assert m.owned_count("a") == 2


def test_one_active_attempt_per_player() -> None:
    m, clock = make_match()
    reveal_all(m)
    grant(m, "a", (0, 0))
    start_attempt(m, clock, "a", (1, 0), "easy", at=0)
    with pytest.raises(RuleViolation) as exc:
        start_attempt(m, clock, "a", (1, -1), "easy", at=0)
    assert _code(exc) == "attempt_in_progress"


def test_cannot_claim_own_cell() -> None:
    m, clock = make_match()
    reveal_all(m)
    grant(m, "a", (0, 0))
    grant(m, "a", (1, 0))
    with pytest.raises(RuleViolation) as exc:
        start_attempt(m, clock, "a", (1, 0), "easy", at=0)
    assert _code(exc) == "own_cell"


def test_correct_but_too_slow_increments_solve_count() -> None:
    m, clock = make_match()
    reveal_all(m)
    grant(m, "a", (0, 0))
    grant(m, "b", (1, 0), difficulty="medium", record_ms=1_000)
    aid = start_attempt(m, clock, "a", (1, 0), "medium", at=0)
    answer(m, "a", aid, at=5_000)
    assert m.attempts[aid].status == "lost"
    assert m.owner_of((1, 0)) == "b"
    retry = start_attempt(m, clock, "a", (1, 0), "medium", at=5_000)
    assert m.attempts[retry].solve_count == 1


# Stealing and timing


def test_worked_example_from_design() -> None:
    m, clock = make_match()
    reveal_all(m)
    grant(m, "a", (0, 0))
    grant(m, "b", (2, 0))
    a = start_attempt(m, clock, "a", (1, 0), "medium", at=0)
    b = start_attempt(m, clock, "b", (1, 0), "medium", at=5_000)
    answer(m, "a", a, at=8_000)  # A records 8 s
    assert m.owner_of((1, 0)) == "a"
    answer(m, "b", b, at=10_000)  # B's own solve is 5 s, which beats 8 s
    assert m.owner_of((1, 0)) == "b"
    assert m.cells[(1, 0)].record_ms == 5_000


def test_higher_difficulty_steals_regardless_of_time() -> None:
    m, clock = make_match()
    reveal_all(m)
    grant(m, "a", (0, 0))
    grant(m, "b", (1, 0), difficulty="easy", record_ms=1_000)
    aid = start_attempt(m, clock, "a", (1, 0), "hard", at=0)
    answer(m, "a", aid, at=20_000)
    assert m.owner_of((1, 0)) == "a"


def test_lower_difficulty_cannot_steal_even_if_faster() -> None:
    m, clock = make_match()
    reveal_all(m)
    grant(m, "a", (0, 0))
    grant(m, "b", (1, 0), difficulty="hard", record_ms=1_000)
    aid = start_attempt(m, clock, "a", (1, 0), "medium", at=0)
    answer(m, "a", aid, at=300)
    assert m.owner_of((1, 0)) == "b"


def test_latency_compensation_decides_the_steal() -> None:
    m, clock = make_match()
    reveal_all(m)
    grant(m, "a", (0, 0))
    grant(m, "b", (1, 0), difficulty="easy", record_ms=1_000)
    m.record_rtt("a", 150)
    aid = start_attempt(m, clock, "a", (1, 0), "easy", at=0)
    answer(m, "a", aid, at=900)  # 900 - 150 = 750, which beats 1000 - 150
    assert m.owner_of((1, 0)) == "a"


def test_adjacency_lost_during_solve_voids_attempt() -> None:
    m, clock = make_match()
    reveal_all(m)
    grant(m, "a", (0, 0))
    aid = start_attempt(m, clock, "a", (1, 0), "easy", at=0)
    m.cells[(0, 0)].owner = None  # the only supporting cell is lost
    answer(m, "a", aid, at=1_000)
    assert m.attempts[aid].status == "void"
    assert m.owner_of((1, 0)) is None


# Reinforcement


def _hard_chain_setup() -> tuple[Match, FakeClock]:
    m, clock = make_match(radius=4)
    reveal_all(m)
    grant(m, "a", (0, 0))
    return m, clock


def test_two_consecutive_hard_captures_reinforce_the_first() -> None:
    m, clock = _hard_chain_setup()
    answer(m, "a", start_attempt(m, clock, "a", (1, 0), "hard", at=0), at=1_000)
    answer(m, "a", start_attempt(m, clock, "a", (2, 0), "hard", at=2_000), at=3_000)
    assert m.cells[(1, 0)].reinforced
    assert not m.cells[(2, 0)].reinforced
    assert m.owned_count("a") == 3  # reinforcement adds no points


def test_a_non_hard_capture_breaks_the_sequence() -> None:
    m, clock = _hard_chain_setup()
    answer(m, "a", start_attempt(m, clock, "a", (1, 0), "hard", at=0), at=1_000)
    answer(m, "a", start_attempt(m, clock, "a", (1, -1), "easy", at=2_000), at=3_000)
    answer(m, "a", start_attempt(m, clock, "a", (2, 0), "hard", at=4_000), at=5_000)
    assert not m.cells[(1, 0)].reinforced


def test_non_adjacent_hard_capture_starts_a_new_sequence() -> None:
    m, clock = make_match(radius=4)
    reveal_all(m)
    grant(m, "a", (0, 0))
    grant(m, "a", (-1, 0))
    answer(m, "a", start_attempt(m, clock, "a", (1, 0), "hard", at=0), at=1_000)
    answer(m, "a", start_attempt(m, clock, "a", (-1, 1), "hard", at=2_000), at=3_000)
    assert not m.cells[(1, 0)].reinforced


def test_adjacency_rule_can_be_switched_off() -> None:
    m, clock = make_match(radius=4, require_adjacent_hard_sequence=False)
    reveal_all(m)
    grant(m, "a", (0, 0))
    grant(m, "a", (-1, 0))
    answer(m, "a", start_attempt(m, clock, "a", (1, 0), "hard", at=0), at=1_000)
    answer(m, "a", start_attempt(m, clock, "a", (-1, 1), "hard", at=2_000), at=3_000)
    assert m.cells[(1, 0)].reinforced


def test_wrong_answer_does_not_break_the_sequence() -> None:
    m, clock = _hard_chain_setup()
    answer(m, "a", start_attempt(m, clock, "a", (1, 0), "hard", at=0), at=1_000)
    wrong = start_attempt(m, clock, "a", (1, -1), "hard", at=2_000)
    answer(m, "a", wrong, at=3_000, correct=False)
    # Cooldown from the wrong answer received at 3 s runs until 8 s.
    answer(m, "a", start_attempt(m, clock, "a", (2, 0), "hard", at=8_000), at=9_000)
    assert m.cells[(1, 0)].reinforced


def test_reinforcement_is_permanent() -> None:
    m, clock = _hard_chain_setup()
    answer(m, "a", start_attempt(m, clock, "a", (1, 0), "hard", at=0), at=1_000)
    answer(m, "a", start_attempt(m, clock, "a", (2, 0), "hard", at=2_000), at=3_000)
    answer(m, "a", start_attempt(m, clock, "a", (1, -1), "easy", at=4_000), at=5_000)
    assert m.cells[(1, 0)].reinforced
    assert m.owner_of((1, 0)) == "a"


def test_reinforced_cell_rejects_attacks() -> None:
    m, clock = _hard_chain_setup()
    answer(m, "a", start_attempt(m, clock, "a", (1, 0), "hard", at=0), at=1_000)
    answer(m, "a", start_attempt(m, clock, "a", (2, 0), "hard", at=2_000), at=3_000)
    grant(m, "b", (2, -1))
    with pytest.raises(RuleViolation) as exc:
        m.select_cell("b", (1, 0), "hard")
    assert _code(exc) == "reinforced"


# Starting tiles and elimination


def test_players_claim_their_own_starting_tile_by_solving() -> None:
    m, clock = make_match()
    home = m.players["a"].home
    aid = start_attempt(m, clock, "a", home, "easy", at=0)
    assert m.attempts[aid].kind == "home"
    answer(m, "a", aid, at=1_000)
    assert m.owner_of(home) == "a"


def test_without_cells_only_the_own_starting_tile_can_be_tried() -> None:
    m, _ = make_match()
    with pytest.raises(RuleViolation) as exc:
        m.select_cell("a", m.players["b"].home, "easy")
    assert _code(exc) == "not_home_tile"


def test_home_taken_before_commit_voids_attempt() -> None:
    m, clock = make_match()
    home = m.players["a"].home
    aid = start_attempt(m, clock, "a", home, "easy", at=0)
    grant(m, "b", home)
    answer(m, "a", aid, at=1_000)
    assert m.attempts[aid].status == "void"


def test_eliminated_player_can_retry_home_if_still_neutral() -> None:
    m, clock = make_match()
    reveal_all(m)
    grant(m, "a", (1, 0))  # a's only cell, which is not their home
    grant(m, "b", (2, 0))
    aid = start_attempt(m, clock, "b", (1, 0), "hard", at=0)
    events = answer(m, "b", aid, at=1_000)
    assert "player_eliminated" in types(events)
    home = m.players["a"].home
    retry = start_attempt(m, clock, "a", home, "easy", at=2_000)
    answer(m, "a", retry, at=3_000)
    assert m.owner_of(home) == "a"


def test_eliminated_player_is_out_when_their_home_is_taken() -> None:
    m, clock = make_match()
    reveal_all(m)
    grant(m, "a", (1, 0))
    grant(m, "b", (2, 0))
    aid = start_attempt(m, clock, "b", (1, 0), "hard", at=0)
    answer(m, "b", aid, at=1_000)
    home = m.players["a"].home
    grant(m, "c", home)
    with pytest.raises(RuleViolation) as exc:
        m.select_cell("a", home, "easy")
    assert _code(exc) == "home_taken"


# Timer and end of match


def test_match_ends_exactly_at_end_time() -> None:
    m, clock = make_match(clock=FakeClock(5_000), match_duration_ms=10_000)
    assert m.end_at_ms == 15_000
    clock.t = 14_999
    assert m.tick() == []
    assert m.status == "running"
    clock.t = 15_000
    events = m.tick()
    assert m.status == "ended"
    assert "match_end" in types(events)


def test_commands_after_end_are_refused() -> None:
    m, clock = make_match(match_duration_ms=10_000)
    clock.t = 10_000
    m.tick()
    with pytest.raises(RuleViolation) as exc:
        m.select_cell("a", (0, 0), "easy")
    assert _code(exc) == "match_ended"


def test_in_flight_attempts_are_abandoned_at_end() -> None:
    m, clock = make_match(match_duration_ms=10_000)
    reveal_all(m)
    grant(m, "a", (0, 0))
    aid = start_attempt(m, clock, "a", (1, 0), "easy", at=9_000)
    clock.t = 10_000
    m.tick()
    assert m.attempts[aid].status == "abandoned"
    late = answer(m, "a", aid, at=10_500)
    assert late == []
    assert m.owner_of((1, 0)) is None


def test_winner_has_most_cells() -> None:
    m, clock = make_match(match_duration_ms=10_000)
    grant(m, "a", (0, 0))
    grant(m, "a", (1, 0))
    grant(m, "b", (2, 0))
    clock.t = 10_000
    end = [e for e in m.tick() if e.type == "match_end"][0]
    assert end.payload["result"] == "winner"
    assert end.payload["winner"] == "a"


def test_tie_ends_as_a_tie() -> None:
    m, clock = make_match(match_duration_ms=10_000)
    grant(m, "a", (0, 0))
    grant(m, "b", (2, 0))
    clock.t = 10_000
    events = m.tick()
    assert types(events) == ["match_end"]
    assert events[0].payload["result"] == "tie"
    assert events[0].payload["tied"] == ["a", "b"]


def test_tie_at_zero_cells_is_a_draw() -> None:
    m, clock = make_match(match_duration_ms=10_000)
    clock.t = 10_000
    events = m.tick()
    assert events[0].payload["result"] == "draw"
