#!/usr/bin/env python3
"""Deleting a conversation over the API (report P1-4: the App's 删除会话).

The maintenance script could already do this by hand (`gw/tools/purge_conversation.sh`); this is
the same operation behind the token the App already holds, plus the broadcast that makes the other
devices drop their copy.

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/conversation_delete_test.py

Needs hermeslink-gw.service up. Creates its own node/profile and removes what it made.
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
NODE = f"del-node-{RUN}"
PROFILE = f"del-{RUN}"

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
        "INSERT INTO messages (node_id, profile, direction, text) VALUES ($1, $2, 'node', 'one'), ($1, $2, 'node', 'two')",
        NODE, PROFILE,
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

        # A bad token must not delete anything.
        async with session.delete(
            f"{BASE}/api/v1/conversation", params={"node": NODE, "profile": PROFILE},
            headers={"Authorization": "Bearer nope"},
        ) as resp:
            check("bad token is refused", resp.status == 401, str(resp.status))

        async with session.delete(
            f"{BASE}/api/v1/conversation", params={"node": NODE, "profile": PROFILE}, headers=app_hdr,
        ) as resp:
            body = await resp.json()
            check("delete accepted", resp.status == 200 and body.get("ok"), json.dumps(body))
            check("two messages removed", body.get("messages") == 2, str(body.get("messages")))
            check("contact removed", body.get("contacts") == 1, str(body.get("contacts")))

        frame = await wait_for(
            lambda: next((e for e in events if e["op"] == "conversation.deleted"), None),
            10, "conversation.deleted broadcast",
        )
        check("other devices are told", frame.get("profile") == PROFILE, json.dumps(frame))

        async with session.get(f"{BASE}/api/v1/messages", params={"profile": PROFILE, "node": NODE}, headers=app_hdr) as resp:
            body = await resp.json()
        check("history is empty", body.get("messages") == [], json.dumps(body.get("messages"))[:80])

        await ws.close()
        task.cancel()

    left = await conn.fetchval("SELECT count(*) FROM messages WHERE node_id = $1", NODE)
    prof = await conn.fetchval("SELECT count(*) FROM profiles WHERE node_id = $1", NODE)
    check("nothing left in the store", left == 0 and prof == 0, f"messages={left} profiles={prof}")
    await conn.execute("DELETE FROM messages WHERE node_id = $1", NODE)
    await conn.execute("DELETE FROM audit WHERE node_id = $1", NODE)
    await conn.execute("DELETE FROM profiles WHERE node_id = $1", NODE)
    await conn.execute("DELETE FROM nodes WHERE node_id = $1", NODE)
    await conn.close()

    ok = all(results)
    print("\n", "✅ CONVERSATION DELETE OK" if ok else "❌ FAILURES ABOVE")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
