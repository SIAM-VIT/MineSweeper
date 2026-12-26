"""Load test: simulated players join matches through the lobby and play over WebSocket.

Start the server first. Raise APP_AUTH_ATTEMPTS_PER_WINDOW, because every simulated player
signs up from the same address. Set APP_METRICS_TOKEN to read the server metrics at the end.

    python scripts/load_test.py --players 96 --seconds 60 --metrics-token TOKEN

The player count must be a multiple of six, since every match has exactly six players. Use
--rounds to run several matches back to back, which is how the soak test is run. The script
exits with status 1 when the p95 attempt start time is above --p95-target-ms, or when any
player is disconnected by the server.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

import httpx
import websockets
from websockets.exceptions import ConnectionClosed
from websockets.typing import Origin

SEATS = 6
PASSWORD = "load-test-password"
PLACEHOLDER_ANSWER = "42"
DIFFICULTIES = ("easy", "medium", "hard")
SERVER_METRICS = (
    "connected_players",
    "active_matches",
    "loaded_matches",
    "writer_queue_depth",
    "writer_failed_batches",
    "event_loop_lag_max_ms",
    "outbound_queue_depth_max",
    "asyncio_tasks",
    "process_resident_bytes",
    "rejected_commands_total",
    "messages_rate_limited_total",
    "slow_players_disconnected_total",
)


@dataclass
class Stats:
    attempt_start_ms: list[float] = field(default_factory=list)
    attempt_result_ms: list[float] = field(default_factory=list)
    sent: int = 0
    received: int = 0
    rejected: int = 0
    rate_limited: int = 0
    disconnected: int = 0
    failed: int = 0


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, round(pct / 100 * (len(ordered) - 1)))
    return ordered[index]


def summarise(values: list[float]) -> dict[str, float | int]:
    return {
        "samples": len(values),
        "p50": round(percentile(values, 50), 1),
        "p95": round(percentile(values, 95), 1),
        "max": round(max(values, default=0.0), 1),
    }


async def provision(client: httpx.AsyncClient, tag: str, index: int) -> str:
    """Create (or reuse) a player account, then log in. Returns the token."""
    credentials = {"username": f"lt_{tag}_{index:03d}", "password": PASSWORD}
    await client.post("/auth/register", json=credentials)  # 409 when the account exists
    response = await client.post("/auth/login", json=credentials)
    response.raise_for_status()
    return str(response.json()["access_token"])


async def play(
    ws_url: str,
    origin: str,
    token: str,
    seconds: float,
    stats: Stats,
    rng: random.Random,
) -> None:
    state: dict[str, Any] = {"home": None, "attempt": None, "answer_sent": None}
    try:
        async with websockets.connect(ws_url, origin=Origin(origin), max_size=4096) as ws:
            await ws.send(json.dumps({"type": "auth", "token": token, "protocol_version": 1}))
            stats.sent += 1
            reader = asyncio.create_task(_read(ws, state, stats))
            try:
                deadline = time.monotonic() + seconds
                while time.monotonic() < deadline and not reader.done():
                    if state["home"] is None:
                        await asyncio.sleep(0.05)
                        continue
                    if state["attempt"] is None:
                        await _select(ws, state, stats, rng)
                    else:
                        await _answer(ws, state, stats, rng)
                    await asyncio.sleep(rng.uniform(0.3, 1.0))
            finally:
                reader.cancel()
    except ConnectionClosed:
        stats.disconnected += 1
    except (OSError, TimeoutError):
        stats.failed += 1


async def _read(ws: Any, state: dict[str, Any], stats: Stats) -> None:
    async for raw in ws:
        message = json.loads(raw)
        stats.received += 1
        kind = message.get("type")
        now = time.monotonic()
        if kind == "snapshot":
            state["home"] = message["home"]
        elif kind == "ping":
            await ws.send(json.dumps({"type": "pong", "ts": message["ts"]}))
            stats.sent += 1
        elif kind == "attempt_started":
            if state.get("select_sent") is not None:
                stats.attempt_start_ms.append((now - state["select_sent"]) * 1000)
                state["select_sent"] = None
            state["attempt"] = message["attempt_id"]
        elif kind == "attempt_result" and state["answer_sent"] is not None:
            stats.attempt_result_ms.append((now - state["answer_sent"]) * 1000)
            state["answer_sent"] = None
            state["attempt"] = None
        elif kind == "rejected":
            stats.rejected += 1
        elif kind == "notice":
            stats.rate_limited += 1


async def _select(ws: Any, state: dict[str, Any], stats: Stats, rng: random.Random) -> None:
    q, r = state["home"]
    cell = [q + rng.randint(-2, 2), r + rng.randint(-2, 2)]
    state["select_sent"] = time.monotonic()
    await ws.send(
        json.dumps({"type": "select_cell", "cell": cell, "difficulty": rng.choice(DIFFICULTIES)})
    )
    stats.sent += 1
    waited = 0.0
    while state["attempt"] is None and waited < 1.0:
        await asyncio.sleep(0.02)
        waited += 0.02
    state["select_sent"] = None
    if state["attempt"] is None:
        await asyncio.sleep(rng.uniform(0.5, 1.5))  # refused or no attempt, try later


async def _answer(ws: Any, state: dict[str, Any], stats: Stats, rng: random.Random) -> None:
    answer = PLACEHOLDER_ANSWER if rng.random() < 0.5 else str(rng.randint(0, 99))
    state["answer_sent"] = time.monotonic()
    await ws.send(
        json.dumps({"type": "submit_answer", "attempt_id": state["attempt"], "answer": answer})
    )
    stats.sent += 1
    waited = 0.0
    while state["answer_sent"] is not None and waited < 2.0:
        await asyncio.sleep(0.02)
        waited += 0.02
    state["answer_sent"] = None


async def run_round(
    base: str, players: int, seconds: float, origin: str, tag: str, seed: int
) -> Stats:
    async with httpx.AsyncClient(base_url=base, timeout=60) as client:
        tokens = await asyncio.gather(*(provision(client, tag, i) for i in range(players)))
        for token in tokens:
            response = await client.post(
                "/lobby/join", headers={"Authorization": f"Bearer {token}"}
            )
            response.raise_for_status()
    ws_url = base.replace("https://", "wss://").replace("http://", "ws://") + "/ws"
    stats = Stats()
    rngs = [random.Random(seed * 1000 + i) for i in range(players)]
    await asyncio.gather(
        *(
            play(ws_url, origin, token, seconds, stats, rng)
            for token, rng in zip(tokens, rngs, strict=True)
        )
    )
    return stats


async def server_metrics(base: str, token: str) -> dict[str, float]:
    async with httpx.AsyncClient(base_url=base, timeout=30) as client:
        response = await client.get("/metrics", headers={"Authorization": f"Bearer {token}"})
        response.raise_for_status()
    values: dict[str, float] = {}
    for line in response.text.splitlines():
        if line and not line.startswith("#"):
            name, value = line.split(" ", 1)
            if name in SERVER_METRICS:
                values[name] = float(value)
    return values


async def main_async(args: argparse.Namespace) -> int:
    if args.players % SEATS != 0:
        raise SystemExit(f"--players must be a multiple of {SEATS}")
    tag = uuid.uuid4().hex[:6]
    report: dict[str, Any] = {"players": args.players, "matches": args.players // SEATS}
    worst_p95 = 0.0
    disconnected = 0
    rounds: list[dict[str, Any]] = []
    for round_no in range(1, args.rounds + 1):
        stats = await run_round(
            args.base_url, args.players, args.seconds, args.origin, tag, seed=round_no
        )
        p95 = percentile(stats.attempt_start_ms, 95)
        worst_p95 = max(worst_p95, p95)
        disconnected += stats.disconnected
        entry: dict[str, Any] = {
            "round": round_no,
            "attempt_start_ms": summarise(stats.attempt_start_ms),
            "attempt_result_ms": summarise(stats.attempt_result_ms),
            "sent": stats.sent,
            "received": stats.received,
            "rejected": stats.rejected,
            "rate_limited": stats.rate_limited,
            "disconnected": stats.disconnected,
            "failed": stats.failed,
        }
        if args.metrics_token:
            entry["server"] = await server_metrics(args.base_url, args.metrics_token)
        rounds.append(entry)
    report["rounds"] = rounds
    report["p95_target_ms"] = args.p95_target_ms
    report["passed"] = worst_p95 <= args.p95_target_ms and disconnected == 0
    print(json.dumps(report, indent=2))
    return 0 if report["passed"] else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--origin", default="http://localhost:5173")
    parser.add_argument("--players", type=int, default=96)
    parser.add_argument("--seconds", type=float, default=60.0)
    parser.add_argument("--rounds", type=int, default=1)
    parser.add_argument("--p95-target-ms", type=float, default=250.0)
    parser.add_argument("--metrics-token", default="")
    args = parser.parse_args()
    return asyncio.run(main_async(args))


if __name__ == "__main__":
    raise SystemExit(main())
