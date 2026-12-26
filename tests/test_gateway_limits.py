"""Message rate limit: a flooding connection is throttled, and other connections are not."""

import json
import time
from contextlib import ExitStack
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.testclient import WebSocketTestSession

from app.api.server import create_app
from app.core.config import get_settings
from app.gateway.limits import MessageRateLimiter
from app.security.tokens import issue_token

ORIGIN = "https://game.example"


def _app(**overrides: object) -> FastAPI:
    settings = get_settings().model_copy(
        update={"allowed_origins": [ORIGIN], "ws_ping_interval_seconds": 3600.0, **overrides}
    )
    return create_app(settings, restore_matches=False)


def _authenticated(stack: ExitStack, client: TestClient, user_id: str) -> WebSocketTestSession:
    ws = stack.enter_context(client.websocket_connect("/ws", headers={"origin": ORIGIN}))
    secret = get_settings().jwt_secret.get_secret_value()
    token = issue_token(user_id, secret, 60, int(time.time()))
    ws.send_text(json.dumps({"type": "auth", "token": token, "protocol_version": 1}))
    assert ws.receive_json()["type"] == "authenticated"
    return ws


class FakeClock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


def test_burst_is_allowed_then_excess_is_refused() -> None:
    clock = FakeClock()
    limiter = MessageRateLimiter(20, now=clock)
    assert sum(limiter.allow() for _ in range(30)) == 20


def test_tokens_refill_at_the_configured_rate() -> None:
    clock = FakeClock()
    limiter = MessageRateLimiter(20, now=clock)
    for _ in range(20):
        limiter.allow()
    clock.t += 0.5  # half a second refills ten tokens
    assert sum(limiter.allow() for _ in range(15)) == 10


def test_idle_time_does_not_build_up_more_than_one_burst() -> None:
    clock = FakeClock()
    limiter = MessageRateLimiter(20, now=clock)
    clock.t += 3600
    assert sum(limiter.allow() for _ in range(30)) == 20


def test_flooding_connection_is_throttled_and_others_are_unaffected() -> None:
    with TestClient(_app(ws_messages_per_second=5)) as client, ExitStack() as stack:
        flood = _authenticated(stack, client, "flooder")
        steady = _authenticated(stack, client, "steady")
        for _ in range(40):
            flood.send_text(json.dumps({"type": "pong", "ts": 1}))  # no reply expected
        notice: dict[str, Any] = flood.receive_json()
        assert notice == {"seq": None, "type": "notice", "code": "rate_limited"}

        steady.send_text(json.dumps({"type": "select_cell", "cell": [0, 0], "difficulty": "easy"}))
        assert steady.receive_json()["code"] == "not_in_match"
