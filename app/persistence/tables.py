"""Database tables, defined with SQLAlchemy Core. The Alembic migration creates the same shape."""

import sqlalchemy as sa

metadata = sa.MetaData()


def _created_at() -> sa.Column[object]:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )


users = sa.Table(
    "users",
    metadata,
    sa.Column("id", sa.Text, primary_key=True),
    sa.Column("username", sa.Text, nullable=False),
    sa.Column("username_key", sa.Text, nullable=False, unique=True),
    sa.Column("password_hash", sa.Text, nullable=False),
    _created_at(),
)

matches = sa.Table(
    "matches",
    metadata,
    sa.Column("id", sa.Text, primary_key=True),
    sa.Column("seed", sa.Text, nullable=False),
    sa.Column("grid_radius", sa.Integer, nullable=False),
    sa.Column("config", sa.JSON, nullable=False),
    sa.Column("started_at_ms", sa.BigInteger, nullable=False),
    sa.Column("status", sa.Text, nullable=False, server_default="running"),
    _created_at(),
)

match_players = sa.Table(
    "match_players",
    metadata,
    sa.Column(
        "match_id", sa.Text, sa.ForeignKey("matches.id", ondelete="CASCADE"), primary_key=True
    ),
    sa.Column("user_id", sa.Text, sa.ForeignKey("users.id"), primary_key=True),
    sa.Column("seat", sa.Integer, nullable=False),
    sa.UniqueConstraint("match_id", "seat"),
)

# Append-only log of commands, in sequence order. (match_id, seq) is the primary key, which
# is also the unique constraint required by the plan.
match_events = sa.Table(
    "match_events",
    metadata,
    sa.Column(
        "match_id", sa.Text, sa.ForeignKey("matches.id", ondelete="CASCADE"), primary_key=True
    ),
    sa.Column("seq", sa.Integer, primary_key=True),
    sa.Column("at_ms", sa.BigInteger, nullable=False),
    sa.Column("kind", sa.Text, nullable=False),
    sa.Column("user_id", sa.Text, nullable=False),
    sa.Column("args", sa.JSON, nullable=False),
)
