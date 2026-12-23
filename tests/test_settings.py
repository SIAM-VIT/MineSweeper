import pytest
from pydantic import ValidationError

from app.core.config import Settings, get_settings


def test_secret_is_read_from_environment() -> None:
    assert get_settings().jwt_secret.get_secret_value().startswith("test-only-secret")


def test_secret_is_hidden_when_printed() -> None:
    assert "test-only-secret" not in repr(get_settings())


def test_missing_secret_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("APP_JWT_SECRET", raising=False)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)  # type: ignore[call-arg]


def test_short_secret_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_JWT_SECRET", "too-short")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)  # type: ignore[call-arg]
