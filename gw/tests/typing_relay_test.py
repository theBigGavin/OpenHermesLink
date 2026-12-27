#!/usr/bin/env python3
"""Typing frames: ephemeral, profile-scoped, never stored.

The App shows "the agent is working" from these frames, so two things have to be true:

  * a node's ``op=typing`` reaches every App client watching that profile — and only that
    profile (a typing hint in another chat is noise the user cannot act on);
  * **nothing is persisted**: no row, no seq, nothing replayed on a cold start. A typing hint
    that lands in history would show up as a phantom empty message forever.

    ~/hermes_space/hermeslink/.venv/bin/python ~/hermes_space/hermeslink/gw/tests/typing_relay_test.py

Uses a throwaway node/profile namespace and deletes its rows at the end (AGENTS §11.7.1).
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
NODE = f"typing-probe-{RUN}"
PROFILE = f"typing-probe-{RUN}"
OTHER = f"typing-probe-{RUN}-other"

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
    """Next frame whose op is in `want`; skips presence/ack noise (see card_flow_test)."""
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
    node_tok = devhost.node_credential(NODE)
    app_tok = env.get("HERMESLINK_APP_TOKEN", "")
    if not node_tok or not app_tok:
        print("!! tokens missing from the env file")
        return 1

    async with aiohttp.ClientSession() as session:
        ws = await session.ws_connect(
            BASE.replace("http", "ws") + "/node",
            headers={"Authorization": f"Bearer {node_tok}"}, heartbeat=30,
        )
        await ws.send_str(json.dumps({
            "op": "hello", "protocol": 1, "node": NODE,
            "profiles": [PROFILE], "since_seq": 0,
        }))
        await recv_op(ws, {"hello.ack"})
        check("node handshake", True)

        app_ws = await session.ws_connect(
            BASE.replace("http", "ws") + "/app",
            headers={"Authorization": f"Bearer {app_tok}"},
        )
        await app_ws.send_str(json.dumps({
            "op": "hello", "profiles": [{"node": NODE, "profile": PROFILE}], "since_seq": 0, "client_id": "typing-test",
        }))
        await recv_op(app_ws, {"hello.ack"})

        # A client watching a different profile must not be bothered.
        other_ws = await session.ws_connect(
            BASE.replace("http", "ws") + "/app",
            headers={"Authorization": f"Bearer {app_tok}"},
        )
        await other_ws.send_str(json.dumps({
            "op": "hello", "profiles": [{"node": NODE, "profile": OTHER}], "since_seq": 0, "client_id": "typing-test-2",
        }))
        await recv_op(other_ws, {"hello.ack"})

        await ws.send_str(json.dumps({
            "op": "typing", "target": {"profile": PROFILE}, "active": True,
        }))
        frame = await recv_op(app_ws, {"typing"})
        check("app on the profile gets typing active=true",
              frame.get("active") is True and frame.get("profile") == PROFILE,
              f"{frame.get('profile')} active={frame.get('active')}")
        check("typing frame carries no seq", frame.get("seq") in (None, 0), str(frame.get("seq")))

        try:
            stray = await recv_op(other_ws, {"typing"}, timeout=2)
            check("other profile gets nothing", False, str(stray)[:100])
        except TimeoutError:
            check("other profile gets nothing", True)

        await ws.send_str(json.dumps({
            "op": "typing", "target": {"profile": PROFILE}, "active": False,
        }))
        frame = await recv_op(app_ws, {"typing"})
        check("active=false clears it", frame.get("active") is False, str(frame.get("active")))

        req = urllib.request.Request(
            f"{BASE}/api/v1/messages?profile={PROFILE}&node={NODE}&since_seq=0&limit=50",
            headers={"Authorization": f"Bearer {app_tok}"},
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            hist = json.loads(resp.read())
        check("nothing was stored (no history row, no cold-start phantom)",
              hist["messages"] == [], f"{len(hist['messages'])} rows")

        for sock in (app_ws, other_ws, ws):
            await sock.close()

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
    print("\n", "✅ TYPING RELAY OK" if ok else "❌ FAILURES ABOVE")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
