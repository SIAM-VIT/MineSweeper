"""Round-trip time from application-level ping and pong messages, in whole milliseconds.

The server sends a ping with a token. The client echoes the token in a pong. The round trip
is the time between the two. Samples use the same median rule as the match, so the
measurement and the match agree.
"""

from __future__ import annotations

import time
from collections import OrderedDict, deque
from collections.abc import Callable

from app.engine.rules import RulesConfig, rtt_median

MAX_PENDING_PINGS = 10


class LatencyTracker:
    def __init__(
        self,
        now: Callable[[], float] = time.monotonic,
        window: int = RulesConfig().rtt_window,
    ) -> None:
        self._now = now
        self._next_token = 1
        self._pending: OrderedDict[int, float] = OrderedDict()
        self._samples: deque[int] = deque(maxlen=window)

    def ping_sent(self) -> int:
        """Record a ping being sent. Returns the token the client must echo."""
        token = self._next_token
        self._next_token += 1
        self._pending[token] = self._now()
        while len(self._pending) > MAX_PENDING_PINGS:
            self._pending.popitem(last=False)  # a pong that never came is forgotten
        return token

    def pong_received(self, token: int) -> bool:
        """Record a pong. Returns False if the token is unknown or already answered."""
        sent = self._pending.pop(token, None)
        if sent is None:
            return False
        self._samples.append(round((self._now() - sent) * 1000))
        return True

    @property
    def samples(self) -> list[int]:
        return list(self._samples)

    @property
    def median_ms(self) -> int | None:
        return rtt_median(list(self._samples)) if self._samples else None
