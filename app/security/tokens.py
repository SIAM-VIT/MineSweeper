"""Login tokens: HS256 JWTs with a subject and an expiry."""

from __future__ import annotations

import jwt

ALGORITHM = "HS256"


class TokenError(Exception):
    """The token is missing, expired, tampered with, or signed with another secret."""


def issue_token(user_id: str, secret: str, ttl_minutes: int, now_s: int) -> str:
    payload = {"sub": user_id, "iat": now_s, "exp": now_s + ttl_minutes * 60}
    return jwt.encode(payload, secret, algorithm=ALGORITHM)


def verify_token(token: str, secret: str) -> str:
    """Return the user id in the token, or raise TokenError."""
    try:
        payload = jwt.decode(
            token,
            secret,
            algorithms=[ALGORITHM],
            options={"require": ["sub", "iat", "exp"]},
        )
    except jwt.PyJWTError as exc:
        raise TokenError("invalid token") from exc
    return str(payload["sub"])
