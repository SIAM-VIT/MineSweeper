"""Wall-clock time for live matches: milliseconds since 1970, so stored times survive a restart."""

import time

from app.engine.clock import Clock


class WallClock:
    def now_ms(self) -> int:
        return time.time_ns() // 1_000_000


class PinnedClock:
    """Reads one fixed time while a command runs, and the base clock otherwise.

    A command can read the time more than once. Pinning the reads to the time stored with the
    command makes the live run and a replay see the same values.
    """

    def __init__(self, base: Clock) -> None:
        self._base = base
        self._pinned: int | None = None

    def pin(self, at_ms: int) -> None:
        self._pinned = at_ms

    def unpin(self) -> None:
        self._pinned = None

    def now_ms(self) -> int:
        return self._base.now_ms() if self._pinned is None else self._pinned
