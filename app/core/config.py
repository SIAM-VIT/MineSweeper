"""Settings, read from environment variables with the APP_ prefix.

Every tunable and every secret lives here. Nothing is hard-coded elsewhere.
Secrets have no default, so the server refuses to start without them.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

MIN_SECRET_LENGTH = 32
DEFAULT_DATABASE_URL = "postgresql+asyncpg://app:app@localhost:5432/app"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="APP_", env_file=".env", extra="ignore")

    environment: Literal["development", "test", "production"] = "development"

    # Infrastructure
    # Secret type: the password must not appear in logs, repr() or error messages.
    database_url: SecretStr = SecretStr(DEFAULT_DATABASE_URL)
    # Used only by the database tests. Must point at a database whose name ends in _test.
    test_database_url: SecretStr | None = None
    allowed_origins: list[str] = Field(default_factory=lambda: ["http://localhost:5173"])
    # Addresses of proxies in front of the app (JSON list). Their X-Forwarded-For header is
    # trusted. Use ["*"] only when every request reaches the app through the proxy.
    trusted_proxies: list[str] = Field(default_factory=list)
    log_level: str = "INFO"

    # Authentication (secret is required, no default)
    jwt_secret: SecretStr
    jwt_ttl_minutes: int = Field(default=60, ge=5, le=24 * 60)

    # Login and register limits: attempts per window, counted per IP address and per account
    auth_attempts_per_window: int = Field(default=10, ge=1)
    auth_window_seconds: int = Field(default=60, ge=1)

    # Event writer: batched, and it never blocks gameplay
    event_queue_max: int = Field(default=10_000, ge=1)
    event_batch_size: int = Field(default=200, ge=1)
    event_flush_interval_ms: int = Field(default=200, ge=10)
    event_write_retries: int = Field(default=3, ge=0)

    # WebSocket gateway: auth time limit, largest message, messages per second and ping interval
    ws_auth_timeout_seconds: float = Field(default=5.0, gt=0)
    ws_max_message_bytes: int = Field(default=4096, ge=256)
    ws_messages_per_second: int = Field(default=20, ge=1)
    ws_ping_interval_seconds: float = Field(default=2.0, gt=0)

    # Operations
    # /metrics is switched off unless this token is set. It must be at least 32 characters.
    metrics_token: SecretStr | None = None
    loop_lag_alert_ms: float = Field(default=200.0, gt=0)
    # Finished matches stay in memory this long for quick reads, then are read from the database
    finished_match_retention_seconds: float = Field(default=300.0, gt=0)
    # Length of each match in seconds. Unset uses the engine default. Used by load tests.
    match_duration_seconds: int | None = Field(default=None, ge=1)

    @field_validator("jwt_secret")
    @classmethod
    def _secret_is_long_enough(cls, value: SecretStr) -> SecretStr:
        if len(value.get_secret_value()) < MIN_SECRET_LENGTH:
            raise ValueError(f"APP_JWT_SECRET must be at least {MIN_SECRET_LENGTH} characters")
        return value

    @model_validator(mode="after")
    def _production_is_safe(self) -> Settings:
        if self.environment == "production":
            if self.database_url.get_secret_value() == DEFAULT_DATABASE_URL:
                raise ValueError("APP_DATABASE_URL must be set in production")
            if self.metrics_token is None:
                raise ValueError("APP_METRICS_TOKEN must be set in production")
        return self

    @field_validator("metrics_token")
    @classmethod
    def _metrics_token_is_long_enough(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and len(value.get_secret_value()) < MIN_SECRET_LENGTH:
            raise ValueError(f"APP_METRICS_TOKEN must be at least {MIN_SECRET_LENGTH} characters")
        return value


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # jwt_secret is supplied by the environment
