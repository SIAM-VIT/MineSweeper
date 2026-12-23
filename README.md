# Backend

Python game server for a real-time territory game: FastAPI, PostgreSQL, WebSocket live play.

## Setup (one command)

```bash
make setup      # creates .venv and installs everything
cp .env.example .env   # then set APP_JWT_SECRET
```

## Checks

```bash
make check      # lint, type check and tests
make format     # auto-format and fix lint issues
```

## Layout

| Folder | Purpose |
|---|---|
| `app/engine` | Pure game rules. No web, database or framework imports |
| `app/core` | Settings and logging |
| `tests` | Test suite |
