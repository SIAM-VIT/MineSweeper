"""Questions. Every tile currently gets the same placeholder question.

A real generator replaces `make_question`. It already receives the inputs it needs
(seed, player, cell, difficulty, solve count), so callers do not change.
"""

from __future__ import annotations

from dataclasses import dataclass

from .hexgrid import Cell
from .rules import DIFFICULTIES

PLACEHOLDER_PROMPT = "Placeholder question: 6 × 7 = ?"
PLACEHOLDER_ANSWER = 42


@dataclass(frozen=True)
class Question:
    prompt: str
    answer: int


def make_question(
    seed: str, user_id: str, cell: Cell, difficulty: str, solve_count: int
) -> Question:
    if difficulty not in DIFFICULTIES:
        raise ValueError(f"unknown difficulty: {difficulty!r}")
    return Question(PLACEHOLDER_PROMPT, PLACEHOLDER_ANSWER)


def check_answer(question: Question, text: str) -> bool:
    try:
        return int(text.strip()) == question.answer
    except ValueError:
        return False
