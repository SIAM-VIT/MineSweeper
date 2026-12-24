# Backend

Server for a real-time, multiplayer territory game played on a hex grid. Players answer math questions to capture cells. The server is written in Python with FastAPI, stores data in PostgreSQL, and serves live play over WebSocket. The browser client is a separate project.

## Status

Work in progress, deployment pending.

Implemented:

- Game engine: hex grid, capture and reinforcement rules, timing, attempt lifecycle, match end, deterministic replay.
- Accounts: registration and login with Argon2 password hashing and signed JWT tokens. Login and registration are rate-limited.
- Persistence: PostgreSQL schema with Alembic migrations, a repository layer, and a batched event writer.
- Match runtime: one task per match, snapshots, sequence numbers, recovery after restart. Every attempt in progress at a crash is cancelled.
- Live gateway: WebSocket handshake with origin check and authentication, message validation, per-connection rate limiting, bounded outbound queues, application-level latency measurement, and reconnect with state restored.
- Lobby and REST endpoints for seating players, listing matches, reading match information and health.

To be done:

- The question generator is a placeholder with one template per tile. The real generator will be supplied later.
- An end-to-end run of a scripted client against the real server, registry and database. The current reconnect scenario runs against an in-memory registry.
- Metrics and operational logging.
- Load testing toward about 100 concurrent players.
- Deployment.

## Requirements

- Python 3.12 or newer
- PostgreSQL (tested on version 18)

## Setup

```bash
make setup                  # creates .venv and installs dependencies
cp .env.example .env        # then set APP_JWT_SECRET and the database URLs
```

On Windows, create the environment manually:

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -e ".[dev]"
```

Create the databases and apply migrations:

```bash
alembic upgrade head
```

## Running

```bash
uvicorn app.main:app --reload
```

The server reads its configuration from `.env`. All settings are listed in `.env.example`.

## Tests

```bash
make check                  # lint, type check and tests
make format                 # auto-format and fix lint issues
```

Database tests need `APP_TEST_DATABASE_URL` in `.env`. The name must end in `_test`. Without it, those tests are skipped.

## API

| Method | Path | Purpose |
|---|---|---|
| POST | `/auth/register` | Create an account |
| POST | `/auth/login` | Obtain a signed token |
| GET | `/lobby` | List matches that are still filling |
| POST | `/lobby/join` | Take the first free seat. The sixth join starts the match |
| GET | `/matches/{id}` | Match status and players. Results only after the match ends |
| GET | `/health` | Status, active match count and connected player count |
| WS | `/ws` | Live play. The first message must be `auth` |

Live messages from the client: `auth`, `select_cell`, `submit_answer`, `cancel_attempt`, `pong`. The server sends `snapshot`, `attempt_started`, `attempt_result`, `cooldown`, `cell_update`, `cells_revealed`, roster events, `match_end`, and `ping`. Broadcast events carry a sequence number. A gap makes the client request a fresh snapshot.

## Layout

| Folder | Purpose |
|---|---|
| `app/engine` | Game rules. No web, database or framework imports |
| `app/runtime` | Match tasks, registry, lobby, snapshots |
| `app/gateway` | WebSocket protocol, connections, sessions, latency |
| `app/api` | HTTP and WebSocket routes |
| `app/security` | Passwords, tokens, rate limits, origin checks |
| `app/persistence` | Tables, repository, event writer |
| `app/core` | Settings and logging |
| `migrations` | Alembic migrations |
| `tests` | Test suite |



