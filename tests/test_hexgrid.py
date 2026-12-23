from app.engine.hexgrid import board_cells, distance, neighbors, within


def test_board_sizes() -> None:
    for radius in range(0, 6):
        assert len(board_cells(radius)) == 3 * radius * (radius + 1) + 1


def test_every_cell_has_six_neighbours_at_distance_one() -> None:
    for n in neighbors((0, 0)):
        assert distance((0, 0), n) == 1
    assert len(set(neighbors((2, -1)))) == 6


def test_distance_is_symmetric() -> None:
    cells = board_cells(3)
    for a in cells:
        for b in cells:
            assert distance(a, b) == distance(b, a)


def test_within_matches_distance() -> None:
    for radius in range(0, 4):
        ring = within((0, 0), radius)
        assert len(ring) == 3 * radius * (radius + 1) + 1
        assert all(distance((0, 0), c) <= radius for c in ring)


def test_board_edge() -> None:
    board = set(board_cells(2))
    assert (2, 0) in board
    assert (3, 0) not in board
    assert (2, -2) in board
    assert (2, -3) not in board
