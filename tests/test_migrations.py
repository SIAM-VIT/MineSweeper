"""Stage 2.1: migrations apply to an empty database, match the models, and roll back."""

import asyncio

import sqlalchemy as sa
from alembic import command
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.persistence.tables import metadata
from tests.conftest import _alembic_config

TABLES = {"users", "matches", "match_players", "match_events"}


async def _schema(url: str) -> dict[str, set[str]]:
    """Table name -> column names, for every table in the public schema."""
    engine = create_async_engine(url, poolclass=NullPool)
    async with engine.connect() as conn:
        result = await conn.run_sync(_inspect)
    await engine.dispose()
    return result


def _inspect(sync_conn: sa.Connection) -> dict[str, set[str]]:
    inspector = sa.inspect(sync_conn)
    return {
        name: {col["name"] for col in inspector.get_columns(name)}
        for name in inspector.get_table_names()
    }


def test_migrations_apply_to_an_empty_database_and_match_the_models(empty_db_url: str) -> None:
    command.upgrade(_alembic_config(empty_db_url), "head")
    schema = asyncio.run(_schema(empty_db_url))
    assert set(schema) >= TABLES
    for table in metadata.sorted_tables:
        assert {c.name for c in table.columns} == schema[table.name], table.name


def test_migrations_roll_back_cleanly(empty_db_url: str) -> None:
    cfg = _alembic_config(empty_db_url)
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "base")
    assert not (TABLES & set(asyncio.run(_schema(empty_db_url))))
    command.upgrade(cfg, "head")  # and up again
    assert set(asyncio.run(_schema(empty_db_url))) >= TABLES