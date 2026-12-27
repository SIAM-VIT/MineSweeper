"""Register and login endpoints.

Login gives the same answer for an unknown username and a wrong password, so the response does
not reveal which usernames exist. Passwords are never returned or logged.
"""

import asyncio
import time
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncEngine

from app.persistence.repository import DuplicateUsername, create_user, get_user_by_username
from app.security.client_ip import client_ip
from app.security.credentials import (
    CredentialError,
    hash_password,
    validate_password,
    validate_username,
    verify_password,
)
from app.security.rate_limit import RateLimiter
from app.security.tokens import issue_token

router = APIRouter(prefix="/auth", tags=["auth"])

# Used when the username does not exist, so an unknown name takes as long to reject as a
# wrong password does.
_DUMMY_HASH = hash_password("dummy-password-for-timing")
_BAD_LOGIN = "invalid username or password"


class Credentials(BaseModel):
    username: str
    password: str


class RegisteredUser(BaseModel):
    id: str
    username: str


class Token(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int


def _engine(request: Request) -> AsyncEngine:
    engine: AsyncEngine = request.app.state.engine
    return engine


def _over_limit(request: Request, username: str) -> bool:
    """Count this attempt against its IP address and its account. True means refuse."""
    ip = client_ip(request)
    ip_limiter: RateLimiter = request.app.state.ip_limiter
    account_limiter: RateLimiter = request.app.state.account_limiter
    ip_ok = ip_limiter.allow(ip)
    account_ok = account_limiter.allow(username.lower())
    return not (ip_ok and account_ok)


@router.post("/register", status_code=201, response_model=RegisteredUser)
async def register(body: Credentials, request: Request) -> RegisteredUser:
    if _over_limit(request, body.username):
        raise HTTPException(status_code=429, detail="too many attempts, try again later")
    try:
        validate_username(body.username)
        validate_password(body.password)
    except CredentialError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    user_id = uuid4().hex
    # Hashing takes tens of milliseconds of CPU. Run it in a worker thread so the event loop
    # keeps serving matches meanwhile.
    password_hash = await asyncio.to_thread(hash_password, body.password)
    async with _engine(request).begin() as conn:
        try:
            await create_user(conn, user_id, body.username, password_hash)
        except DuplicateUsername as exc:
            raise HTTPException(status_code=409, detail="username already taken") from exc
    return RegisteredUser(id=user_id, username=body.username)


@router.post("/login", response_model=Token)
async def login(body: Credentials, request: Request) -> Token:
    if _over_limit(request, body.username):
        raise HTTPException(status_code=429, detail="too many attempts, try again later")

    async with _engine(request).connect() as conn:
        user = await get_user_by_username(conn, body.username)
    if user is None:
        await asyncio.to_thread(verify_password, _DUMMY_HASH, body.password)
        raise HTTPException(status_code=401, detail=_BAD_LOGIN)
    if not await asyncio.to_thread(verify_password, user.password_hash, body.password):
        raise HTTPException(status_code=401, detail=_BAD_LOGIN)

    settings = request.app.state.settings
    token = issue_token(
        user.id,
        settings.jwt_secret.get_secret_value(),
        settings.jwt_ttl_minutes,
        int(time.time()),
    )
    return Token(access_token=token, expires_in=settings.jwt_ttl_minutes * 60)
