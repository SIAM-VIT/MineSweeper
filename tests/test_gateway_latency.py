"""Latency over a real connection: a known delay is measured within tolerance."""

import json
import time
from contextlib import ExitStack

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.server import create_app
from app.core.config import get_settings
from app.security.tokens import issue_token

ORIGIN = "https://game.example"
ARTIFICIAL_DELAY_S = 0.15
TOLERANCE_MS = 120  # generous: the test client and thread add scheduling time


def _app() -> FastAPI:
    settings = get_settings().model_copy(
        update={"allowed_origins": [ORIGIN], "ws_ping_interval_seconds": 0.1}
    )
    return create_app(settings, restore_matches=False)


def _next_message(ws, kind: str) -> dict:  # type: ignore[no-untyped-def]
    while True:
        message = ws.receive_json()
        if message["type"] == kind:
            return message


def test_measured_rtt_matches_the_artificial_delay() -> None:
    app = _app()
    with TestClient(app) as client, ExitStack() as stack:
        ws = stack.enter_context(client.websocket_connect("/ws", headers={"origin": ORIGIN}))
        secret = get_settings().jwt_secret.get_secret_value()
        token = issue_token("user-1", secret, 60, int(time.time()))
        ws.send_text(json.dumps({"type": "auth", "token": token, "protocol_version": 1}))
        assert ws.receive_json()["type"] == "authenticated"

        ping = _next_message(ws, "ping")
        time.sleep(ARTIFICIAL_DELAY_S)  # the client answers late by a known amount
        ws.send_text(json.dumps({"type": "pong", "ts": ping["ts"]}))

        # A later command gets a reply only after the pong has been handled.
        ws.send_text(json.dumps({"type": "cancel_attempt", "attempt_id": "a1"}))
        assert _next_message(ws, "rejected")["code"] == "not_in_match"

        (conn,) = app.state.connections
        measured = conn.latency.median_ms
        assert measured is not None
        assert abs(measured - ARTIFICIAL_DELAY_S * 1000) <= TOLERANCE_MS
