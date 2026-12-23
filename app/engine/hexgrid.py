"""Hex grid in axial coordinates (q, r). Pure functions, no I/O."""

from __future__ import annotations

Cell = tuple[int, int]

_DIRECTIONS: tuple[Cell, ...] = ((1, 0), (1, -1), (0, -1), (-1, 0), (-1, 1), (0, 1))


def neighbors(cell: Cell) -> list[Cell]:
    q, r = cell
    return [(q + dq, r + dr) for dq, dr in _DIRECTIONS]


def distance(a: Cell, b: Cell) -> int:
    dq = a[0] - b[0]
    dr = a[1] - b[1]
    return max(abs(dq), abs(dr), abs(dq + dr))


def within(center: Cell, radius: int) -> list[Cell]:
    """Every cell at most `radius` steps from `center`. Not clipped to any board."""
    cq, cr = center
    result: list[Cell] = []
    for dq in range(-radius, radius + 1):
        low = max(-radius, -dq - radius)
        high = min(radius, -dq + radius)
        for dr in range(low, high + 1):
            result.append((cq + dq, cr + dr))
    return result


_CORNER_DIRECTIONS: tuple[Cell, ...] = ((1, 0), (0, 1), (-1, 1), (-1, 0), (0, -1), (1, -1))


def ring_corners(radius: int) -> list[Cell]:
    """The six corners of the hexagonal ring at `radius`, in order around the ring."""
    return [(radius * dq, radius * dr) for dq, dr in _CORNER_DIRECTIONS]


def board_cells(radius: int) -> list[Cell]:
    """The hexagonal board of the given radius, centred on (0, 0)."""
    return within((0, 0), radius)
