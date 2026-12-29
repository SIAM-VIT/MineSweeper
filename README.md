# Backend

Server for a real-time, mathematical, territory expansion game played on hex grid, players answer questions to capture cells. The server is written in Python with FastAPI, stores data in PostgreSQL, and serves live play over WebSocket. The browser client is a separate project.

## Status

Deployed on Render at `https://yantra-1-1mf9.onrender.com`. Use `/health` for checks.

### Implemented

- **Game engine:** hex grid, capture and reinforcement rules, timing, attempt lifecycle, match end, deterministic replay.
- **Accounts:** registration and login with Argon2 password hashing and signed JWT tokens. Login and registration are rate-limited per IP address and per username.
- **Persistence:** PostgreSQL schema with Alembic migrations, a repository layer, and a batched event writer with retries.
- **Match runtime:** one task per match, snapshots, sequence numbers, recovery after restart. Matches that ended while the server was down are closed on restart. Attempts in progress at a crash are cancelled without cooldown.
- **Live gateway:** WebSocket handshake with origin check and authentication, message validation, per-connection rate limiting, bounded outbound queues, application-level latency measurement, and state restored on reconnect.
- **Lobby and REST endpoints:** seating players, listing matches, reading match information, and health.
- **Operations:** JSON logs, metrics at `/metrics` (token-protected), alerts for dropped writes, event-loop stalls and repeated match errors, eviction of finished matches from memory, export and import of finished matches as JSON Lines, and a keep-alive helper.
- **Tools:** a load driver (`scripts/load_test.py`) and a recovery drill (`scripts/recovery_drill.py`).

### Measured

Sandbox, not the target host):

- 96 players, one 60 s run: p95 attempt start 1.6 ms, p95 attempt result 2.0 ms, no disconnects, no failed players.
- Six-round soak, 96 players per round, 40 s per round: memory settled at about 130 MB from round 3. The task count stayed at 6, and the writer backlog cleared between rounds.
- Concurrency tests: 100 consecutive passing runs.
- Recovery drill: a hard kill during a match. After restart the match resumed with all six players and ended on time. Finished matches exported and imported into a new database, and a replayed match gave the same result as the live server.
- Dependency audit: no known vulnerabilities in the locked requirements.

Render free tier:

- Smoke test (6 players, 30 s): passed. p95 attempt start 101.3 ms, p95 attempt result 104.4 ms, no disconnects, no failed players. This run had only 3 samples per measure, so it confirms connectivity, not capacity.
- Full load run (96 players): failed with `502 Bad Gateway` on `/auth/login` during the first login burst. `/health` was still OK afterwards. The cause is not yet confirmed.

### Not yet done

- **Load test at event size on Render:** one 48-player run, with a pass/fail check, is planned. Results from the sandbox do not stand in for it.
- **Event-loop lag:** peaked at 593 ms in the last sandbox soak round, above the 200 ms alert threshold. The cause is not known.
- **Keep-alive, wake-from-idle and restart drill on the host.** Postponed until after the load test.
- **Browser rehearsal with real devices.** Needs the front-end client.
- **TypeScript export.** Waits for the front-end client.
- **Question generator:** a placeholder, with one template per tile. The real generator will be supplied later.

### Known limitations

- **No pause command.** A running match cannot be paused.
- **Login lockout:** 10 login attempts per minute per username. Anyone can lock out a known player for a minute. This has been accepted.
- **Rate-limit memory:** the rate limiter caps tracked keys at 10,000. A deliberate flood can still weaken rate limiting. This has been accepted.
- **Export files contain password hashes.** Treat an export file as the database itself. See `docs/DATA_AND_PRIVACY.md`.
- **Free-tier limits:** the database expires 30 days after creation, with a 14-day grace period before deletion. The service sleeps after 15 minutes without traffic and takes about a minute to wake. A restart wipes the local disk. See `docs/CAPACITY.md`.

## Documentation

| Document | Audience |
|---|---|
| `docs/RUNBOOK.md` | Operator: deploying, testing and running the event |
| `docs/CAPACITY.md` | Measured results, limits, and decision rules |
| `docs/CONFIGURATION.md` | Every `APP_` setting, its default, and event recommendations |
| `docs/ERRORS.md` | HTTP statuses, WebSocket close codes, and in-game rejection codes |
| `docs/CLIENT_INTEGRATION.md` | Front-end team: login, connection, messages, reconnects |
| `docs/LOCAL_DEVELOPMENT.md` | Developers: setup, migrations, running, checks |

## Requirements

- Python 3.12 or newer. The team's test runs used Python 3.14 on Windows.
- PostgreSQL 18, with the `asyncpg` driver.

## Setup

For local development, refer `docs/LOCAL_DEVELOPMENT.md`, section 4.

On Render, the start command is `uvicorn app.main:app --host 0.0.0.0 --port $PORT`. See `docs/RUNBOOK.md`.

The server reads its configuration from `.env` locally, and from the Render environment on the host. Every setting is listed in `docs/CONFIGURATION.md`.

## Tests

```bash
make check                  # lint, type check and tests
make format                 # auto-format and fix lint issues
```

Database tests need `APP_TEST_DATABASE_URL` in `.env`. The name must end in `_test`. Without it, those tests are skipped. 

Run `pytest -q -rs` to list each skip and its reason.

## API

| Method | Path | Purpose |
|---|---|---|
| POST | `/auth/register` | Create an account |
| POST | `/auth/login` | Obtain a signed token |
| GET | `/lobby` | List matches that are still filling. No token needed |
| POST | `/lobby/join` | Take the first free seat. The sixth join starts the match. Token needed |
| GET | `/matches/{id}` | Match status and players. Results only after the match ends. No token needed |
| GET | `/health` | Status, active match count and connected player count |
| GET | `/metrics` | Operational metrics. Needs the metrics token |
| WS | `/ws` | Live play. The first message must be `auth` |

Messages from the client: `auth`, `select_cell`, `submit_answer`, `cancel_attempt`, `pong`.

Messages from the server: `authenticated`, `snapshot`, `attempt_started`, `attempt_result`, `cooldown`, `cell_update`, `cells_revealed`, `player_eliminated`, `match_end`, `ping`, `rejected`, `notice`, `match_aborted`.

Game events carry a sequence number. If the client sees a gap, it reconnects to receive a fresh snapshot. The server does not replay missed events. See `docs/CLIENT_INTEGRATION.md`, section 6.

Full message formats and codes are in `docs/CLIENT_INTEGRATION.md` and `docs/ERRORS.md`.

## Layout

| Folder | Purpose |
|---|---|
| `app/engine` | Game rules. No web, database or framework imports |
| `app/runtime` | Match tasks, registry, lobby, snapshots |
| `app/gateway` | WebSocket protocol, connections, sessions, latency |
| `app/api` | HTTP and WebSocket routes |
| `app/security` | Passwords, tokens, rate limits, origin checks |
| `app/persistence` | Tables, repository, event writer |
| `app/ops` | Export, import and keep-alive |
| `app/core` | Settings, logging and metrics |
| `migrations` | Alembic migrations |
| `scripts` | Load driver and recovery drill |
| `tests` | Test suite |
| `docs` | Operator, client and reference documents |

## Failure states and recovery

Each failure below leaves the server in a known state. Recovery needs no manual database work.

| Failure | Behaviour | Recovery |
|---|---|---|
| Database unavailable during play | Matches keep running in memory. Writes are retried. A batch that still fails is dropped, and an alert is logged | Restore the database. Records in a dropped batch are not stored, so a later replay of that match can differ from the live state |
| Process killed mid-match | Stored commands are replayed on start. Up to about 200 ms of commands can be lost | Start the server again. Matches resume. Attempts in progress are cancelled without cooldown |
| Match ended while the server was down | Closed on start, when its stored end time has passed | None needed |
| Client flood | Excess messages are dropped. The client gets at most one notice per second | None needed |
| Slow client | Its outbound queue is bounded. The connection is closed when the queue is full | The client reconnects and receives a snapshot |
| Bad command | Rejected with a code. The match continues. Repeated internal errors in one match raise an alert | None needed |
| Match task failure | The match stops and players receive `match_aborted` | Start a new match. Results of the stopped match are not guaranteed |

Export and import restore finished matches into another database:

```bash
python -m app.ops export backup.jsonl       # finished matches only
python -m app.ops import backup.jsonl       # skips matches already stored
```

The recovery drill runs in three steps: `setup`, a hard kill and restart of the server, then `verify`. See the docstring in `scripts/recovery_drill.py`.

## Design notes

- Timestamps are wall-clock epoch milliseconds. Timers use absolute end times, so a restart does not reset them.
- The event log stores commands. State is rebuilt by replaying them through the engine.
- Each match has exactly six players. There are no late joiners.
- Credentials and secrets are read from the environment and never logged.
- Finished matches release their players at once and stay in memory for `APP_FINISHED_MATCH_RETENTION_SECONDS`.
- `/metrics` is served only when `APP_METRICS_TOKEN` is set (at least 32 characters). Otherwise it returns 404.
- Login and registration use the client IP address behind a trusted proxy (`APP_TRUSTED_PROXIES`). On Render this is `["*"]`.
