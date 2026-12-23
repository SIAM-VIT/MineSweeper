"""The engine must stay pure: no web, database or framework imports."""

import ast
from pathlib import Path

FORBIDDEN_PREFIXES = (
    "fastapi",
    "starlette",
    "uvicorn",
    "sqlalchemy",
    "asyncpg",
    "alembic",
    "pydantic",
    "jwt",
    "argon2",
    "app.api",
    "app.persistence",
    "app.runtime",
    "app.core",
)

ENGINE_DIR = Path(__file__).resolve().parent.parent / "app" / "engine"


def _imported_modules(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            modules.add(node.module)
    return modules


def test_engine_has_no_forbidden_imports() -> None:
    offenders: list[str] = []
    for path in ENGINE_DIR.rglob("*.py"):
        for module in _imported_modules(path):
            if module.startswith(FORBIDDEN_PREFIXES):
                offenders.append(f"{path.name}: {module}")
    assert offenders == []
