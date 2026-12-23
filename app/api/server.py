"""Builds the FastAPI application: database engine, login limits and browser origin rules."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.ext.asyncio import create_async_engine

from app.api import auth
from app.core.config import Settings, get_settings
from app.security.rate_limit import RateLimiter

ALLOWED_METHODS = ["GET", "POST"]
ALLOWED_HEADERS = ["Authorization", "Content-Type"]


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        yield
        await app.state.engine.dispose()

    app = FastAPI(title="Game server", lifespan=lifespan)
    app.state.settings = settings
    app.state.engine = create_async_engine(settings.database_url.get_secret_value())
    app.state.ip_limiter = RateLimiter(
        settings.auth_attempts_per_window, settings.auth_window_seconds
    )
    app.state.account_limiter = RateLimiter(
        settings.auth_attempts_per_window, settings.auth_window_seconds
    )
    # Browsers may call the API only from the listed front-end origins.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.allowed_origins,
        allow_methods=ALLOWED_METHODS,
        allow_headers=ALLOWED_HEADERS,
        allow_credentials=False,
    )
    app.include_router(auth.router)
    return app