# Configuration reference

Every setting is an environment variable with the prefix `APP_`. The table lists each one, its default, and whether to change it for the event. The source is `app/core/config.py`. The commented template is `.env.example`. On Render, set variables in the service's **Environment** tab.

---

## 1. Required settings

| Variable | Default | Allowed values | Purpose | Event |
| --- | --- | --- | --- | --- |
| `APP_JWT_SECRET` | none | At least 32 characters | Signs login tokens. The server does not start without it | Keep. Changing it logs everyone out |
| `APP_ENVIRONMENT` | `development` | `development`, `test`, `production` | In `production`, the server refuses to start if `APP_DATABASE_URL` is the default, or if `APP_METRICS_TOKEN` is not set | Set to `production` on Render |
| `APP_DATABASE_URL` | `postgresql+asyncpg://app:app@localhost:5432/app` | PostgreSQL URL with the `asyncpg` driver | Where matches and accounts are stored | On Render, the internal address. Never the local default |

---

## 2. Infrastructure

| Variable | Default | Allowed values | Purpose | Event |
| --- | --- | --- | --- | --- |
| `APP_TEST_DATABASE_URL` | not set | URL whose database name ends in `_test` | Used by the database tests. They are skipped when it is not set | Not used on Render |
| `APP_ALLOWED_ORIGINS` | `["http://localhost:5173"]` | JSON list of origins | Browsers from other origins cannot open WebSocket connections or call the API | Set to the front end's exact address, for example `["https://<front-end-host>"]`. Add `http://localhost:5173` only for testing |
| `APP_TRUSTED_PROXIES` | `[]` | JSON list of addresses, or `["*"]` | Proxies whose `X-Forwarded-For` header is trusted when counting login attempts per user | `["*"]` on Render. Trust is correct only because all traffic reaches the service through Render's proxy |
| `APP_LOG_LEVEL` | `INFO` | Standard log level name | Log detail | Keep `INFO` |

---

## 3. Login and tokens

| Variable | Default | Allowed values | Purpose | Event |
| --- | --- | --- | --- | --- |
| `APP_JWT_TTL_MINUTES` | `60` | 5 to 1440 | How long a login token stays valid | Keep. Players who are logged in for longer than this must log in again |
| `APP_AUTH_ATTEMPTS_PER_WINDOW` | `10` | 1 or more | Login and register attempts allowed per window, per IP address and per username | See section 5. Usually raise for the event |
| `APP_AUTH_WINDOW_SECONDS` | `60` | 1 or more | Length of the window for the setting above | Keep |

---

## 4. Match engine and gateway

| Variable | Default | Allowed values | Purpose | Event |
| --- | --- | --- | --- | --- |
| `APP_MATCH_DURATION_SECONDS` | not set (engine default 600 s) | 1 or more | Length of each match | Set only if the event schedule needs a different length. Test the change first |
| `APP_WS_AUTH_TIMEOUT_SECONDS` | `5.0` | More than 0 | Time allowed between connecting and sending the `auth` message | Keep |
| `APP_WS_MAX_MESSAGE_BYTES` | `4096` | 256 or more | Largest accepted WebSocket message. Larger messages close the connection with code 1009 | Keep |
| `APP_WS_MESSAGES_PER_SECOND` | `20` | 1 or more | Messages accepted per connection per second. Excess is dropped | Keep |
| `APP_WS_PING_INTERVAL_SECONDS` | `2.0` | More than 0 | How often the server sends `ping` | Keep |

---

## 5. Event writer and memory

| Variable | Default | Allowed values | Purpose | Event |
| --- | --- | --- | --- | --- |
| `APP_EVENT_QUEUE_MAX` | `10000` | 1 or more | Records waiting to be written. When full, new actions are refused with `server_busy` | Keep |
| `APP_EVENT_BATCH_SIZE` | `200` | 1 or more | Records written per database batch | Keep |
| `APP_EVENT_FLUSH_INTERVAL_MS` | `200` | 10 or more | How often the writer flushes | Keep |
| `APP_EVENT_WRITE_RETRIES` | `3` | 0 or more | Retries for a failed batch | Keep |
| `APP_FINISHED_MATCH_RETENTION_SECONDS` | `300` | More than 0 | How long a finished match stays in memory before it is read from the database | Keep |

---

## 6. Operations

| Variable | Default | Allowed values | Purpose | Event |
| --- | --- | --- | --- | --- |
| `APP_METRICS_TOKEN` | not set | At least 32 characters | Enables `/metrics`. Without it, `/metrics` returns 404 | Required on Render. Keep it secret |
| `APP_LOOP_LAG_ALERT_MS` | `200.0` | More than 0 | Event-loop lag above which an alert is logged | Keep |

---

## 7. Event recommendations

**Login limit and shared networks.** The login limit counts attempts per IP address. At a venue, all phones often share one public address. With the default of 10 attempts per 60 seconds, players at the venue would be blocked from logging in, because they share one limit.

Decision for the team: raise `APP_AUTH_ATTEMPTS_PER_WINDOW` for the event (for example, to a value tested at the venue), and test it on the venue network before the event. Set it back afterwards if required.

**Match length.** Keep the default unless the schedule requires another length. A change must be tested with Test E.

**Changes during an event.** Any change to a setting restarts the service. Matches in progress are rebuilt from their stored events after the restart, but connected players are disconnected. Make changes before the event, not during it.

---

## 8. Settings not to change

- `APP_JWT_SECRET`: changing it logs everyone out.
- `APP_DATABASE_URL`: changing it points the server at another database. Matches stored in the old database are not visible.
- `APP_ENVIRONMENT`: keep `production` on Render. Other values remove the production checks.