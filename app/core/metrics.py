"""In-process metrics, rendered in the Prometheus text format by the /metrics endpoint.

Counters only grow. Gauges are read when the endpoint is called. Per-minute rates count the
events of the last 60 seconds. Nothing here is sent anywhere; a collector must scrape the
endpoint.
"""

from __future__ import annotations

import asyncio
import os
import sys
import time
from collections import deque
from collections.abc import Callable

from app.core.alerts import alert

WINDOW_SECONDS = 60.0
LAG_SAMPLE_SECONDS = 0.5


class Metrics:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._counters: dict[str, int] = {}
        self._gauges: dict[str, Callable[[], float]] = {}
        self._windows: dict[str, deque[float]] = {}
        self.lag_ms = 0.0
        self.lag_max_ms = 0.0

    def inc(self, name: str) -> None:
        """Add one to a counter. The name should end in _total."""
        self._counters[name] = self._counters.get(name, 0) + 1

    def mark(self, name: str) -> None:
        """Count an event as `<name>_total`, and keep it for the per-minute rate."""
        self.inc(f"{name}_total")
        self._windows.setdefault(name, deque()).append(self._clock())

    def per_minute(self, name: str) -> int:
        window = self._windows.get(name)
        if window is None:
            return 0
        cutoff = self._clock() - WINDOW_SECONDS
        while window and window[0] < cutoff:
            window.popleft()
        return len(window)

    def gauge(self, name: str, read: Callable[[], float]) -> None:
        self._gauges[name] = read

    def observe_lag(self, lag_ms: float) -> None:
        self.lag_ms = lag_ms
        self.lag_max_ms = max(self.lag_max_ms, lag_ms)

    def render(self) -> str:
        lines: list[str] = []
        for name, count in sorted(self._counters.items()):
            lines += [f"# TYPE {name} counter", f"{name} {count}"]
        for name in sorted(self._windows):
            lines += [
                f"# TYPE {name}_per_minute gauge",
                f"{name}_per_minute {self.per_minute(name)}",
            ]
        for name, read in sorted(self._gauges.items()):
            lines += [f"# TYPE {name} gauge", f"{name} {read():g}"]
        return "\n".join(lines) + "\n"


async def monitor_event_loop(metrics: Metrics, alert_above_ms: float) -> None:
    """Measure how late a short sleep wakes. A late wake-up means the loop was busy."""
    loop = asyncio.get_running_loop()
    while True:
        started = loop.time()
        await asyncio.sleep(LAG_SAMPLE_SECONDS)
        lag_ms = max(0.0, (loop.time() - started - LAG_SAMPLE_SECONDS) * 1000)
        metrics.observe_lag(lag_ms)
        if lag_ms > alert_above_ms:
            alert("event_loop_lag", lag_ms=round(lag_ms, 1))


def resident_memory_bytes() -> float:
    """Resident memory of this process. Zero where /proc is not available."""
    if sys.platform == "win32":
        return 0.0  # no /proc, and os.sysconf does not exist on Windows
    try:
        with open("/proc/self/statm") as handle:
            pages = int(handle.read().split()[1])
    except (OSError, ValueError, IndexError):
        return 0.0
    return float(pages * os.sysconf("SC_PAGE_SIZE"))
