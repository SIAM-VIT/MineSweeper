"""WebSocket gateway: origin check, authentication and message validation."""

import json
import time
from collections.abc import Iterator
from contextlib import ExitStack

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.testclient import WebSocketTestSession
from starlette.websockets import WebSocketDisconnect

from app.api.server import create_app
from app.core.config import get_settings
from app.security.tokens import issue_token

ORIGIN = "https://game.example"
CLOSE_POLICY = 1008
CLOSE_TOO_BIG = 1009


def _app(**overrides: object) -> FastAPI:
    settings = get_settings().model_copy(
        update={"allowed_origins": [ORIGIN], "ws_ping_interval_seconds": 3600.0, **overrides}
    )
    return create_app(settings, restore_matches=False)


def _token(user_id: str = "user-1", issued_at: int | None = None, ttl_minutes: int = 60) -> str:
    secret = get_settings().jwt_secret.get_secret_value()
    return issue_token(user_id, secret, ttl_minutes, issued_at or int(time.time()))


def _auth(token: str, version: int = 1) -> str:
    return json.dumps({"type": "auth", "token": token, "protocol_version": version})


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(_app()) as test_client:
        yield test_client


def _authenticated(stack: ExitStack, client: TestClient, user_id: str) -> WebSocketTestSession:
    ws = stack.enter_context(client.websocket_connect("/ws", headers={"origin": ORIGIN}))
    ws.send_text(_auth(_token(user_id)))
    assert ws.receive_json()["type"] == "authenticated"
    return ws


# ----- handshake -----------------------------------------------------------------------


def test_valid_token_is_accepted(client: TestClient) -> None:
    with client.websocket_connect("/ws", headers={"origin": ORIGIN}) as ws:
        ws.send_text(_auth(_token("user-7")))
        reply = ws.receive_json()
    assert reply == {"type": "authenticated", "user_id": "user-7", "protocol_version": 1}


def test_wrong_origin_is_refused(client: TestClient) -> None:
    with (
        pytest.raises(WebSocketDisconnect) as exc,
        client.websocket_connect("/ws", headers={"origin": "https://evil.example"}),
    ):
        pass
    assert exc.value.code == CLOSE_POLICY


def test_missing_origin_is_refused(client: TestClient) -> None:
    with pytest.raises(WebSocketDisconnect) as exc, client.websocket_connect("/ws"):
        pass
    assert exc.value.code == CLOSE_POLICY


def test_missing_token_closes_the_socket(client: TestClient) -> None:
    with client.websocket_connect("/ws", headers={"origin": ORIGIN}) as ws:
        ws.send_text(json.dumps({"type": "auth", "protocol_version": 1}))
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
    assert exc.value.code == CLOSE_POLICY


def test_bad_token_closes_the_socket(client: TestClient) -> None:
    with client.websocket_connect("/ws", headers={"origin": ORIGIN}) as ws:
        ws.send_text(_auth("not.a.token"))
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
    assert exc.value.code == CLOSE_POLICY


def test_token_signed_with_another_secret_is_refused(client: TestClient) -> None:
    forged = issue_token("user-1", "another-secret-of-at-least-32-characters", 60, int(time.time()))
    with client.websocket_connect("/ws", headers={"origin": ORIGIN}) as ws:
        ws.send_text(_auth(forged))
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
    assert exc.value.code == CLOSE_POLICY


def test_expired_token_is_refused(client: TestClient) -> None:
    expired = _token(issued_at=int(time.time()) - 3 * 3600, ttl_minutes=60)
    with client.websocket_connect("/ws", headers={"origin": ORIGIN}) as ws:
        ws.send_text(_auth(expired))
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
    assert exc.value.code == CLOSE_POLICY


def test_unsupported_protocol_version_is_refused(client: TestClient) -> None:
    with client.websocket_connect("/ws", headers={"origin": ORIGIN}) as ws:
        ws.send_text(_auth(_token(), version=99))
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
    assert exc.value.code == CLOSE_POLICY


def test_first_message_must_be_auth(client: TestClient) -> None:
    with client.websocket_connect("/ws", headers={"origin": ORIGIN}) as ws:
        ws.send_text(json.dumps({"type": "select_cell", "cell": [0, 0], "difficulty": "easy"}))
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
    assert exc.value.code == CLOSE_POLICY


def test_no_auth_within_the_time_limit_closes_the_socket() -> None:
    with (
        TestClient(_app(ws_auth_timeout_seconds=0.2)) as client,
        client.websocket_connect("/ws", headers={"origin": ORIGIN}) as ws,
        pytest.raises(WebSocketDisconnect) as exc,
    ):
        ws.receive_json()  # sends nothing; the server gives up after 0.2 s
    assert exc.value.code == CLOSE_POLICY


# ----- message validation --------------------------------------------------------------


def test_malformed_json_is_rejected_and_the_socket_stays_open(client: TestClient) -> None:
    with client.websocket_connect("/ws", headers={"origin": ORIGIN}) as ws:
        ws.send_text(_auth(_token()))
        ws.receive_json()
        ws.send_text("{not json")
        assert ws.receive_json() == {"seq": None, "type": "rejected", "code": "invalid_message"}
        ws.send_text(json.dumps({"type": "select_cell", "cell": [0, 0], "difficulty": "easy"}))
        assert ws.receive_json()["code"] == "not_in_match"


def test_unknown_type_is_rejected(client: TestClient) -> None:
    with client.websocket_connect("/ws", headers={"origin": ORIGIN}) as ws:
        ws.send_text(_auth(_token()))
        ws.receive_json()
        ws.send_text(json.dumps({"type": "join", "match_id": "x"}))
        assert ws.receive_json()["code"] == "invalid_message"


def test_extra_field_is_rejected(client: TestClient) -> None:
    with client.websocket_connect("/ws", headers={"origin": ORIGIN}) as ws:
        ws.send_text(_auth(_token()))
        ws.receive_json()
        ws.send_text(json.dumps({"type": "cancel_attempt", "attempt_id": "a1", "extra": True}))
        assert ws.receive_json()["code"] == "invalid_message"


def test_binary_frame_is_rejected(client: TestClient) -> None:
    with client.websocket_connect("/ws", headers={"origin": ORIGIN}) as ws:
        ws.send_text(_auth(_token()))
        ws.receive_json()
        ws.send_bytes(b"\x00\x01")
        assert ws.receive_json()["code"] == "invalid_message"


def test_oversized_message_closes_the_socket(client: TestClient) -> None:
    with client.websocket_connect("/ws", headers={"origin": ORIGIN}) as ws:
        ws.send_text(_auth(_token()))
        ws.receive_json()
        ws.send_text("x" * 5000)
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
    assert exc.value.code == CLOSE_TOO_BIG


def test_bad_messages_do_not_affect_other_connections(client: TestClient) -> None:
    with ExitStack() as stack:
        bad = _authenticated(stack, client, "user-1")
        good = _authenticated(stack, client, "user-2")
        bad.send_text("{not json")
        assert bad.receive_json()["code"] == "invalid_message"
        bad.send_text("x" * 5000)  # too big: only this connection is closed
        with pytest.raises(WebSocketDisconnect):
            bad.receive_json()
        good.send_text(json.dumps({"type": "pong", "ts": 1}))
        good.send_text(json.dumps({"type": "cancel_attempt", "attempt_id": "a1"}))
        assert good.receive_json()["code"] == "not_in_match"
