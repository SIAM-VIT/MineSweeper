# Runbook

Operating guide for the game server, written for operators.

## 0. Database and free-plan limits

Applies to Render's free web service and database ([Render docs](https://render.com/docs/free)).

| Limit | Detail |
| --- | --- |
| Database lifetime | Expires 30 days after creation and becomes inaccessible. **Deleted with all data** if not upgraded within the following 14 days |
| Database count and size | One free database per workspace, 1 GB |
| Backups | None. The export in section 7 is the only backup |
| Web service | Spins down after 15 minutes without traffic (about 1 minute to wake) and may restart at any time |
| Disk | Wiped on every restart. The server stores nothing locally |
| Shell and one-off jobs | Unavailable. Run all database tasks from a local machine |

Create the database close to the event, so that both rehearsal and event fall within the 30 days.

## 1. Architecture

- One FastAPI web service and one PostgreSQL database.
- Matches are held in memory. Every command is also written to PostgreSQL.
- Matches are recovered from PostgreSQL after a restart.

## 2. Configuration

Settings are environment variables prefixed `APP_`, set in the host dashboard. **Never commit them.** Full list: `.env.example`.

| Variable | Required | Notes |
| --- | --- | --- |
| `APP_ENVIRONMENT` | Yes | `production`. Startup fails if the database URL is the default or the metrics token is missing |
| `APP_DATABASE_URL` | Yes | Web service: **internal** address. Local machine: **external** address |
| `APP_JWT_SECRET` | Yes | Minimum 32 characters. Changing it logs out all users |
| `APP_METRICS_TOKEN` | Production | Minimum 32 characters. Without it, `/metrics` returns 404 |
| `APP_ALLOWED_ORIGINS` | Yes | JSON list of front-end origins |
| `APP_TRUSTED_PROXIES` | On Render | `["*"]`. Required for per-user login limits behind the proxy |

## 3. Deploy

1. In Render, create the free PostgreSQL database (see section 0) and free web service in the same region.
2. Set the start command. Do not add `--reload`.

   ```
   uvicorn app.main:app --host 0.0.0.0 --port $PORT
   ```

3. On a local machine, set `APP_DATABASE_URL` to the **external** address, change the scheme from `postgresql://` to `postgresql+asyncpg://`, and run migrations:

   ```
   alembic upgrade head
   ```

   External connections may require SSL. **(confirm at deploy)**
4. Deploy the web service from the release tag (section 11), with auto-deploy off (section 12).
5. Verify that `GET /health` returns status OK.

Deploying during live matches restarts them.

## 4. Monitoring

- `GET /health`: status, active matches, connected players.
- `GET /metrics` with `Authorization: Bearer <APP_METRICS_TOKEN>`: operational counters.

| Metric | Meaning |
| --- | --- |
| `event_loop_lag_ms`, `event_loop_lag_max_ms` | Alert above 200 ms |
| `writer_queue_depth` | Pending writes |
| `writer_failed_batches`, `writer_failed_records` | Writes that could not be stored |
| `writer_refused_records` | Actions refused because the write queue was full |

To prevent spin-down, ping `/health` every 10 minutes from another machine or an external uptime monitor. **(confirm at deploy)**

```
python -m app.ops keep-alive https://<your-host>/health --interval-minutes 10
```

## 5. Restarts

Restarts are safe for match state, with these effects:

- Matches resume from stored commands.
- In-progress attempts are cancelled without cooldown.
- Matches that ended during downtime are closed on startup.
- A hard kill can lose up to about 200 ms of the newest commands.

After a restart, check `/health` and confirm the active match count.

## 6. Database failures

- **Database unavailable:** matches continue in memory and writes are retried. No manual step is needed on recovery.
- **Retries exhausted:** the batch is dropped and an alert is logged. A later replay of the match may differ from the live state.
- **Write queue full:** new actions are refused with `server_busy` and can be retried. If this repeats, check `writer_queue_depth` and `writer_refused_records`.

## 7. Backup and restore

Exports cover **finished matches** only.

```
python -m app.ops export backup.jsonl
python -m app.ops import backup.jsonl   # skips matches already stored
```

Run from a local machine with `APP_DATABASE_URL` set to the external address, never on the server.

The database owner exports:

- after every event session, before the database is shut down;
- before any upgrade, redeploy or expiry date in section 0;
- daily, for multi-day events.
