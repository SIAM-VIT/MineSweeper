# Backend

Server for a real-time, multiplayer, mathematical territory expansion game played on a hex grid. Players answer questions to capture cells. The server is written in Python with FastAPI, stores data in PostgreSQL, and serves live play over WebSocket. The browser client is a separate project.

## Status

Implemented:

- Game engine: hex grid, capture and reinforcement rules, timing, attempt lifecycle, match end, deterministic replay.
- Accounts: registration and login with Argon2 password hashing and signed JWT tokens. Login and registration are rate-limited.
- Persistence: PostgreSQL schema with Alembic migrations, a repository layer, and a batched event writer with retries.
- Match runtime: one task per match, snapshots, sequence numbers, recovery after restart. Matches that ended while the server was down are closed on restart. Every attempt in progress at a crash is cancelled.
- Live gateway: WebSocket handshake with origin check and authentication, message validation, per-connection rate limiting, bounded outbound queues, application-level latency measurement, and reconnect with state restored.
- Lobby and REST endpoints for seating players, listing matches, reading match information and health.
- Operations: JSON logs, in-process metrics at `/metrics` (token-protected), alerts for dropped writes, event-loop stalls and repeated match errors, finished-match eviction, export and import of finished matches as JSON Lines, and a keep-alive helper.
- Load and soak driver (`scripts/load_test.py`) and a recovery drill (`scripts/recovery_drill.py`).

Measured while development:

- 96 players, one 60 s run: p95 attempt start 1.6 ms, p95 attempt result 2.0 ms, no disconnects, no failed players.
- Six-round soak, 96 players per round, 40 s per round: memory settled at about 130 MB from round 3 and stayed there. The task count stayed at 6. Loaded matches stayed bounded and finished matches were evicted. The writer backlog cleared between rounds.
- Concurrency tests: 100 consecutive passing runs.
- Recovery drill: a hard kill during a match. After restart the match resumed with all six players and ended on time. Finished matches exported and imported into a new database; a replayed match gave the same result as the live server.
- Dependency audit: no known vulnerabilities in the locked requirements.

Not yet done:

- Load and soak runs on the free-tier host. Results from the sandbox do not stand in for them.
- Event-loop lag peaked at 593 ms in the last soak round, above the 200 ms alert threshold. The cause is not yet known. The sandbox may be the cause, but this needs checking on the host.
- Uptime for a full day with no players, and the scheduled keep-alive job on the host.
- Deployment and a rehearsed full match.
- The question generator is a placeholder with one template per tile. The real generator will be supplied later.

## Requirements

- Python 3.12 or newer
- PostgreSQL (tested with version 18)

## Setup

```bash
make setup                  # creates .venv and installs dependencies
cp .env.example .env        # then set APP_JWT_SECRET and the database URLs
```

On Windows without `make`, create the environment manually:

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

## Failure states and recovery

Each failure below leaves the server in a known state. The recovery needs no manual database work.

| Failure | Behaviour | Recovery |
|---|---|---|
| Database unavailable during play | Matches keep running in memory. Writes are retried. A batch that still fails is dropped, and an alert is logged | Restore the database. Records in a dropped batch are not stored, so a later replay of that match can differ from the live state |
| Process killed mid-match | Stored commands are replayed on start. Up to about 200 ms of commands can be lost | Start the server again. Matches resume. Attempts in progress are cancelled without cooldown |
| Match ended while the server was down | Closed on start, when its stored end time has passed | None needed |
| Client flood | Excess messages are dropped. The client gets at most one notice per second | None needed |
| Slow client | Its outbound queue is bounded. The connection is closed when the queue is full | The client reconnects and receives a snapshot |
| Bad command | Rejected with a code. The match continues. Repeated internal errors in one match raise an alert | None needed |
| Match task failure | The match is marked `aborted` and players are told | Results are kept for the retention period |

The export and import tools support restoring matches to another database:

```bash
python -m app.ops export backup.jsonl       # finished matches only
python -m app.ops import backup.jsonl       # skips matches already stored
```

The recovery drill is run in three steps: `setup`, a hard kill and restart of the server, then `verify`. See the docstring in `scripts/recovery_drill.py`.
