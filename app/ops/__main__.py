"""Command line tools.

python -m app.ops export backup.jsonl
python -m app.ops import backup.jsonl
python -m app.ops keep-alive https://example.com/health --interval-minutes 10
"""

from __future__ import annotations

import argparse
import asyncio
import logging
from pathlib import Path

from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import get_settings
from app.ops.export import export_finished, import_file
from app.ops.health_check import keep_alive


async def _database(command: str, path: Path) -> str:
    engine = create_async_engine(get_settings().database_url.get_secret_value())
    try:
        if command == "export":
            count = await export_finished(engine, path)
            return f"exported {count} matches to {path}"
        summary = await import_file(engine, path)
        return (
            f"restored {summary.matches_restored} matches, skipped {summary.matches_skipped}, "
            f"created {summary.users_created} users"
        )
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.ops")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("export", "import"):
        sub = commands.add_parser(name)
        sub.add_argument("path", type=Path)
    alive = commands.add_parser("keep-alive")
    alive.add_argument("url")
    alive.add_argument("--interval-minutes", type=float, default=10.0)
    args = parser.parse_args(argv)

    if args.command == "keep-alive":
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
        keep_alive(args.url, args.interval_minutes * 60)
        return 0
    print(asyncio.run(_database(args.command, args.path)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
