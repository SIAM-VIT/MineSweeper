"""REST endpoints and the match connection: join, play, reconnect, end, and read the result."""

import json
import time
from contextlib import ExitStack
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.testclient import WebSocketTestSession

from app.api.server import create_app
from app.core.config import get_settings
from app.security.tokens import issue_token
from tests.gateway_helpers import FakeRegistry
from tests.helpers import PLAYERS, FakeClock

ORIGIN = "https://game.example"
PLACEHOLDER_ANSWER = "42"  # the placeholder question is 6 x 7


def _app(registry: FakeRegistry) -> Any:
    settings = get_settings().model_copy(
        update={
            "allowed_origins": [ORIGIN],
            "ws_ping_interval_seconds": 3600.0,
        }
    )
    return create_app(settings, registry=registry, restore_matches=False)  # type: ignore[arg-type]


def _bearer(user_id: str) -> dict[str, str]:
    secret = get_settings().jwt_secret.get_secret_value()
    return {"Authorization": "Bearer " + issue_token(user_id, secret, 60, int(time.time()))}


def _connect(stack: ExitStack, client: TestClient, user_id: str) -> WebSocketTestSession:
    ws = stack.enter_context(client.websocket_connect("/ws", headers={"origin": ORIGIN}))
    ws.send_text(
        json.dumps(
            {
                "type": "auth",
                "token": _bearer(user_id)["Authorization"].removeprefix("Bearer "),
                "protocol_version": 1,
            }
        )
    )
    assert ws.receive_json()["type"] == "authenticated"
    return ws


def _until(ws: WebSocketTestSession, kind: str) -> dict[str, Any]:
    for _ in range(100):
        message = ws.receive_json()
        if message["type"] == kind:
            return message
    raise AssertionError(f"no {kind} message")


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(0)


def test_health_counts_matches_and_connected_players(clock: FakeClock) -> None:
    fake = FakeRegistry(clock)
    with TestClient(_app(fake)) as client:
        assert client.get("/health").json() == {
            "status": "ok",
            "active_matches": 0,
            "connected_players": 0,
        }
        with ExitStack() as stack:
            _connect(stack, client, "a")
            assert client.get("/health").json()["connected_players"] == 1


def test_join_requires_a_login(clock: FakeClock) -> None:
    with TestClient(_app(FakeRegistry(clock))) as client:
        assert client.post("/lobby/join").status_code == 401
        bad = {"Authorization": "Bearer not-a-token"}
        assert client.post("/lobby/join", headers=bad).status_code == 401


def test_lobby_lists_waiting_seats_and_refuses_a_second_seat(clock: FakeClock) -> None:
    with TestClient(_app(FakeRegistry(clock))) as client:
        first = client.post("/lobby/join", headers=_bearer("a")).json()
        assert first["started"] is False
        assert first["seats_taken"] == 1
        listing = client.get("/lobby").json()["matches"]
        assert [(m["match_id"], m["seats_taken"], m["seats_total"]) for m in listing] == [
            (first["match_id"], 1, 6)
        ]
        assert client.post("/lobby/join", headers=_bearer("a")).status_code == 409


def test_sixth_join_starts_the_match_and_the_lobby_empties(clock: FakeClock) -> None:
    with TestClient(_app(FakeRegistry(clock))) as client:
        responses = [client.post("/lobby/join", headers=_bearer(u)).json() for u in PLAYERS]
        assert responses[-1]["started"] is True
        match_id = responses[-1]["match_id"]
        assert client.get("/lobby").json()["matches"] == []

        view = client.get(f"/matches/{match_id}").json()
        assert view["status"] == "running"
        assert sorted(view["players"]) == sorted(PLAYERS)
        assert view["results"] is None
        assert set(view) == {"match_id", "status", "players", "results"}  # no cell data


def test_unknown_match_is_not_found(clock: FakeClock) -> None:
    with TestClient(_app(FakeRegistry(clock))) as client:
        assert client.get("/matches/does-not-exist").status_code == 404


def test_scripted_player_joins_plays_reconnects_and_reads_the_result() -> None:
    clock = FakeClock(0)
    fake = FakeRegistry(clock, duration_ms=10_000)
    app = _app(fake)
    with TestClient(app) as client:
        for user_id in PLAYERS:
            joined = client.post("/lobby/join", headers=_bearer(user_id)).json()
        match_id = joined["match_id"]
        runtime = fake.get(match_id)
        assert runtime is not None
        home = runtime.match.players["a"].home

        # Play starts, then the connection drops mid-attempt. The attempt is voided.
        with ExitStack() as stack:
            ws = _connect(stack, client, "a")
            assert _until(ws, "snapshot")["active_attempt"] is None
            ws.send_text(
                json.dumps({"type": "select_cell", "cell": list(home), "difficulty": "easy"})
            )
            started = _until(ws, "attempt_started")
            first_sent = started["first_sent_ms"]
            clock.advance(2_000)
        with ExitStack() as stack:
            ws = _connect(stack, client, "a")
            snapshot = _until(ws, "snapshot")
            assert snapshot["active_attempt"] is None
            clock.advance(1_000)

            # Reselecting the same cell keeps the original question timer.
            ws.send_text(
                json.dumps({"type": "select_cell", "cell": list(home), "difficulty": "easy"})
            )
            resumed = _until(ws, "attempt_started")
            assert resumed["first_sent_ms"] == first_sent

            # A wrong answer starts a cooldown. It survives a reconnect.
            ws.send_text(
                json.dumps(
                    {"type": "submit_answer", "attempt_id": resumed["attempt_id"], "answer": "41"}
                )
            )
            _until(ws, "cooldown")
        with ExitStack() as stack:
            ws = _connect(stack, client, "a")
            snapshot = _until(ws, "snapshot")
            assert snapshot["cooldown_ms"] > 0
            ws.send_text(
                json.dumps({"type": "select_cell", "cell": list(home), "difficulty": "easy"})
            )
            assert _until(ws, "rejected")["code"] == "cooldown"

            clock.advance(6_000)
            ws.send_text(
                json.dumps({"type": "select_cell", "cell": list(home), "difficulty": "easy"})
            )
            attempt = _until(ws, "attempt_started")
            ws.send_text(
                json.dumps(
                    {
                        "type": "submit_answer",
                        "attempt_id": attempt["attempt_id"],
                        "answer": PLACEHOLDER_ANSWER,
                    }
                )
            )
            _until(ws, "cell_update")  # the home tile is captured

        # The match runs until its time is up, then the result is readable over REST.
        assert client.get(f"/matches/{match_id}").json()["status"] == "running"
        clock.advance(10_000)

        async def _tick() -> None:
            runtime.submit("tick", "system", {})

        client.portal.call(_tick)  # type: ignore[union-attr]
        view = client.get(f"/matches/{match_id}").json()
        assert view["status"] == "ended"
        assert view["results"]["outcome"] == "winner"
        assert view["results"]["winner"] == "a"
        assert view["results"]["cells"]["a"] == 1
