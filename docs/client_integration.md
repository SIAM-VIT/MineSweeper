# Client integration guide

Audience: the front-end team.

Scope: how a browser client logs in, connects, plays and recovers from disconnects. The server is the authority. The client shows state and sends player choices.

Server address: `https://yantra-1-1mf9.onrender.com` (HTTP). The WebSocket address is the same host with the `wss://` scheme and path `/ws`.

The protocol version is `1`. Every `auth` message must send `protocol_version: 1`.

---

## 1. Endpoints

| Method | Path | Purpose | Authentication |
| --- | --- | --- | --- |
| POST | `/auth/register` | Create an account | None |
| POST | `/auth/login` | Get a token | None |
| GET | `/lobby` | List matches that are still filling | None |
| POST | `/lobby/join` | Take the first free seat. The sixth join starts the match | Bearer token |
| GET | `/matches/{id}` | Match status and players. Results appear only after the match ends | None |
| GET | `/health` | Server status | None |
| WS | `/ws` | Live play | Token in the first message |

Bearer token: send the header `Authorization: Bearer <access_token>`.

### Register

Request body: `{"username": "...", "password": "..."}`

- Username: 3 to 20 letters, digits or underscores.
- Password: at least 10 characters.

Response: `201` with `id` and `username`.

### Login

Request body: `{"username": "...", "password": "..."}`

Response: `200` with `access_token`, `token_type` (`bearer`) and `expires_in` (seconds).

The token expires after `expires_in` seconds (default 3600). When it expires, log in again.

---

## 2. Connecting

1. Open a WebSocket to `wss://<host>/ws`. The browser sends an `Origin` header. The server accepts only the origins listed in `APP_ALLOWED_ORIGINS`. Other origins are closed with code 1008.
2. **Within 5 seconds**, send the `auth` message as the first message:

   ```json
   {"type": "auth", "token": "<access_token>", "protocol_version": 1}
   ```

   If the first message is not `auth`, or it does not arrive within 5 seconds, the server closes the connection with code 1008.
3. The server replies with:

   ```json
   {"type": "authenticated", "user_id": "...", "protocol_version": 1}
   ```

4. If the player is in a match, the server then sends a `snapshot` (section 5) as its first message for that match. If the player is not in a match, no snapshot is sent. Do not render game state before the snapshot arrives.

Send only one WebSocket connection per player. A new connection replaces the older one, which is closed with code 1000 and the reason `replaced by a new connection`.

---

## 3. Messages from the client

Every client message is a JSON object. Unknown fields are rejected: the server answers with `rejected` and code `invalid_message`.

| Type | Fields | Example |
| --- | --- | --- |
| `select_cell` | `cell`: `[q, r]` integers. `difficulty`: `easy`, `medium` or `hard` | `{"type": "select_cell", "cell": [3, -1], "difficulty": "medium"}` |
| `submit_answer` | `attempt_id`: text from the server, 1 to 64 characters. `answer`: text, up to 64 characters | `{"type": "submit_answer", "attempt_id": "...", "answer": "42"}` |
| `cancel_attempt` | `attempt_id`: text from the server | `{"type": "cancel_attempt", "attempt_id": "..."}` |
| `pong` | `ts`: the integer `ts` value from the last `ping` | `{"type": "pong", "ts": 1234567}` |

Rules:
- Send `pong` for every `ping`, with the same `ts`. The server uses the replies to measure latency.
- A message larger than the server limit (4096 bytes by default) closes the connection with code 1009.
- The server accepts at most 20 messages per second from one connection. Extra messages are dropped, and at most one `notice` with code `rate_limited` is sent per second. Keep client messages below this rate, except for `pong` replies.

---

## 4. Messages from the server

### Non-game messages

| Type | Fields | Client action |
| --- | --- | --- |
| `authenticated` | `user_id`, `protocol_version` | Note the user ID. Wait for the snapshot |
| `snapshot` | See section 5 | Replace the whole local state with it |
| `ping` | `ts` | Reply with `pong` and the same `ts` |
| `rejected` | `code`, `command` (for rule violations), `seq`: null | Show the message for the code (see the errors reference). The match continues |
| `notice` | `code`: `rate_limited`, `seq`: null | Slow down |
| `match_aborted` | `seq`: null | The match was stopped by the server. Show that to the player |

### Game events

Game events have an integer `seq`. They are sent in order for each match.

| Type | Meaning |
| --- | --- |
| `attempt_started` | The player may answer a question for a chosen cell. Sent to the player who chose it |
| `attempt_result` | The answer was judged. Sent to the player who answered |
| `cooldown` | The player must wait before the next attempt. Includes the time the cooldown ends. Sent to that player |
| `cell_update` | A cell changed owner, or its state changed. Sent to all players in the match |
| `cells_revealed` | New cells became visible to all players |
| `player_eliminated` | A player has no cells left. Sent to all players in the match |
| `match_end` | The match has finished. Includes the result and the standings |

Cooldown length is 5 seconds by default (`cooldown_ms` in the snapshot and `cooldown` events).

---

## 5. The snapshot

The server sends a snapshot after `authenticated`, and it is the only way to get the full state. Its main fields:

| Field | Meaning |
| --- | --- |
| `seq` | The sequence number of the last event in the match when the snapshot was made |
| `status` | Match status |
| `time_left_ms` | Milliseconds until the match ends |
| `cooldown_ms` | Milliseconds of cooldown left for this player (0 if none) |
| `home` | This player's starting tile, as `[q, r]` |
| `resumed` | `true` when the match was rebuilt from stored events after a server restart |
| `players` | Each player's `user_id`, owned cell count and `eliminated` flag |
| `revealed` | Cells visible to this player |
| `owned` | Owned cells, each with `cell`, `owner`, `difficulty`, `record_ms`, `reinforced` |
| `active_attempt` | The open question, if this player has one: `attempt_id`, `cell`, `difficulty`, `kind`, `prompt`, `first_sent_ms` |

Replace all local game state with the snapshot. Do not merge it with old state.

---

## 6. Sequence numbers and gaps

Game events carry `seq`. Each match's events are numbered 1, 2, 3, and so on.

**The server does not replay missed events, and the client has no message that requests a snapshot.** A gap cannot be fixed with a message on the same connection.

When the client sees a gap (a `seq` that is not the last `seq` plus one), or it is unsure of its state:

1. Close the WebSocket.
2. Open a new WebSocket and send `auth` again (section 2).
3. Use the new snapshot as the full state.

Do not try to apply events after a gap.

---

## 7. Disconnects and reconnects

When the connection drops, for any reason:

1. Keep the last state on screen, marked as "reconnecting". Do not accept new player choices while disconnected.
2. Reconnect with exponential back-off, for example after 1, 2, 4 and 8 seconds, up to a limit the team chooses.
3. Send `auth` with the same token if it has not expired. If the server answers `invalid token`, log in again, then reconnect.
4. Use the snapshot received after `authenticated` as the new state.

Effects of a reconnect on the game:
- A disconnect cancels the player's open question. After reconnecting, `active_attempt` in the snapshot is empty, and the player must choose the cell again.
- A new connection replaces an older connection, which is closed. Only the newest connection is attached to the match.

Close code meanings are in the errors reference.

---

## 8. Things the client must not do

- Do not decide the result of an answer. Show only what the server sends.
- Do not keep a timer as the source of truth. Use `time_left_ms` and `cooldown_ms` from the snapshot, and the `cooldown` event, and count down locally from those values.
- Do not store the token in a place other players can read. Do not put it in the URL.
- Do not send a `select_cell` or `submit_answer` while the connection is closed.

---

## 9. Testing with the server

Use the runbook's Test B to create an account, then connect with a WebSocket tool to `wss://<host>/ws`, send the `auth` message, and confirm that `authenticated` and `snapshot` arrive.

For local development, see the local development guide.