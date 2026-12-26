"""The WebSocket endpoint: origin check, authentication, then the match."""

from __future__ import annotations

import asyncio
import contextlib
import time

from fastapi import APIRouter, WebSocket

from app.core.config import Settings
from app.core.metrics import Metrics
from app.gateway.connection import Connection
from app.gateway.limits import MessageRateLimiter
from app.gateway.protocol import (
    PROTOCOL_VERSION,
    SUPPORTED_VERSIONS,
    InvalidMessage,
    parse_auth,
    parse_client_message,
)
from app.gateway.session import attach, detach, rejected, replace_previous, route
from app.security.origins import is_allowed_origin
from app.security.tokens import TokenError, verify_token

router = APIRouter(tags=["gateway"])

CLOSE_POLICY = 1008  # refused for origin, authentication or protocol reasons
CLOSE_TOO_BIG = 1009
NOTICE_INTERVAL_SECONDS = 1.0  # at most one rate-limit notice per second per connection


@router.websocket("/ws")
async def gateway(websocket: WebSocket) -> None:
    settings: Settings = websocket.app.state.settings
    if not is_allowed_origin(websocket.headers.get("origin"), settings.allowed_origins):
        await _close(websocket, CLOSE_POLICY, "origin not allowed")
        return
    await websocket.accept()
    user_id = await _authenticate(websocket, settings)
    if user_id is None:
        return
    await websocket.send_json(
        {"type": "authenticated", "user_id": user_id, "protocol_version": PROTOCOL_VERSION}
    )
    await _serve(websocket, settings, user_id)


async def _authenticate(websocket: WebSocket, settings: Settings) -> str | None:
    """Wait for the auth message. Returns the user id, or None after closing the socket."""
    try:
        async with asyncio.timeout(settings.ws_auth_timeout_seconds):
            message = await websocket.receive()
    except TimeoutError:
        await _close(websocket, CLOSE_POLICY, "auth timeout")
        return None
    if message["type"] == "websocket.disconnect":
        return None

    text = message.get("text")
    if text is None:
        await _close(websocket, CLOSE_POLICY, "invalid auth")
        return None
    if len(text.encode()) > settings.ws_max_message_bytes:
        await _close(websocket, CLOSE_TOO_BIG, "message too big")
        return None
    try:
        auth = parse_auth(text)
    except InvalidMessage:
        await _close(websocket, CLOSE_POLICY, "invalid auth")
        return None
    if auth.protocol_version not in SUPPORTED_VERSIONS:
        await _close(websocket, CLOSE_POLICY, "unsupported protocol version")
        return None
    try:
        return verify_token(auth.token, settings.jwt_secret.get_secret_value())
    except TokenError:
        await _close(websocket, CLOSE_POLICY, "invalid token")
        return None


async def _serve(websocket: WebSocket, settings: Settings, user_id: str) -> None:
    """Run the connection until the client leaves or the server closes it."""
    conn = Connection(websocket)
    conn.user_id = user_id
    conn.start()
    connections: set[Connection] = websocket.app.state.connections
    replace_previous(connections, user_id)
    connections.add(conn)
    await attach(conn, websocket.app.state.registry)
    limiter = MessageRateLimiter(settings.ws_messages_per_second)
    pinger = asyncio.create_task(_ping_loop(conn, settings.ws_ping_interval_seconds))
    try:
        await _receive_loop(websocket, settings, conn, limiter)
    finally:
        pinger.cancel()
        connections.discard(conn)
        detach(conn)
        conn.stop()


async def _ping_loop(conn: Connection, interval_seconds: float) -> None:
    while True:
        await asyncio.sleep(interval_seconds)
        conn.send({"type": "ping", "ts": conn.latency.ping_sent()})


async def _receive_loop(
    websocket: WebSocket, settings: Settings, conn: Connection, limiter: MessageRateLimiter
) -> None:
    """Handle client messages. A bad message is answered, not fatal. Excess is dropped."""
    last_notice = float("-inf")
    metrics: Metrics = websocket.app.state.metrics
    while not conn.closed.is_set():
        message = await websocket.receive()
        if message["type"] == "websocket.disconnect":
            return
        if not limiter.allow():
            metrics.inc("messages_rate_limited_total")
            if time.monotonic() - last_notice >= NOTICE_INTERVAL_SECONDS:
                conn.send({"seq": None, "type": "notice", "code": "rate_limited"})
                last_notice = time.monotonic()
            continue
        text = message.get("text")
        if text is None:
            conn.send(rejected("invalid_message"))
            continue
        if len(text.encode()) > settings.ws_max_message_bytes:
            conn.stop(CLOSE_TOO_BIG, "message too big")
            return
        try:
            command = parse_client_message(text)
        except InvalidMessage:
            conn.send(rejected("invalid_message"))
            continue
        route(conn, command)


async def _close(websocket: WebSocket, code: int, reason: str) -> None:
    # The client may already have gone. Closing a socket that is gone is not an error here.
    with contextlib.suppress(RuntimeError):
        await websocket.close(code=code, reason=reason)
