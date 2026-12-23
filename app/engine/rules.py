"""Tunable rules and the timing and capture formulas. Pure functions, no I/O."""

from __future__ import annotations

from dataclasses import dataclass

DIFFICULTIES: tuple[str, ...] = ("easy", "medium", "hard")
DIFFICULTY_RANK: dict[str, int] = {"easy": 0, "medium": 1, "hard": 2}


@dataclass(frozen=True)
class RulesConfig:
    # Hexagon with side length 25 cells: radius 24, 1,801 cells.
    grid_radius: int = 24
    # Placeholder until playtesting sets the match length.
    match_duration_ms: int = 600_000

    # Values from the design document.
    min_record_ms: int = 300
    rtt_cap_ms: int = 200
    rtt_window: int = 5
    steal_margin_ms: int = 150
    cooldown_ms: int = 5_000

    # Each starting tile is this many cells from the origin, on a hexagon around it.
    # Neighbouring starting tiles are therefore this many cells apart too.
    start_distance: int = 4

    # Reinforcement. True means the two hard captures must be next to each other.
    require_adjacent_hard_sequence: bool = True

    def __post_init__(self) -> None:
        if self.grid_radius < 1:
            raise ValueError("grid_radius must be at least 1")
        if self.match_duration_ms <= 0:
            raise ValueError("match_duration_ms must be positive")
        if self.rtt_window < 1:
            raise ValueError("rtt_window must be at least 1")
        if self.start_distance < 1:
            raise ValueError("start_distance must be at least 1")


def rtt_median(samples: list[int]) -> int:
    if not samples:
        return 0
    ordered = sorted(samples)
    return ordered[len(ordered) // 2]


def effective_ms(elapsed_ms: int, rtt_ms: int, cfg: RulesConfig) -> int:
    """Recorded solve time: elapsed time minus capped network delay, never below the floor."""
    return max(cfg.min_record_ms, elapsed_ms - min(rtt_ms, cfg.rtt_cap_ms))


def beats(
    att_difficulty: str,
    att_ms: int,
    rec_difficulty: str,
    rec_ms: int,
    cfg: RulesConfig,
) -> bool:
    """Does an attempt take a cell that currently has this record?

    A higher difficulty always wins. The same difficulty must be faster by the steal margin.
    A lower difficulty never wins.
    """
    attacker = DIFFICULTY_RANK[att_difficulty]
    record = DIFFICULTY_RANK[rec_difficulty]
    if attacker != record:
        return attacker > record
    return att_ms < rec_ms - cfg.steal_margin_ms
