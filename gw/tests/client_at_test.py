#!/usr/bin/env python3
"""`client_at` round trip and the server clock (§9-2).

Display order uses when the user pressed send, not the seq the gateway assigned after the undo
window closed. That only works if the tap time survives the whole trip:

  POST /api/v1/send {client_at} -> stored -> broadcast message frame carries it -> REST history
  carries it on a cold start.

Also asserts `hello.ack.server_time` exists, because the client subtracts it to convert its own
clock into the server's.

    ~/hermes_space/hermeslink/.venv/bin/python ~/hermes_space/hermeslink/gw/tests/client_at_test.py
"""

import asyncio
import json
import sys
import time
import urllib.request
from pathlib import Path

import devhost  # 硬护栏：导入即拒绝指向生产的 base
import aiohttp

BASE = devhost.gw_base()
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
RUN = str(int(time.time()))
NODE = f"clientat-probe-{RUN}"
PROFILE = f"clientat-probe-{RUN}"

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


async def recv_op(ws, want, timeout=8):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    last = None
    while loop.time() < deadline:
        try:
            msg = await asyncio.wait_for(ws.receive(), max(0.05, deadline - loop.time()))
        except asyncio.TimeoutError:
            break
        frame = json.loads(msg.data)
        last = frame
        if frame.get("op") in want:
            return frame
    raise TimeoutError(f"wanted {want}, last: {str(last)[:140]}")


async def main():
    env = tokens()
    app_tok = env.get("HERMESLINK_APP_TOKEN", "")
    if not app_tok:
        print("!! app token missing")
        return 1

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from hermeslink_gateway.store import Store

    store = Store(env.get("HERMESLINK_DB_URL", ""))
    await store.connect()
    await store.upsert_node(NODE, "test", [PROFILE])

    try:
        async with aiohttp.ClientSession() as session:
            ws = await session.ws_connect(
                BASE.replace("http", "ws") + "/app",
                headers={"Authorization": f"Bearer {app_tok}"},
            )
            await ws.send_str(json.dumps({
                "op": "hello", "profiles": [{"node": NODE, "profile": PROFILE}], "since_seq": 0, "client_id": "clientat",
            }))
            ack = await recv_op(ws, {"hello.ack"})
            server_time = int(ack.get("server_time") or 0)
            drift_ms = abs(server_time - int(time.time() * 1000))
            check("hello.ack carries server_time", server_time > 0)
            check("server_time is within 5s of this host's clock", drift_ms < 5_000, f"{drift_ms}ms")

            tapped_at = int(time.time() * 1000) - 4_000  # pretend the tap was 4s ago
            msg_id = f"clientat-{RUN}"
            body = {
                "node": NODE, "profile": PROFILE, "text": "ordered by tap",
                "msg_id": msg_id, "client_at": tapped_at,
            }
            req = urllib.request.Request(
                f"{BASE}/api/v1/send", data=json.dumps(body).encode(),
                headers={"Authorization": f"Bearer {app_tok}", "Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=15) as resp:
                sent = json.loads(resp.read())
            check("send echoes client_at", sent.get("client_at") == tapped_at,
                  f"{sent.get('client_at')} vs {tapped_at}")

            frame = await recv_op(ws, {"message"})
            check("broadcast frame carries client_at", frame.get("client_at") == tapped_at,
                  str(frame.get("client_at")))

            row = await store.history(PROFILE, 0, 10, node_id=NODE)
            stored = next((r for r in row if r["msg_id"] == msg_id), None)
            check("REST history carries client_at_ms",
                  stored is not None and stored.get("client_at_ms") == tapped_at,
                  str(stored.get("client_at_ms") if stored else "row missing"))
            await ws.close()

            # A replay batch must preserve it too, or a cold start reorders history.
            ws2 = await session.ws_connect(
                BASE.replace("http", "ws") + "/app",
                headers={"Authorization": f"Bearer {app_tok}"},
            )
            await ws2.send_str(json.dumps({
                "op": "hello", "profiles": [{"node": NODE, "profile": PROFILE}], "since_seq": 0, "client_id": "clientat2",
            }))
            batch = await recv_op(ws2, {"replay"})
            replayed = next((r for r in batch["messages"] if r.get("msg_id") == msg_id), None)
            check("replay batch preserves client_at",
                  replayed is not None and replayed.get("client_at") == tapped_at,
                  str(replayed.get("client_at") if replayed else "row missing"))
            await ws2.close()
    finally:
        async with store.pool.acquire() as conn:
            await conn.execute("DELETE FROM messages WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM profiles WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM nodes WHERE node_id = $1", NODE)
        await store.close()
        print(f"cleanup: rows for {NODE} deleted")

    ok = all(results)
    print("\n", "✅ CLIENT_AT OK" if ok else "❌ FAILURES ABOVE")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
