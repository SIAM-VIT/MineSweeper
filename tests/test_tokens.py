import time

import jwt
import pytest

from app.security.tokens import TokenError, issue_token, verify_token

SECRET = "x" * 32


def test_valid_token_returns_user_id() -> None:
    token = issue_token("user-1", SECRET, ttl_minutes=5, now_s=int(time.time()))
    assert verify_token(token, SECRET) == "user-1"


def test_expired_token_is_rejected() -> None:
    old = int(time.time()) - 3_600
    token = issue_token("user-1", SECRET, ttl_minutes=5, now_s=old)
    with pytest.raises(TokenError):
        verify_token(token, SECRET)


def test_tampered_token_is_rejected() -> None:
    token = issue_token("user-1", SECRET, ttl_minutes=5, now_s=int(time.time()))
    header, payload, signature = token.split(".")
    forged = jwt.api_jws.base64url_encode(b'{"sub":"admin","iat":1,"exp":9999999999}').decode()
    with pytest.raises(TokenError):
        verify_token(f"{header}.{forged}.{signature}", SECRET)


def test_token_from_another_secret_is_rejected() -> None:
    token = issue_token("user-1", "y" * 32, ttl_minutes=5, now_s=int(time.time()))
    with pytest.raises(TokenError):
        verify_token(token, SECRET)


def test_unsigned_token_is_rejected() -> None:
    token = jwt.encode({"sub": "user-1", "iat": 1, "exp": 9999999999}, key="", algorithm="none")
    with pytest.raises(TokenError):
        verify_token(token, SECRET)


def test_token_without_expiry_is_rejected() -> None:
    token = jwt.encode({"sub": "user-1", "iat": 1}, SECRET, algorithm="HS256")
    with pytest.raises(TokenError):
        verify_token(token, SECRET)
