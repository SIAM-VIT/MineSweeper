"""The address a request is counted against.

Behind a proxy every request arrives from the proxy's address, so the peer address alone would
put all users in one rate-limit bucket. The X-Forwarded-For header is used only when the peer
is a trusted proxy. The header is read from the right, skipping trusted proxies, so a client
cannot choose the address it is counted under by sending its own header.
"""

from __future__ import annotations

from collections.abc import Iterable

from fastapi import Request

TRUST_ANY = "*"


def resolve_client_ip(peer: str, forwarded_for: str | None, trusted: Iterable[str]) -> str:
    trusted_set = frozenset(trusted)
    if not trusted_set:
        return peer
    if TRUST_ANY not in trusted_set and peer not in trusted_set:
        return peer
    if not forwarded_for:
        return peer
    hops = [h.strip() for h in forwarded_for.split(",") if h.strip()]
    for hop in reversed(hops):
        if TRUST_ANY in trusted_set or hop not in trusted_set:
            return hop
    return peer


def client_ip(request: Request) -> str:
    peer = request.client.host if request.client else "unknown"
    trusted: list[str] = request.app.state.settings.trusted_proxies
    return resolve_client_ip(peer, request.headers.get("x-forwarded-for"), trusted)
