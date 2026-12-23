"""Shared test setup. Gives the settings a valid secret so tests never need a real one."""

import os

import pytest

from app.core.config import get_settings

TEST_SECRET = "test-only-secret-that-is-at-least-32-characters-long"


@pytest.fixture(autouse=True)
def _test_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_JWT_SECRET", TEST_SECRET)
    monkeypatch.setenv("APP_ENVIRONMENT", "test")
    get_settings.cache_clear()


os.environ.setdefault("APP_ENVIRONMENT", "test")
