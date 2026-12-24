"""Wall-clock time for live matches: milliseconds since 1970, so stored times survive a restart."""

import time


class WallClock:
    def now_ms(self) -> int:
        return time.time_ns() // 1_000_000