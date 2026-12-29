# Runbook: Game Server

---

## 1. Values you need

| Name | What it is | Where to get it |
| --- | --- | --- |
| `BASE` | Server address, `https://yantra-1-1mf9.onrender.com` | Render dashboard, web service, top of page |
| `METRICS_TOKEN` | Value of `APP_METRICS_TOKEN` | Render dashboard, web service, Environment tab |
| `EXTERNAL_DB_URL` | Database address for your PC, starting `postgresql+asyncpg://` | Render dashboard, database, External connection string. Replace the leading `postgresql://` with `postgresql+asyncpg://` |
| `ORIGIN` | `http://localhost:5173` | Fixed value used by the test scripts |

`ORIGIN` must be in `APP_ALLOWED_ORIGINS` on Render. If it is not, the server refuses the WebSocket connections and the load test and recovery drill fail. Check it in the Environment tab before running them.

---

## 2. Set up your PC

Requirements: Windows, PowerShell, Python 3.14 (the version used for all tests), and the project folder at the release commit.

1. Open PowerShell and change to the project folder:

   ```powershell
   cd "<path of project folder>"
   ```

2. Create the virtual environment:

   ```powershell
   python -m venv .venv
   ```

3. Activate it:

   ```powershell
   .\.venv\Scripts\Activate.ps1
   ```

4. Install the locked dependencies:

   ```powershell
   pip install -r requirements.lock.txt
   pip install -e .
   ```

5. Check the installation:

   ```powershell
   python -c "import httpx, websockets, app; print('ok')"
   ```

Every command is expected to runs with the virtual environment active.

---

## 3. Deploy

Deploy only from the release commit. Auto-deploy is off.

1. In Render, open the web service. Under **Manual Deploy**, choose the commit to deploy. Confirm the label on screen if it differs.
2. Wait until the deploy shows **Live**. This takes about 1 to 2 minutes.
3. Check the start command in the **Settings** tab. It must read:

   ```powershell
   uvicorn app.main:app --host 0.0.0.0 --port $PORT
   ```

   **If not:** correct it, save, and deploy again.
4. Run migrations from your PC. Set the external database address for this PowerShell window only:

   ```powershell
   $env:APP_DATABASE_URL = "<EXTERNAL_DB_URL>"
   alembic upgrade head
   ```

   Expected: lines ending with `Running upgrade` or no output on a database that is already up to date. No error.
   **If not:** read the error. A connection error means the external address or SSL setting is wrong. Do not continue until this succeeds.

5. Run Test A (section 4). Do not continue until it passes.

---

## 4. Tests

Run the tests in the order given. Each test lists what to do, what to expect, and what to do if the result differs.

### Test A: health

Purpose: confirm the server is running.

```powershell
Invoke-RestMethod -Uri "<BASE>/health"
```

Expected: `status` is `ok`. The output also shows `active_matches` and `connected_players`.

**If not:** wait 2 minutes and repeat. If it still fails, go to section 9.

### Test B: register and login

Purpose: confirm the database and migrations work.

Run this block exactly. It creates a new test account each time. Replace the password value only.

```powershell
$base = "<BASE>"
$pw = "<choose a password of at least 10 characters>"
$name = "smoke" + (Get-Random -Maximum 999999)
Invoke-RestMethod -Method Post -Uri "$base/auth/register" -ContentType "application/json" -Body (@{username=$name; password=$pw} | ConvertTo-Json)
$tok = Invoke-RestMethod -Method Post -Uri "$base/auth/login" -ContentType "application/json" -Body (@{username=$name; password=$pw} | ConvertTo-Json)
$tok.access_token
```

Expected:

- Register prints a row with `id` and `username`.
- Login prints the access token.

If not:

| Result | Meaning | Action |
| --- | --- | --- |
| Error with status 500, or a database message | Migrations or database problem | Repeat section 3, step 4. If it fails again, go to section 9 |
| Error with status 422 | Username or password rule not met | Username: 3 to 20 letters, digits or underscores. Password: at least 10 characters. Run the block again |
| Error with status 429 | Too many attempts | Wait 60 seconds and run the block again |
| Login error with status 401 | Login password differs from the register password | Run the block again. Both lines use the same `$pw` |

### Test C: metrics

Purpose: confirm the metrics token is set and the endpoint is protected.

```powershell
$env:APP_METRICS_TOKEN = "<METRICS_TOKEN>"
Invoke-WebRequest -Uri "<BASE>/metrics" -Headers @{ Authorization = "Bearer $env:APP_METRICS_TOKEN" } | Select-Object StatusCode
Invoke-WebRequest -Uri "<BASE>/metrics"
```

Expected:

- The first command prints `StatusCode` `200`.
- The second command reports an error containing `404`. This is correct: without the token, the endpoint must not be visible.

If not:

- First command returns `404`: the Render value of `APP_METRICS_TOKEN` is missing or shorter than 32 characters. Correct it in Environment, save, and wait for the deploy.
- First command returns `401` or `403`: the token in your command differs from the Render value.
- Second command returns `200`: the endpoint is not protected. Stop and go to section 9.

### Test D: keep-alive and wake from idle

Purpose: keep the free service awake during the event, and measure how long it takes to wake.

Part 1, start the keep-alive job:

```powershell
python -m app.ops keep-alive <BASE>/health --interval-minutes 10
```

Expected: a line `health check passed` appears now, and again every 10 minutes. The terminal stays open. Keep this PC on during the event. An external uptime monitor pointed at `<BASE>/health` can replace this job.

If not: `health check failed` means the server did not answer. Run Test A. Go to section 9 if Test A fails.

Part 2, measure wake-up. Do this once, before the event:

1. Stop the keep-alive job: press `Ctrl+C`.
2. Wait 20 minutes. Do not visit the server during this time.
3. Run:

   ```powershell
   Measure-Command { Invoke-RestMethod -Uri "<BASE>/health" } | Select-Object TotalSeconds
   ```

   Expected: a value of about 60 seconds or less, and the command returns `status` `ok`.
4. Record the number in section 12.
5. Restart the keep-alive job from Part 1.

If not: a value above 120 seconds, or an error, means the wake-up is slow or failing. Go to section 9 and record the result.

### Test E: load test at event size

Purpose: confirm the server handles about 50 players. This test is run once, with 48 players (8 matches).

Preparation, on Render, Environment tab:

1. Set `APP_AUTH_ATTEMPTS_PER_WINDOW` to `1000`.
2. Confirm `APP_ALLOWED_ORIGINS` contains `http://localhost:5173`. If it does not, add it for the duration of the test.
3. Save. Wait for the deploy to show **Live**. Run Test A.

Run the test:

```powershell
$env:APP_METRICS_TOKEN = "<METRICS_TOKEN>"
python scripts/load_test.py --base-url <BASE> --origin <ORIGIN> --players 48 --seconds 60 --metrics-token $env:APP_METRICS_TOKEN
```

The test takes about 3 minutes. The output is JSON.

Pass criteria. All must be true:

- The last line of output shows `"passed": true`, and the command's exit status is `0`.
- In the round entry, `"disconnected": 0` and `"failed": 0`. Check `failed` yourself: the script's pass rule does not include it.
- `attempt_start_ms` `p95` is at or below `250.0`.
- `attempt_result_ms` `p95` is at or below `250.0`.
- No `502` error is printed.

Clean-up, after the test, whatever the result:

1. On Render, set `APP_AUTH_ATTEMPTS_PER_WINDOW` back to `10`.
2. Remove `http://localhost:5173` from `APP_ALLOWED_ORIGINS` **only if you added it for this test**.
3. Save. Wait for **Live**. Run Test A.
4. Record the result in section 12, including `rejected`, `disconnected`, `failed`, and the two `p95` values.

If the test fails:

- A traceback with `502` or `Bad Gateway`: the server could not serve the login burst. Go to section 9. Do not run the test again until the cause is known.
- `"passed": false` with `p95` above 250: record the values, go to section 9.
- `disconnected` or `failed` above 0: record the values, go to section 9.

Note on `rejected`: the script sends random cell choices. Most rejections are expected. The `rejected_commands_total` value in the `server` block shows the server's count.

### Test F: recovery after a restart (optional)

Purpose: confirm a match survives a server restart and ends on time. A Render restart is a clean shutdown. This test is therefore weaker than a forced kill, and it does not replace one.

Step 1, start a match:

```powershell
python scripts/recovery_drill.py setup --state drill.json --base-url <BASE> --origin <ORIGIN>
```

Expected: the command finishes and prints a match identifier. It writes `drill.json`.

Step 2, restart the server. In the Render dashboard, use the restart action for the web service. Confirm the label on screen. Wait until the service shows **Live**, then run Test A.

Step 3, verify the match:

```powershell
python scripts/recovery_drill.py verify --state drill.json --base-url <BASE> --origin <ORIGIN> --wait-seconds 900
```

Expected: the command prints a report, and the match is shown as ended. This can take up to 15 minutes.

If not: a message `did not end within 900 s` means the match did not end. Go to section 9.

`drill.json` contains player tokens. Delete it after the test: `Remove-Item drill.json`.

### Test G: soak and event-loop lag (not required)

Not required for an event of about 50 players. Do not run it unless the team decides to. The sandbox soak with 96 players reached 593 ms of event-loop lag, above the 200 ms alert threshold. The cause is not known.

### Test H: browser rehearsal (before the event, needs the front end)

Purpose: confirm that a full match works with real devices and that a network drop and a server restart do not change the result.

1. Use at least four devices, each with a browser that runs the front end, connected to `<BASE>`.
2. Join one match from the lobby with all six seats filled.
3. Start the match. On one device, turn off Wi-Fi for 30 seconds, then turn it on.
4. During the match, perform the restart from Test F, step 2.
5. Wait for the match to end.
6. Run `GET <BASE>/matches/<match id>` in a browser or in PowerShell with `Invoke-RestMethod`. Compare the result with the result shown on the devices.

Expected: the match ends, the result is the same on every device and in the API response, and no player is removed from the match.

If not: record the device, the step, and the difference. Go to section 9.

---

## 5. Restarts

- A restart is safe. Matches resume from stored commands.
- Attempts in progress at the restart are cancelled without a cooldown.
- A match that ended while the server was down is closed when the server starts.
- Up to about 200 ms of the newest commands can be lost in a forced kill.
- After any restart, run Test A and check `active_matches`.

---

## 6. Database problems

- If the database is unavailable, matches keep running in memory and writes are retried.
- Batches that still fail are dropped and an alert is logged. Those records are not stored. A later replay of such a match can differ from the live state.
- When the write queue is full, new actions are refused with `server_busy`. The player can try again.
- To check: open `<BASE>/metrics` with the token (Test C). Look at `writer_queue_depth`, `writer_failed_batches` and `writer_refused_records`.
- When the database is available again, no manual step is needed.

---

## 7. Export and backup

The export file contains password hashes. Keep it private. Never share it.
Export, from your PC, with `$env:APP_DATABASE_URL` set to `<EXTERNAL_DB_URL>` as in section 3, step 4:

```powershell
python -m app.ops export backup-YYYY-MM-DD.jsonl
```

Expected: a line `exported N matches to backup-YYYY-MM-DD.jsonl`.
Import, to restore into a database (only when instructed):

```powershell
python -m app.ops import backup-YYYY-MM-DD.jsonl
```

Expected: a line with the number of matches restored, skipped and created.

Do not write the file on the server. Its disk is wiped on every restart.

**When to export:**

- After each event session, before the database is shut down.
- Before any upgrade, redeploy, or expiry date in section 0.
- Once a day during the event, if the event lasts more than one day.

---

## 8. Checks and the free-plan database

Source: Render free-plan documentation.

- The free database expires 30 days after it is created. After expiry it is inaccessible. Render allows 14 more days to upgrade it. After that it is deleted, with all its data.
- Only one free database is allowed per workspace. It is limited to 1 GB and has no backups.
- The free web service sleeps after 15 minutes without traffic, and takes about a minute to wake.

If the event date is later than the expiry date, the database must be upgraded before the event.

---

## 9. When a test fails: investigate

1. Stop running tests. Do not repeat a failing test more than once without a change.
2. Open the Render dashboard for the web service.
3. **Events:** look for restarts, out-of-memory events, or failed deploys near the time of the failure.
4. **Logs:** look for `out of memory`, `Instance failed`, timeouts, `Traceback`, or a restart message near that time.
5. Record in section 12: the test, the time, the output, and the matching log or event lines.
6. Send the record to the developer. Do not send tokens or passwords.

---

## 10. Things the system does not do

- **Pause a match.** There is no pause command. The only options are to let the match finish, or to stop the server, which cancels attempts in progress.

---

## 11. Releases, auto-deploy and rollback

- **Auto-deploy: off.** A push must not change the live server by itself. Turn it on only if the team decides, in writing, that every push to the release branch goes live. Make this decision before the rehearsal (Test H).
- **Releases:** deploy the commit you tested. Record its hash in section 12. If the team tags releases, tag the commit (for example `v0.5.0`) and deploy the tag.
- **Rollback:** deploy the previous commit or tag from the Render dashboard, then run Test A. Run migrations only if the previous version works with the current database schema. Ask the developer first.

---

Previous tester's results:

- 6-player run against Render: exit status 0, `passed: true`. p95 attempt start 101.3 ms, p95 attempt result 104.4 ms. Only 3 samples per measurement. 56 of 159 messages rejected.
- 96-player run against Render: failed with `502 Bad Gateway` on the login burst during setup. The cause is not confirmed. Not needed for an event of about 50 players.
