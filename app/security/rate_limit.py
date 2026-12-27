"""Sliding-window rate limiter kept in memory. One limiter per kind of key (IP, account)."""

from __future__ import annotations

import time
from collections import defaultdict, deque
from collections.abc import Callable


class RateLimiter:
    def __init__(
        self,
        limit: int,
        window_s: float,
        clock: Callable[[], float] = time.monotonic,
        max_keys: int = 10_000,
    ) -> None:
        self._limit = limit
        self._window = window_s
        self._clock = clock
        self._max_keys = max_keys
        self._hits: defaultdict[str, deque[float]] = defaultdict(deque)

    def allow(self, key: str) -> bool:
        """Record an attempt for `key`. Returns False when the key is over its limit."""
        now = self._clock()
        if key not in self._hits and len(self._hits) >= self._max_keys:
            self._make_room(now)
        hits = self._hits[key]
        while hits and hits[0] <= now - self._window:
            hits.popleft()
        if len(hits) >= self._limit:
            return False
        hits.append(now)
        return True

    def _make_room(self, now: float) -> None:
        """Keep memory bounded. Drop keys with no hit in the window, then the oldest keys.

        Dropping the oldest keys when the table is full can reset the count for an address that
        is actively hitting the limit. That is the price of a fixed memory bound.
        """
        cutoff = now - self._window
        for key in [k for k, hits in self._hits.items() if not hits or hits[-1] <= cutoff]:
            del self._hits[key]
        while len(self._hits) >= self._max_keys:
            del self._hits[next(iter(self._hits))]
