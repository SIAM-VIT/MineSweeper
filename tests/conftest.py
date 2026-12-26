"""Shared test setup. Gives the settings a valid secret so tests never need a real one."""

import asyncio
import os
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.engine.url import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import get_settings

TEST_SECRET = "test-only-secret-that-is-at-least-32-characters-long"


@pytest.fixture(autouse=True)
def _test_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_JWT_SECRET", TEST_SECRET)
    monkeypatch.setenv("APP_ENVIRONMENT", "test")
    get_settings.cache_clear()


os.environ.setdefault("APP_ENVIRONMENT", "test")


# ----- database fixtures -------------------------------------------------------------
# The database tests need APP_TEST_DATABASE_URL. They skip when it is not set.
# The name of that database must end in "_test", because the fixtures drop and recreate
# the public schema. This stops the tests from wiping a real database by mistake.

DB_ENV_VAR = "APP_TEST_DATABASE_URL"
BACKEND_ROOT = Path(__file__).resolve().parent.parent


def _test_database_url() -> str:
    secret = get_settings().test_database_url
    if secret is None:
        pytest.skip(f"set {DB_ENV_VAR} to run database tests")
    url = secret.get_secret_value()
    name = make_url(url).database or ""
    if not name.endswith("_test"):
        pytest.fail(f"{DB_ENV_VAR} must point at a database whose name ends in _test")
    return url


async def _reset_schema(url: str) -> None:
    engine = create_async_engine(url, poolclass=NullPool)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
    await engine.dispose()


def _alembic_config(url: str) -> Config:
    cfg = Config(str(BACKEND_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url)
    return cfg


@pytest.fixture
def empty_db_url() -> str:
    url = _test_database_url()
    asyncio.run(_reset_schema(url))
    return url


@pytest.fixture
def db_url(empty_db_url: str) -> str:
    """A test database with every migration applied."""
    command.upgrade(_alembic_config(empty_db_url), "head")
    return empty_db_url


@pytest_asyncio.fixture
async def engine(db_url: str) -> AsyncIterator[AsyncEngine]:
    eng = create_async_engine(db_url, poolclass=NullPool)
    yield eng
    await eng.dispose()
