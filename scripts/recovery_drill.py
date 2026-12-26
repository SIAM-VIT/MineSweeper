"""Recovery drill: a match survives a hard server kill and finishes on time.

The drill runs in three steps. The operator stops the server between steps:

    python scripts/recovery_drill.py setup  --state drill.json   # start a match, play briefly
    (kill -9 the server, then start it again with the same environment)
    python scripts/recovery_drill.py verify --state drill.json   # match resumes and ends on time

No database changes are made by hand. The state file keeps the match id and player tokens.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
import sys
import time
from pathlib import Path
from typing import Any

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))
from load_test import PASSWORD, SEATS, Stats, play  # noqa: E402

FINISHED = {"ended", "aborted"}


async def _login(client: httpx.AsyncClient, username: str) -> str:
    response = await client.post("/auth/login", json={"username": username, "password": PASSWORD})
    response.raise_for_status()
    return str(response.json()["access_token"])


async def setup(base: str, origin: str, tag: str, seconds: float) -> dict[str, Any]:
    async with httpx.AsyncClient(base_url=base, timeout=30) as client:
        names = [f"drill_{tag}_{i:02d}" for i in range(SEATS)]
        for name in names:
            await client.post("/auth/register", json={"username": name, "password": PASSWORD})
        tokens = [await _login(client, name) for name in names]
        match_id = ""
        for token in tokens:
            response = await client.post(
                "/lobby/join", headers={"Authorization": f"Bearer {token}"}
            )
            response.raise_for_status()
            match_id = response.json()["match_id"]
        view = (await client.get(f"/matches/{match_id}")).json()

    ws_url = base.replace("http://", "ws://").replace("https://", "wss://") + "/ws"
    stats = Stats()
    await asyncio.gather(
        *(
            play(ws_url, origin, token, seconds, stats, random.Random(i))
            for i, token in enumerate(tokens)
        )
    )
    return {
        "base": base,
        "origin": origin,
        "match_id": match_id,
        "tokens": tokens,
        "players_at_setup": view["players"],
        "status_at_setup": view["status"],
        "commands_sent": stats.sent,
        "rejected_at_setup": stats.rejected,
    }


async def verify(state: dict[str, Any], wait_seconds: float) -> dict[str, Any]:
    base = state["base"]
    match_id = state["match_id"]
    report: dict[str, Any] = {"match_id": match_id}
    async with httpx.AsyncClient(base_url=base, timeout=30) as client:
        view = (await client.get(f"/matches/{match_id}")).json()
        report["after_restart"] = {"status": view["status"], "players": len(view["players"])}
        if view["status"] != "running" and view["status"] not in FINISHED:
            raise SystemExit(f"match {match_id} is {view['status']} after restart")
        if view["status"] != "running":
            report["final"] = {"status": view["status"], "results": view.get("results")}
            return report

        # Players can keep playing after the restart. Their attempts were cancelled, so the
        # match accepts new commands.
        stats = Stats()
        ws_url = base.replace("http://", "ws://").replace("https://", "wss://") + "/ws"
        await asyncio.gather(
            *(
                play(ws_url, state["origin"], token, 5.0, stats, random.Random(100 + i))
                for i, token in enumerate(state["tokens"])
            )
        )
        report["commands_after_restart"] = {
            "sent": stats.sent,
            "received": stats.received,
            "disconnected": stats.disconnected,
            "failed": stats.failed,
        }

        deadline = time.monotonic() + wait_seconds
        view = (await client.get(f"/matches/{match_id}")).json()
        while view["status"] not in FINISHED and time.monotonic() < deadline:
            await asyncio.sleep(1.0)
            view = (await client.get(f"/matches/{match_id}")).json()
        report["final"] = {"status": view["status"], "results": view.get("results")}
        if view["status"] not in FINISHED:
            raise SystemExit(f"match {match_id} did not end within {wait_seconds} s")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("step", choices=["setup", "verify"])
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--origin", default="http://localhost:5173")
    parser.add_argument("--tag", default=time.strftime("%H%M%S"))
    parser.add_argument("--seconds", type=float, default=8.0)
    parser.add_argument("--wait-seconds", type=float, default=120.0)
    args = parser.parse_args()

    if args.step == "setup":
        state = asyncio.run(setup(args.base_url, args.origin, args.tag, args.seconds))
        args.state.write_text(json.dumps(state, indent=2))
        print(json.dumps({k: v for k, v in state.items() if k != "tokens"}, indent=2))
        return 0

    state = json.loads(args.state.read_text())
    report = asyncio.run(verify(state, args.wait_seconds))
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
