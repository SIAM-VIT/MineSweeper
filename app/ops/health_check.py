"""Keep-alive: request the health endpoint on an interval, so an idle free-tier host stays up.

Run it from a machine other than the host. An external uptime monitor pointed at the same URL
does the same job.
"""

from __future__ import annotations

import logging
import time
import urllib.error
import urllib.request

log = logging.getLogger("keep_alive")


def check_once(url: str, timeout_s: float = 30.0) -> bool:
    """True when the URL answers with HTTP 200 in time."""
    try:
        with urllib.request.urlopen(url, timeout=timeout_s) as response:
            return bool(response.status == 200)
    except (OSError, urllib.error.URLError):
        return False


def keep_alive(url: str, interval_s: float) -> None:
    """Check the URL forever, logging each result."""
    while True:
        ok = check_once(url)
        if ok:
            log.info("health check passed", extra={"url": url})
        else:
            log.warning("health check failed", extra={"url": url})
        time.sleep(interval_s)
