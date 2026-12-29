# Capacity

Limits of the hosting plan and what those numbers mean for the event.
Live server: `https://yantra-1-1mf9.onrender.com` (Render web service).

---

## 1. Measured results

| Environment | Test | Result | Status |
| --- | --- | --- | --- |
| Local, not the host | Soak 3 | p95 attempt start 1.4–5.4 ms, p95 attempt result 1.7–2.0 ms, 0 disconnects, 0 failed | Passed |
| Local, not the host | Concurrency test | 100 of 100 runs passed | Passed |
| Local, not the host | Soak 3, event-loop lag | Maximum 593 ms (round 6), above the 200 ms threshold | Open, cause unknown |
| Local, not the host | Recovery drill 2, `kill -9` | Match survived the kill and ended on time. Restore: 304 matches, 86 events, replay equal to live | Passed |
| Over the internet | 6 players, 30 s | p95 attempt start 101.3 ms, p95 attempt result 104.4 ms. 3 samples per measure | Passed. Too few samples to rely on |
| Over the internet | 96 players, 60 s | `502 Bad Gateway` on the login burst during setup | Failed. Cause not confirmed |
| Over the internet | 48 players, 60 s | To be recorded | Pending (runbook, Test E) |

Latency figures measured over the internet include the operator's connection to Render. They are not server processing time.

---

## 2. Free-plan limits

Source: Render documentation for free instances.

| Resource | Limit |
| --- | --- |
| Memory | 512 MB |
| Free plan terms | Render may change them. Check the current plan before the event |
| Idle spin-down | After 15 minutes without inbound traffic. Wake-up takes about 1 minute |
| Restarts | Render can restart the service at any time. The local disk is wiped |
| Database | One free database per workspace. 1 GB. Expires 30 days after creation. 14-day grace period. No backups |
| Outbound bandwidth | Not checked in this review |
| Shell and one-off jobs | Not available |

A paid plan changes these limits. Check Render's current plans and pricing before choosing one.

---

## 3. What the numbers mean for the event

**Seats and matches.** A match has 6 seats.

| Attendees | Full matches | Seats left over |
| --- | --- | --- |
| 48 | 8 | 0 |
| 50 | 8 | 2 |
| 54 | 9 | 0 |

With 50 attendees, two players cannot form a match. Plan attendance so that the number taking part is a multiple of six, or confirm how the two extra players will be handled.

**Match length.** A match lasts 600 seconds (10 minutes) by default. Plan the event schedule with this length, or set `APP_MATCH_DURATION_SECONDS` before the event (see the configuration reference).

**Concurrency.** Eight matches running at once is 48 active players. The Render result for 48 players (Test E) is the figure that applies to the event. Until it is recorded, the event size is not confirmed.

**Login burst.** Test E logs in every simulated player at once. A real event may have a similar burst at the start. The 96-player run failed on the login burst, so the event start is the highest-risk moment.

**Hours.** The free plan's monthly instance-hour limit is not recorded in this review. Check it for the workspace before the event.

---

## 4. Thresholds to watch during the event

Read these on `/metrics` (runbook, section 4, Test C).

| Metric | Normal | Act if |
| --- | --- | --- |
| `event_loop_lag_max_ms` | Below 200 | Above 200 |
| `writer_queue_depth` | Near 0 | Rising for more than a minute |
| `writer_refused_records` | 0 | Above 0. New actions are being refused with `server_busy` |
| `writer_failed_batches` | 0 | Above 0. Records are not being stored |
| `connected_players` | Matches the number of attendees in matches | Far below, for a sustained time |
| `active_matches` | 8 at most for 50 attendees | Above the expected number |

When a threshold is crossed, record the time and the value, then follow the runbook, section 9.

---

## 5. Decision rules

1. **Test E passes at 48 players:** the plan is adequate for the event. Proceed.
2. **Test E fails with `502` or `passed: false`:** do not run the event at this size on the free plan. Options, in order:
   - Move the web service to a paid plan, then repeat Test E. Check that plan's limits first.
   - Reduce the number of simultaneous matches, and stagger the start of matches.
3. **Any threshold in section 4 is crossed during the event:** record it and follow the runbook. Do not change the configuration during a live match unless the runbook says so.

---

## 6. Open items

- Record the 48-player result (runbook, Test E).
- Cause of the `502` on the 96-player login burst (runbook, section 9).
- Event-loop lag of 593 ms seen in the sandbox soak. Not measured on Render.