#!/usr/bin/env python3
"""A node message must never share its msg_id with another row.

The agent emits "↪ Redirected current run …" with the id of the app message it interrupts. A client
that dedupes its local outbox row by msg_id then hides the user's own bubble (measured: app row 2910
and node row 2911 in the default profile shared one id, and the phone showed neither).

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/msg_id_collision_test.py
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
NODE = f"collide-node-{RUN}"
PROFILE = f"collide-{RUN}"
MSG_ID = f"collide-{RUN}"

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
            headers={"Authorization": f"Bearer {node_tok}"},
        )
        await node.send_str(json.dumps({
            "op": "hello", "protocol": 1, "node": NODE,
            "profiles": [PROFILE], "since_seq": 0,
        }))
        await asyncio.sleep(0.4)

        # 1) the app sends with an id…
        req = urllib.request.Request(
            f"{BASE}/api/v1/send",
            data=json.dumps({
                "node": NODE, "profile": PROFILE, "text": "user text", "msg_id": MSG_ID,
                "client_at": int(time.time() * 1000),
            }).encode(),
            headers={"Authorization": f"Bearer {app_tok}", "Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            sent = json.loads(resp.read())
        check("app message stored", sent.get("ok") is True, str(sent)[:80])

        # 2) …and the node sends a notice reusing that id (what the redirect notice does)
        await node.send_str(json.dumps({
            "op": "message", "target": {"profile": PROFILE}, "msg_id": MSG_ID,
            "text": "↪ Redirected current run",
        }))
        await asyncio.sleep(1.2)
        await node.close()

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from hermeslink_gateway.store import Store
    store = Store(env.get("HERMESLINK_DB_URL", ""))
    await store.connect()
    try:
        rows = await store.history(PROFILE, 0, 50, node_id=NODE)
        ids = [(r["direction"], r["msg_id"]) for r in rows]
        app_ids = [i for d, i in ids if d == "app"]
        node_ids = [i for d, i in ids if d == "node"]
        check("both rows are stored", len(rows) == 2, str(ids))
        check("the app keeps its id", app_ids == [MSG_ID], str(app_ids))
        check("the node copy got its own id",
              bool(node_ids) and node_ids[0] != MSG_ID and node_ids[0].startswith(MSG_ID),
              str(node_ids))
        check("ids are unique across directions", len(set(app_ids + node_ids)) == 2, str(ids))
    finally:
        async with store.pool.acquire() as conn:
            await conn.execute("DELETE FROM messages WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM profiles WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM nodes WHERE node_id = $1", NODE)
        await store.close()
        print(f"cleanup: rows for {NODE} deleted")

    ok = all(results)
    print("\n", "✅ MSG_ID COLLISION OK" if ok else "❌ FAILURES ABOVE")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
