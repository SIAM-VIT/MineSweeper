"""Origin checks for CORS and the WebSocket handshake. Exact match only, no wildcards."""

from __future__ import annotations

from collections.abc import Iterable


def is_allowed_origin(origin: str | None, allowed: Iterable[str]) -> bool:
    return origin is not None and origin in set(allowed)
