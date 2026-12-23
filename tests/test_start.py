"""Starting layout: six players, fixed tiles on a hexagon around the origin, 25-cell board."""

import pytest

from app.engine.hexgrid import distance
from app.engine.match import Match, RuleViolation
from app.engine.rules import RulesConfig
from tests.helpers import PLAYERS, answer, make_match, start_attempt


def _homes(m: Match) -> list[tuple[int, int]]:
    return [m.players[uid].home for uid in PLAYERS]


def test_six_homes_at_distance_four_from_origin() -> None:
    m, _ = make_match(players=PLAYERS, radius=6)
    homes = _homes(m)
    assert len(set(homes)) == 6
    assert all(distance((0, 0), h) == 4 for h in homes)


def test_neighbouring_homes_are_four_apart_around_the_hexagon() -> None:
    m, _ = make_match(players=PLAYERS, radius=6)
    homes = _homes(m)
    for i in range(6):
        assert distance(homes[i], homes[(i + 1) % 6]) == 4


def test_every_pair_of_homes_is_at_least_four_apart() -> None:
    m, _ = make_match(players=PLAYERS, radius=6)
    homes = _homes(m)
    for i, a in enumerate(homes):
        for b in homes[i + 1 :]:
            assert distance(a, b) >= 4


def test_origin_starts_neutral_and_homes_are_visible() -> None:
    m, _ = make_match(players=PLAYERS, radius=6)
    assert m.owner_of((0, 0)) is None
    for home in _homes(m):
        assert home in m.revealed


def test_layout_is_deterministic() -> None:
    a, _ = make_match(players=PLAYERS, radius=6)
    b, _ = make_match(players=PLAYERS, radius=6)
    assert _homes(a) == _homes(b)


def test_match_needs_exactly_six_players() -> None:
    with pytest.raises(ValueError):
        make_match(players=("a", "b", "c", "d", "e"), radius=6)
    with pytest.raises(ValueError):
        make_match(players=(*PLAYERS, "g"), radius=6)


def test_board_too_small_for_the_starting_ring_is_refused() -> None:
    with pytest.raises(ValueError):
        make_match(players=PLAYERS, radius=3)


def test_player_claims_their_own_tile_by_solving() -> None:
    m, clock = make_match(players=PLAYERS, radius=6)
    home = m.players["a"].home
    aid = start_attempt(m, clock, "a", home, "easy", at=0)
    answer(m, "a", aid, at=1_000)
    assert m.owner_of(home) == "a"


def test_player_cannot_try_another_players_tile() -> None:
    m, _ = make_match(players=PLAYERS, radius=6)
    with pytest.raises(RuleViolation) as exc:
        m.select_cell("a", m.players["b"].home, "easy")
    assert exc.value.code == "not_home_tile"


def test_game_board_is_the_25_side_hexagon() -> None:
    cfg = RulesConfig()
    assert cfg.grid_radius == 24  # side length 25
    m, _ = make_match(players=PLAYERS, radius=cfg.grid_radius)
    assert len(m.cells) == 1801
    assert all(distance((0, 0), h) == 4 for h in _homes(m))


def test_config_rejects_bad_start_distance() -> None:
    with pytest.raises(ValueError):
        RulesConfig(start_distance=0)
