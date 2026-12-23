"""The only time source the engine knows about. The runtime supplies the real one."""

from __future__ import annotations

from typing import Protocol


class Clock(Protocol):
    def now_ms(self) -> int: ...
