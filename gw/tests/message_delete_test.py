#!/usr/bin/env python3
"""Soft-deleting one of the user's own messages (report §13-① C).

The row stays (the audit trail keeps the original), `meta.deleted` becomes true, and every device
is told. A message the agent wrote is not the user's to delete.

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/message_delete_test.py
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

import devhost  # 硬护栏：导入即拒绝指向生产的 base
import aiohttp

BASE = devhost.gw_base()
BASE_WS = BASE.replace("http://", "ws://")
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
RUN = str(int(time.time()))
NODE = f"mdel-node-{RUN}"
PROFILE = f"mdel-{RUN}"
MY_MSG = f"mdel-mine-{RUN}"
AGENT_MSG = f"mdel-agent-{RUN}"

results: list[bool] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f" — {detail}" if detail else ""))


def env() -> dict:
    data = {}
    for line in ENV_FILE.read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            k, _, v = line.partition("=")
            data[k.strip()] = v.strip()
    return data


async def wait_for(predicate, timeout: float, what: str):
    deadline = time.time() + timeout
    while time.time() < deadline:
        got = predicate()
        if got:
            return got
        await asyncio.sleep(0.1)
    raise TimeoutError(f"never saw {what}")


async def main() -> int:
    cfg = env()
    app_hdr = {"Authorization": f"Bearer {cfg['HERMESLINK_APP_TOKEN']}"}
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    import asyncpg

    conn = await asyncpg.connect(cfg["HERMESLINK_DB_URL"])
    await conn.execute("INSERT INTO nodes (node_id) VALUES ($1) ON CONFLICT DO NOTHING", NODE)
    await conn.execute(
        "INSERT INTO profiles (node_id, profile) VALUES ($1, $2) ON CONFLICT DO NOTHING", NODE, PROFILE,
    )
    await conn.execute(
        "INSERT INTO messages (node_id, profile, direction, msg_id, text) VALUES "
        "($1, $2, 'app', $3, 'mine to delete'), ($1, $2, 'node', $4, 'agent wrote this')",
        NODE, PROFILE, MY_MSG, AGENT_MSG,
    )

    events: list[dict] = []
    async with aiohttp.ClientSession() as session:
        ws = await session.ws_connect(f"{BASE_WS}/app", headers=app_hdr, heartbeat=None)
        await ws.send_str(json.dumps({"op": "hello", "profiles": [{"node": NODE, "profile": PROFILE}], "since_seq": 0}))

        async def reader():
            async for msg in ws:
                if msg.type == aiohttp.WSMsgType.TEXT:
                    events.append(json.loads(msg.data))

        task = asyncio.create_task(reader())
        await wait_for(lambda: next((e for e in events if e["op"] == "hello.ack"), None), 10, "hello.ack")

        # The agent's own row is not the user's to delete.
        async with session.post(
            f"{BASE}/api/v1/messages/delete", headers=app_hdr,
            json={"node": NODE, "profile": PROFILE, "msg_id": AGENT_MSG},
        ) as resp:
            check("an agent message cannot be deleted by the app", resp.status == 404, str(resp.status))

        async with session.post(
            f"{BASE}/api/v1/messages/delete", headers=app_hdr,
            json={"node": NODE, "profile": PROFILE, "msg_id": MY_MSG},
        ) as resp:
            body = await resp.json()
            check("delete accepted", resp.status == 200 and body.get("ok"), json.dumps(body))
            seq = body.get("seq")

        frame = await wait_for(
            lambda: next((e for e in events if e["op"] == "message.deleted"), None),
            10, "message.deleted broadcast",
        )
        check("broadcast carries the row", frame.get("seq") == seq and frame.get("msg_id") == MY_MSG,
              json.dumps(frame))

        # Idempotent: a retry after a dropped response must not fail.
        async with session.post(
            f"{BASE}/api/v1/messages/delete", headers=app_hdr,
            json={"node": NODE, "profile": PROFILE, "msg_id": MY_MSG},
        ) as resp:
            check("deleting twice is idempotent", resp.status == 200, str(resp.status))

        async with session.get(f"{BASE}/api/v1/messages", params={"profile": PROFILE, "node": NODE}, headers=app_hdr) as resp:
            rows = (await resp.json()).get("messages", [])
        mine = next((r for r in rows if r.get("msg_id") == MY_MSG), None)
        agent = next((r for r in rows if r.get("msg_id") == AGENT_MSG), None)
        check("the row carries meta.deleted", bool(mine and (mine.get("meta") or {}).get("deleted")), json.dumps(mine or {})[:120])
        check("the text is kept server-side", bool(mine and mine.get("text") == "mine to delete"),
              str((mine or {}).get("text")))
        check("the agent's row is untouched",
              bool(agent and not (agent.get("meta") or {}).get("deleted")), json.dumps(agent or {})[:120])

        await ws.close()
        task.cancel()

    await conn.execute("DELETE FROM messages WHERE node_id = $1", NODE)
    await conn.execute("DELETE FROM audit WHERE node_id = $1", NODE)
    await conn.execute("DELETE FROM profiles WHERE node_id = $1", NODE)
    await conn.execute("DELETE FROM nodes WHERE node_id = $1", NODE)
    await conn.close()

    ok = all(results)
    print("\n", "✅ MESSAGE DELETE OK" if ok else "❌ FAILURES ABOVE")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
