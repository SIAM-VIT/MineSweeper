"""Builds the FastAPI application: database, match registry, lobby and browser origin rules."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.ext.asyncio import create_async_engine

from app.api import auth, gateway, rest
from app.core.config import Settings, get_settings
from app.engine.rules import RulesConfig
from app.gateway.connection import Connection
from app.persistence.event_writer import EventWriter
from app.persistence.repository import EventRecord, make_event_sink
from app.runtime.clock import WallClock
from app.runtime.lobby import Lobby
from app.runtime.registry import MatchRegistry
from app.security.rate_limit import RateLimiter

ALLOWED_METHODS = ["GET", "POST"]
ALLOWED_HEADERS = ["Authorization", "Content-Type"]


def create_app(
    settings: Settings | None = None,
    *,
    registry: MatchRegistry | None = None,
    restore_matches: bool = True,
) -> FastAPI:
    """Build the app. Tests may pass their own registry. restore_matches=False skips recovery."""
    settings = settings or get_settings()
    engine = create_async_engine(settings.database_url.get_secret_value())
    writer: EventWriter[EventRecord] = EventWriter(
        make_event_sink(engine),
        max_queue=settings.event_queue_max,
        batch_size=settings.event_batch_size,
        flush_interval_s=settings.event_flush_interval_ms / 1000,
        max_retries=settings.event_write_retries,
    )
    if registry is None:
        registry = MatchRegistry(engine, writer, WallClock(), RulesConfig())
    lobby = Lobby(registry.create, registry.match_for_user)
    connections: set[Connection] = set()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        writer.start()
        if restore_matches:
            await registry.restore_running()
        yield
        await writer.stop()
        await engine.dispose()

    app = FastAPI(title="Game server", lifespan=lifespan)
    app.state.settings = settings
    app.state.engine = engine
    app.state.registry = registry
    app.state.lobby = lobby
    app.state.connections = connections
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
    app.include_router(gateway.router)
    app.include_router(rest.router)
    return app