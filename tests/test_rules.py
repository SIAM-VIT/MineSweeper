import pytest

from app.engine.questions import check_answer, make_question
from app.engine.rules import RulesConfig, beats, effective_ms, rtt_median

CFG = RulesConfig()


# Timing


def test_floor_applies_to_fast_answers() -> None:
    assert effective_ms(100, 0, CFG) == 300


def test_floor_boundary() -> None:
    assert effective_ms(500, 200, CFG) == 300
    assert effective_ms(1000, 200, CFG) == 800


def test_rtt_is_capped() -> None:
    assert effective_ms(1000, 900, CFG) == 800  # only 200 ms credited


def test_rtt_below_cap_is_subtracted() -> None:
    assert effective_ms(1000, 50, CFG) == 950


def test_median_of_samples() -> None:
    assert rtt_median([]) == 0
    assert rtt_median([5, 1, 3]) == 3
    assert rtt_median([1, 2, 3, 4]) == 3


# Capture rules


def test_higher_difficulty_wins_regardless_of_time() -> None:
    assert beats("hard", 20_000, "medium", 300, CFG)


def test_lower_difficulty_never_wins() -> None:
    assert not beats("easy", 300, "medium", 9_000, CFG)


def test_same_difficulty_needs_the_margin() -> None:
    assert beats("medium", 7_849, "medium", 8_000, CFG)
    assert not beats("medium", 7_850, "medium", 8_000, CFG)
    assert not beats("medium", 8_000, "medium", 8_000, CFG)


def test_worked_example_from_design() -> None:
    # A records 8 s on medium. B's own solve takes 5 s, which beats 8 s by the margin.
    assert beats("medium", 5_000, "medium", 8_000, CFG)


# Questions


def test_every_tile_gets_the_same_placeholder_question() -> None:
    a = make_question("s", "u1", (0, 0), "easy", 0)
    b = make_question("s", "u2", (3, -1), "hard", 4)
    assert a == b


def test_placeholder_answer_is_checked() -> None:
    q = make_question("s", "u", (0, 0), "medium", 0)
    assert check_answer(q, "42")
    assert check_answer(q, " 42 ")
    assert not check_answer(q, "41")
    assert not check_answer(q, "")
    assert not check_answer(q, "abc")


def test_unknown_difficulty_is_refused() -> None:
    with pytest.raises(ValueError):
        make_question("s", "u", (0, 0), "impossible", 0)


def test_rules_defaults_match_design_values() -> None:
    assert CFG.min_record_ms == 300
    assert CFG.rtt_cap_ms == 200
    assert CFG.steal_margin_ms == 150
    assert CFG.cooldown_ms == 5_000
