"""Alerts: each one is an error log line with a fixed name and the fields that explain it."""

import asyncio
import contextlib
import json
import logging
import time
from typing import Any

import pytest

from app.core.alerts import alert
from app.core.logging_setup import JsonFormatter
from app.core.metrics import Metrics, monitor_event_loop
from app.engine.match import Match
from app.persistence.event_writer import EventWriter
from app.runtime import match_runtime
from tests.helpers import PLAYERS, FakeClock
from tests.test_match_runtime import Harness


def _alerts(records: list[logging.LogRecord]) -> list[str]:
    return [r.alert for r in records if hasattr(r, "alert")]


def test_alert_line_carries_its_name_and_fields(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.ERROR, logger="alerts"):
        alert("example_alert", records=4)
    record = caplog.records[-1]
    assert record.levelno == logging.ERROR
    assert record.alert == "example_alert"  # type: ignore[attr-defined]
    assert record.records == 4  # type: ignore[attr-defined]


def test_json_log_line_includes_the_alert_fields() -> None:
    record = logging.LogRecord("alerts", logging.ERROR, __file__, 1, "alert", None, None)
    record.alert = "example_alert"  # type: ignore[attr-defined]
    record.records = 2  # type: ignore[attr-defined]
    line: dict[str, Any] = json.loads(JsonFormatter().format(record))
    assert line["alert"] == "example_alert"
    assert line["records"] == 2
    assert line["level"] == "ERROR"


@pytest.mark.asyncio
async def test_a_dropped_batch_raises_an_alert(caplog: pytest.LogCaptureFixture) -> None:
    async def down(batch: list[str]) -> None:
        raise OSError("database unreachable")

    writer: EventWriter[str] = EventWriter(
        down, max_queue=10, batch_size=10, flush_interval_s=1, max_retries=1, retry_backoff_s=0.0
    )
    writer.submit("record")
    with caplog.at_level(logging.ERROR, logger="alerts"):
        await writer.flush()
    assert writer.failed_batches == 1
    assert "event_batch_dropped" in _alerts(caplog.records)


@pytest.mark.asyncio
async def test_event_loop_stall_raises_an_alert(caplog: pytest.LogCaptureFixture) -> None:
    metrics = Metrics()
    with caplog.at_level(logging.ERROR, logger="alerts"):
        monitor = asyncio.create_task(monitor_event_loop(metrics, alert_above_ms=10.0))
        await asyncio.sleep(0)  # the monitor starts its first sleep
        time.sleep(0.7)  # block the loop past the sample interval
        await asyncio.sleep(0.05)  # the monitor wakes late and records the lag
        monitor.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await monitor
    assert metrics.lag_max_ms > 100
    assert "event_loop_lag" in _alerts(caplog.records)


@pytest.mark.asyncio
async def test_repeated_match_errors_raise_an_alert(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(match: Match, cmd: object) -> list[object]:
        raise RuntimeError("bug in a rule")

    monkeypatch.setattr(match_runtime, "apply", broken)
    harness = Harness(FakeClock(0))
    harness.runtime.start()
    try:
        with caplog.at_level(logging.ERROR, logger="alerts"):
            for _ in range(match_runtime.MATCH_ERROR_ALERT_AT):
                harness.runtime.submit(
                    "select_cell", PLAYERS[0], {"cell": [4, 0], "difficulty": "easy"}
                )
            await harness.runtime.settled()
        assert _alerts(caplog.records).count("repeated_match_errors") == 1
    finally:
        await harness.runtime.stop()
