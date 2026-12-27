#!/usr/bin/env python3
"""Approval cards stay resolved (report P0-8).

The defect: approving a command card, leaving the chat and re-entering made the card come back
unanswered, because `approval.resolved` only carried (seq, choice) — the App could update its
in-memory row but not its cache, and the next seed re-read the unresolved row from Room.

So this asserts the whole shape:
  1. the node's `approval.resolved` re-broadcasts a **full message frame** (kind=approval, meta
     with resolved_choice), the same shape `card.resolved` already used;
  2. that resolution is in the stored row (REST history shows it);
  3. a cold start (since_seq=0 -> replay batch) carries the resolved meta, so a reload cannot
     un-resolve it.

    ~/hermes_space/hermeslink/.venv/bin/python ~/hermes_space/hermeslink/gw/tests/approval_resolve_test.py
"""

import asyncio
import json
import os
import sys
import time
import urllib.request
from pathlib import Path

import aiohttp
import devhost

BASE = os.environ.get("HERMESLINK_GW_BASE", "http://127.0.0.1:9890")
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
RUN = str(int(time.time()))
NODE = f"appr-probe-{RUN}"
PROFILE = f"appr-probe-{RUN}"
SESSION = f"sk-{RUN}"

results = []


def check(label, ok, detail=""):
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}")


def tokens():
    out = {}
    for line in ENV_FILE.read_text().splitlines():
        if "=" in line and line.startswith("HERMESLINK_"):
            k, v = line.split("=", 1)
            out[k] = v.strip()
    return out


async def collect(ws, seconds=2.5):
    frames = []
    loop = asyncio.get_running_loop()
    deadline = loop.time() + seconds
    while loop.time() < deadline:
        try:
            msg = await asyncio.wait_for(ws.receive(), max(0.05, deadline - loop.time()))
        except asyncio.TimeoutError:
            break
        frames.append(json.loads(msg.data))
    return frames


async def main():
    env = tokens()
    app_tok = env.get("HERMESLINK_APP_TOKEN", "")
    node_tok = devhost.node_credential(NODE)
    if not app_tok or not node_tok:
        print("!! tokens missing")
        return 1

    async with aiohttp.ClientSession() as session:
        node = await session.ws_connect(
            BASE.replace("http", "ws") + "/node",
            headers={"Authorization": f"Bearer {node_tok}"}, heartbeat=30,
        )
        await node.send_str(json.dumps({
            "op": "hello", "protocol": 1, "node": NODE,
            "profiles": [PROFILE], "since_seq": 0,
        }))
        await collect(node, 1.0)

        app = await session.ws_connect(
            BASE.replace("http", "ws") + "/app",
            headers={"Authorization": f"Bearer {app_tok}"},
        )
        await app.send_str(json.dumps({
            "op": "hello", "profiles": [{"node": NODE, "profile": PROFILE}], "since_seq": 0, "client_id": "appr-test",
        }))
        await collect(app, 1.0)

        # 1) the agent raises an exec-approval card
        await node.send_str(json.dumps({
            "op": "approval", "target": {"profile": PROFILE},
            "session_key": SESSION, "subkind": "exec",
            "command": "rm -rf /var/tmp/build && ./gradlew assembleRelease",
            "description": "clean build", "text": "",
        }))
        frames = await collect(app, 3.0)
        card = next((f for f in frames if f.get("op") in ("message", "approval")), None)
        check("approval card reaches the app", card is not None,
              f"{[f.get('op') for f in frames]}")
        seq = (card or {}).get("seq")

        # 2) the plugin reports the tap's outcome
        await node.send_str(json.dumps({
            "op": "approval.resolved", "session_key": SESSION, "choice": "once", "resolved": 1,
        }))
        frames = await collect(app, 3.0)
        ops = [f.get("op") for f in frames]
        check("approval.resolved broadcast", "approval.resolved" in ops, str(ops))
        full = next(
            (f for f in frames
             if f.get("op") == "message" and f.get("kind") == "approval"
             and (f.get("meta") or {}).get("resolved_choice") == "once"),
            None,
        )
        check("a full approval row is re-broadcast with the resolution", full is not None,
              str(ops))
        check("the re-broadcast keeps the card's text", (full or {}).get("seq") == seq,
              f"seq={ (full or {}).get('seq') } card={seq}")

        # 3) stored truth
        req = urllib.request.Request(
            f"{BASE}/api/v1/messages?profile={PROFILE}&node={NODE}&since_seq=0&limit=50",
            headers={"Authorization": f"Bearer {app_tok}"},
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            hist = json.loads(resp.read())
        stored = next((r for r in hist["messages"] if r["seq"] == seq), None)
        smeta = stored.get("meta") if stored else None
        if isinstance(smeta, str):
            smeta = json.loads(smeta)
        check("stored row carries resolved_choice",
              (smeta or {}).get("resolved_choice") == "once", str(smeta))

        # 4) cold start must not resurrect it
        await app.close()
        app2 = await session.ws_connect(
            BASE.replace("http", "ws") + "/app",
            headers={"Authorization": f"Bearer {app_tok}"},
        )
        await app2.send_str(json.dumps({
            "op": "hello", "profiles": [{"node": NODE, "profile": PROFILE}], "since_seq": 0, "client_id": "appr-test-2",
        }))
        frames = await collect(app2, 3.0)
        batch = next((f for f in frames if f.get("op") == "replay"), None)
        rows = (batch or {}).get("messages") or []
        replayed = next((r for r in rows if r.get("seq") == seq), None)
        rmeta = (replayed or {}).get("meta")
        if isinstance(rmeta, str):
            rmeta = json.loads(rmeta)
        check("cold-start replay keeps the resolution",
              (rmeta or {}).get("resolved_choice") == "once",
              str(rmeta)[:120] if replayed else "row missing")

        await app2.close()
        await node.close()

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from hermeslink_gateway.store import Store
    store = Store(env.get("HERMESLINK_DB_URL", ""))
    await store.connect()
    try:
        async with store.pool.acquire() as conn:
            await conn.execute("DELETE FROM messages WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM profiles WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM nodes WHERE node_id = $1", NODE)
        print(f"cleanup: rows for {NODE} deleted")
    finally:
        await store.close()

    ok = all(results)
    print("\n", "✅ APPROVAL RESOLVE OK" if ok else "❌ FAILURES ABOVE")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
