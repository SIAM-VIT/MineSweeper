"""Builds the FastAPI application: database, match registry, lobby and browser origin rules."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.ext.asyncio import create_async_engine

from app.api import auth, gateway, rest
from app.core.config import Settings, get_settings
from app.core.metrics import Metrics, monitor_event_loop, resident_memory_bytes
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


def _register_gauges(
    metrics: Metrics,
    writer: EventWriter[EventRecord],
    registry: MatchRegistry,
    connections: set[Connection],
) -> None:
    metrics.gauge("writer_queue_depth", writer.pending)
    metrics.gauge("writer_failed_batches", lambda: writer.failed_batches)
    metrics.gauge("writer_failed_records", lambda: writer.failed_records)
    metrics.gauge("writer_refused_records", lambda: writer.refused)
    metrics.gauge("connected_players", lambda: len(connections))
    metrics.gauge("active_matches", registry.active_count)
    metrics.gauge("loaded_matches", registry.loaded_count)
    metrics.gauge(
        "outbound_queue_depth_max", lambda: max((c.queued() for c in connections), default=0)
    )
    metrics.gauge("event_loop_lag_ms", lambda: metrics.lag_ms)
    metrics.gauge("event_loop_lag_max_ms", lambda: metrics.lag_max_ms)
    metrics.gauge("asyncio_tasks", lambda: len(asyncio.all_tasks()))
    metrics.gauge("process_resident_bytes", resident_memory_bytes)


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
    metrics = Metrics()
    connections: set[Connection] = set()
    if registry is None:
        rules = RulesConfig()
        if settings.match_duration_seconds is not None:
            rules = RulesConfig(match_duration_ms=settings.match_duration_seconds * 1000)
        registry = MatchRegistry(engine, writer, WallClock(), rules, metrics=metrics)
    lobby = Lobby(registry.create, registry.match_for_user)
    _register_gauges(metrics, writer, registry, connections)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        writer.start()
        if restore_matches:
            await registry.restore_running()
        background = [
            asyncio.create_task(monitor_event_loop(metrics, settings.loop_lag_alert_ms)),
            asyncio.create_task(registry.evict_loop(settings.finished_match_retention_seconds)),
        ]
        yield
        for task in background:
            task.cancel()
        await asyncio.gather(*background, return_exceptions=True)
        await writer.stop()
        await engine.dispose()

    app = FastAPI(title="Game server", lifespan=lifespan)
    app.state.settings = settings
    app.state.engine = engine
    app.state.registry = registry
    app.state.lobby = lobby
    app.state.connections = connections
    app.state.metrics = metrics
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
