"""Alerts are error log lines with a fixed `alert` field, so a log collector can match them.

An alert never raises and never changes game state. It only records that something needs
attention.
"""

from __future__ import annotations

import logging

log = logging.getLogger("alerts")


def alert(name: str, **fields: object) -> None:
    log.error("alert: %s", name, extra={"alert": name, **fields})
