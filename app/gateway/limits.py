"""Per-connection message rate limit: a token bucket."""

from __future__ import annotations

import time
from collections.abc import Callable


class MessageRateLimiter:
    """Allows a burst of `per_second` messages, refilled at `per_second` tokens per second."""

    def __init__(self, per_second: int, now: Callable[[], float] = time.monotonic) -> None:
        self._capacity = float(per_second)
        self._tokens = float(per_second)
        self._now = now
        self._last = now()

    def allow(self) -> bool:
        """Take one token for a message. False means the message must be dropped."""
        current = self._now()
        elapsed = current - self._last
        self._last = current
        self._tokens = min(self._capacity, self._tokens + elapsed * self._capacity)
        if self._tokens >= 1.0:
            self._tokens -= 1.0
            return True
        return False
