"""Metrics: counters, per-minute rates, the text format, the /metrics endpoint and match counts."""

import os

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.api.server import create_app
from app.core.config import Settings, get_settings
from app.core.metrics import Metrics, resident_memory_bytes
from app.engine.match import Match
from app.engine.rules import RulesConfig
from app.persistence.event_writer import EventWriter
from app.persistence.repository import EventRecord
from app.runtime.match_runtime import MatchRuntime
from tests.gateway_helpers import FakeRegistry
from tests.helpers import PLAYERS, FakeClock

TOKEN = "metrics-test-token-that-is-long-enough"


def test_marks_count_in_total_and_in_the_last_minute() -> None:
    now = [0.0]
    metrics = Metrics(clock=lambda: now[0])
    metrics.mark("rejected_commands")
    now[0] = 30.0
    metrics.mark("rejected_commands")
    text = metrics.render()
    assert "rejected_commands_total 2" in text
    assert "rejected_commands_per_minute 2" in text

    now[0] = 61.0  # the first mark is now older than one minute
    assert metrics.per_minute("rejected_commands") == 1
    now[0] = 100.0
    assert metrics.per_minute("rejected_commands") == 0


def test_gauges_are_read_when_rendered() -> None:
    value = [3]
    metrics = Metrics()
    metrics.gauge("connected_players", lambda: value[0])
    assert "connected_players 3" in metrics.render()
    value[0] = 5
    assert "connected_players 5" in metrics.render()


def test_render_uses_the_prometheus_text_format() -> None:
    metrics = Metrics()
    metrics.inc("slow_players_disconnected_total")
    metrics.gauge("active_matches", lambda: 0)
    text = metrics.render()
    assert "# TYPE slow_players_disconnected_total counter" in text
    assert "# TYPE active_matches gauge" in text


@pytest.mark.skipif(not os.path.exists("/proc/self/statm"), reason="needs /proc")
def test_resident_memory_is_reported() -> None:
    assert resident_memory_bytes() > 0


@pytest.mark.asyncio
async def test_rejected_commands_are_counted_during_a_match() -> None:
    metrics = Metrics()
    writer: EventWriter[EventRecord] = EventWriter(
        _discard, max_queue=100, batch_size=10, flush_interval_s=1, max_retries=0
    )
    match = Match("seed-1", RulesConfig(grid_radius=5), FakeClock(0), PLAYERS)

    async def status(_: str) -> None:
        return None

    runtime = MatchRuntime(match, "m1", writer, next_seq=1, set_status=status, metrics=metrics)
    runtime.start()
    try:
        for _ in range(3):
            runtime.submit("select_cell", "a", {"cell": [99, 99], "difficulty": "easy"})
        await runtime.settled()
        assert "rejected_commands_total 3" in metrics.render()
    finally:
        await runtime.stop()


async def _discard(batch: list[EventRecord]) -> None:
    return None


def _client(monkeypatch: pytest.MonkeyPatch, token: str | None) -> TestClient:
    if token is None:
        monkeypatch.delenv("APP_METRICS_TOKEN", raising=False)
    else:
        monkeypatch.setenv("APP_METRICS_TOKEN", token)
    get_settings.cache_clear()
    app = create_app(get_settings(), registry=FakeRegistry(), restore_matches=False)  # type: ignore[arg-type]
    return TestClient(app)


def test_metrics_endpoint_is_off_without_a_token(monkeypatch: pytest.MonkeyPatch) -> None:
    with _client(monkeypatch, None) as client:
        assert client.get("/metrics").status_code == 404


def test_metrics_endpoint_requires_the_token(monkeypatch: pytest.MonkeyPatch) -> None:
    with _client(monkeypatch, TOKEN) as client:
        assert client.get("/metrics").status_code == 401
        wrong = {"Authorization": "Bearer " + "x" * len(TOKEN)}
        assert client.get("/metrics", headers=wrong).status_code == 401


def test_metrics_endpoint_serves_the_gauges_to_the_holder_of_the_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with _client(monkeypatch, TOKEN) as client:
        response = client.get("/metrics", headers={"Authorization": f"Bearer {TOKEN}"})
        assert response.status_code == 200
        assert "connected_players 0" in response.text
        assert "writer_queue_depth" in response.text
        assert "event_loop_lag_max_ms" in response.text


def test_metrics_token_must_be_long_enough() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, metrics_token="short")  # type: ignore[call-arg]
