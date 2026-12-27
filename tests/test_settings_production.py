import pytest
from pydantic import ValidationError

from app.core.config import DEFAULT_DATABASE_URL, Settings

SECRET = "x" * 40
TOKEN = "t" * 40


def _settings(**overrides: object) -> Settings:
    values: dict[str, object] = {"jwt_secret": SECRET, "_env_file": None, **overrides}
    return Settings(**values)  # type: ignore[arg-type]


def test_development_accepts_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("APP_ENVIRONMENT", raising=False)
    assert _settings().environment == "development"


def test_production_refuses_the_default_database_url() -> None:
    with pytest.raises(ValidationError, match="APP_DATABASE_URL"):
        _settings(environment="production", metrics_token=TOKEN)


def test_production_refuses_missing_metrics_token() -> None:
    with pytest.raises(ValidationError, match="APP_METRICS_TOKEN"):
        _settings(
            environment="production",
            database_url="postgresql+asyncpg://u:p@db.example/app",
        )


def test_production_accepts_explicit_settings() -> None:
    settings = _settings(
        environment="production",
        database_url="postgresql+asyncpg://u:p@db.example/app",
        metrics_token=TOKEN,
    )
    assert settings.environment == "production"
    assert DEFAULT_DATABASE_URL.endswith("/app")


def test_trusted_proxies_read_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_TRUSTED_PROXIES", '["*"]')
    assert _settings().trusted_proxies == ["*"]
