# Error and rejection codes

---

## 1. HTTP responses

### POST /auth/register

| Status | Body detail | Cause |
| --- | --- | --- |
| 201 | Body: `id`, `username` | Account created |
| 422 | Text of the rule that failed | Username is not 3 to 20 letters, digits or underscores, or password is shorter than 10 characters |
| 409 | `username already taken` | Username exists (compared without case) |
| 429 | `too many attempts, try again later` | Too many attempts from this IP address, or for this username, in the window |

### POST /auth/login

| Status | Body detail | Cause |
| --- | --- | --- |
| 200 | Body: `access_token`, `token_type` (`bearer`), `expires_in` (seconds) | Logged in |
| 401 | `invalid username or password` | Wrong username or password. The same message is used for both, so usernames cannot be discovered |
| 429 | `too many attempts, try again later` | As for register |

### POST /lobby/join (token required) and GET /lobby (no token)

| Status | Body detail | Cause | Suggested message |
| --- | --- | --- | --- |
| 401 | `login required` | No token, or an invalid or expired token | Log in again |
| 409 | `already in a lobby or match` | The player is already seated | You are already in a match |

### GET /matches/{id}

| Status | Body detail | Cause | Suggested message |
| --- | --- | --- | --- |
| 404 | `match not found` | No match with this identifier | That match does not exist |

Results are returned only after the match ends (see the API section of the README).

### GET /health

| Status | Cause |
| --- | --- |
| 200 | Server is running. Body: `status`, `active_matches`, `connected_players` |

### GET /metrics

| Status | Detail | Cause |
| --- | --- | --- |
| 200 | Text metrics | Valid bearer token |
| 401 | `metrics token required` | Token missing, not a bearer token, or wrong |
| 404 | `not found` | `APP_METRICS_TOKEN` is not set on the server |

### Unknown routes

Any path not listed above returns 404 from the framework.

---

## 2. WebSocket close codes

The connection is closed with one of these codes. The reason text is sent with the close.

| Code | Reason text | Cause | Client action |
| --- | --- | --- | --- |
| 1000 | `replaced by a new connection` | The same player connected again, and the older connection was closed | Do nothing. The newer connection is active |
| 1008 | `origin not allowed` | The browser's origin is not in `APP_ALLOWED_ORIGINS` | Check the front end's address against the setting. Do not retry until it is fixed |
| 1008 | `auth timeout` | No `auth` message within `APP_WS_AUTH_TIMEOUT_SECONDS` | Send `auth` immediately after connecting |
| 1008 | `invalid auth` | The first message was not a valid `auth` message | Check the message format |
| 1008 | `unsupported protocol version` | `protocol_version` is not supported by the server | Use protocol version 1 |
| 1008 | `invalid token` | Token is invalid, tampered with, or expired | Log in again to get a new token |
| 1009 | `message too big` | A message is larger than `APP_WS_MAX_MESSAGE_BYTES` | Send smaller messages |
| 1013 | `too slow` | The client did not read messages fast enough, and its outgoing queue filled | Reconnect. Read messages promptly |

---

## 3. In-game rejections

A rejection is a message `{"type": "rejected", "code": "...", "seq": null}`. For a rule violation, it also has a `command` field, which names the command that was rejected. The match continues.

### Protocol and server rejections

| Code | Cause | Suggested message |
| --- | --- | --- |
| `invalid_message` | Not valid JSON, unknown `type`, a missing or wrong field, an extra field, or a message with no text | Something went wrong. Try again |
| `not_in_match` | The player is not in a match | You are not in a match |
| `server_busy` | The write queue is full, so the action was not accepted | The server is busy. Try again in a moment |
| `internal_error` | The server failed to process the command. The match continues | Something went wrong. Try again |

### Game-rule rejections

| Code | Cause | Suggested message |
| --- | --- | --- |
| `attempt_in_progress` | The player already has a question open | Finish or cancel your current question first |
| `bad_difficulty` | Difficulty is not `easy`, `medium` or `hard` | Choose a difficulty |
| `cooldown` | The player must wait before the next attempt | Wait for the cooldown to end |
| `home_taken` | The starting tile is owned by someone else | That starting tile is taken |
| `match_ended` | The match has finished | The match has ended |
| `not_adjacent` | The cell is not next to a cell the player owns | You can only capture cells next to your own |
| `not_home_tile` | The player owns no cells yet, and the cell is not their starting tile | Choose your starting tile |
| `not_visible` | The cell is not revealed to the player | You cannot choose that cell yet |
| `off_board` | The cell is outside the grid | That cell is outside the board |
| `own_cell` | The player already owns the cell | You already own that cell |
| `reinforced` | The cell is reinforced, so it cannot be selected | That cell cannot be taken right now |
| `unknown_player` | The player is not part of the match | You are not part of this match |

---

## 4. Notices and other messages

| Message | Meaning | Client action |
| --- | --- | --- |
| `{"type": "notice", "code": "rate_limited", "seq": null}` | Messages above `APP_WS_MESSAGES_PER_SECOND` are being dropped. At most one notice per second is sent | Slow down |
| `{"type": "match_aborted", "seq": null}` | The match stopped because of a server failure. Read the result from `GET /matches/{id}` if it is available | Tell the player the match was stopped. Show the result if one is available |