"""What one player sees of a match right now. Built from the engine state, never stored."""

from typing import Any

from app.engine.match import Match

FINISHED_STATUSES = frozenset({"ended", "aborted"})


def snapshot(match: Match, user_id: str, *, resumed: bool) -> dict[str, Any]:
    now = match.clock.now_ms()
    player = match.players[user_id]
    attempt = match.attempts[player.active_attempt] if player.active_attempt else None
    return {
        "type": "snapshot",
        "seq": match.events[-1].seq if match.events else 0,
        "status": match.status,
        "time_left_ms": max(0, match.end_at_ms - now),
        "cooldown_ms": max(0, player.cooldown_until - now),
        "home": list(player.home),
        "resumed": resumed,
        "players": [
            {"user_id": uid, "cells": match.owned_count(uid), "eliminated": p.eliminated}
            for uid, p in match.players.items()
        ],
        "revealed": [list(c) for c in sorted(match.revealed)],
        "owned": [
            {
                "cell": list(c),
                "owner": match.cells[c].owner,
                "difficulty": match.cells[c].difficulty,
                "record_ms": match.cells[c].record_ms,
                "reinforced": match.cells[c].reinforced,
            }
            for c in match.owned_cells()
        ],
        "active_attempt": None
        if attempt is None
        else {
            "attempt_id": attempt.attempt_id,
            "cell": list(attempt.cell),
            "difficulty": attempt.difficulty,
            "kind": attempt.kind,
            "prompt": attempt.question.prompt,
            "first_sent_ms": attempt.first_sent_ms,
        },
    }


def match_results(match: Match) -> dict[str, Any]:
    """Outcome and cell counts of a match. Callers show these only once it has finished."""
    ending: dict[str, Any] = next(
        (e.payload for e in reversed(match.events) if e.type == "match_end"), {}
    )
    results: dict[str, Any] = {
        "outcome": ending.get("result", "aborted"),
        "cells": {uid: match.owned_count(uid) for uid in match.players},
    }
    for key in ("winner", "tied"):
        if key in ending:
            results[key] = ending[key]
    return results
