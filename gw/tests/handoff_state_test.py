#!/usr/bin/env python3
"""Handoff state is session-level and server-authoritative (not per-device).

The App's banner used to be a local memory Map per phone: one device completing a handoff left
the banner up on another, and two devices could both fire the sequence. Now the gateway owns a
`handoff_state` row (pending -> running -> resolved) and every device reads the same truth.

Asserts:
  * a node's compression-blocked warning raises `handoff.alert` on every App client for that
    profile (and ONLY that profile);
  * quoting the sentence in a normal message does NOT raise it (false-positive guard);
  * /api/v1/handoff/start is a CAS: exactly one device wins (started=True), the rest get False;
  * /api/v1/handoff/resolve clears it, and contacts carry the state for cold-start recovery.

    ~/hermes_space/hermeslink/.venv/bin/python ~/hermes_space/hermeslink/gw/tests/handoff_state_test.py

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
NODE = f"handoff-probe-{RUN}"
PROFILE = f"handoff-probe-{RUN}"
OTHER = f"handoff-probe-{RUN}-other"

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


async def conn_backdate(db, profile: str, minutes: int = 20) -> None:
    """Age a handoff claim past the 15-minute lease, as if the owner died that long ago."""
    await db.execute(
        "UPDATE handoff_state SET updated_at = now() - make_interval(mins => $1) "
        "WHERE profile = $2",
        minutes, profile,
    )


WARNING = (
    "⚠ Context is over the compression threshold (~503,000 tokens >= 500,000) "
    "but compression is currently blocked (cooldown). The model may stop responding. "
    "Run /new to start a fresh session or /compress to retry immediately."
)
QUOTE = (
    "FYI the warning text says 'compression is currently blocked' — quoting it must not "
    "raise the handoff banner."
)


async def main():
    env = tokens()
    node_tok = devhost.node_credential(NODE)
    app_tok = env.get("HERMESLINK_APP_TOKEN", "")
    if not node_tok or not app_tok:
        print("!! tokens missing from the env file")
        return 1

    async with aiohttp.ClientSession() as session:
        # One node publishing PROFILE and OTHER.
        ws = await session.ws_connect(
            BASE.replace("http", "ws") + "/node",
            headers={"Authorization": f"Bearer {node_tok}"}, heartbeat=30,
        )
        await ws.send_str(json.dumps({
            "op": "hello", "protocol": 1, "node": NODE,
            "profiles": [PROFILE, OTHER], "since_seq": 0,
        }))
        await recv_op(ws, {"hello.ack"})

        # Two App clients: one watching PROFILE, one watching OTHER.
        app = await session.ws_connect(
            BASE.replace("http", "ws") + "/app",
            headers={"Authorization": f"Bearer {app_tok}"},
        )
        await app.send_str(json.dumps({
            "op": "hello", "profiles": [{"node": NODE, "profile": PROFILE}], "since_seq": 0, "client_id": "handoff-a",
        }))
        await recv_op(app, {"hello.ack"})

        other = await session.ws_connect(
            BASE.replace("http", "ws") + "/app",
            headers={"Authorization": f"Bearer {app_tok}"},
        )
        await other.send_str(json.dumps({
            "op": "hello", "profiles": [{"node": NODE, "profile": OTHER}], "since_seq": 0, "client_id": "handoff-b",
        }))
        await recv_op(other, {"hello.ack"})

        # 1) A quote must NOT raise the banner.
        await ws.send_str(json.dumps({
            "op": "message", "target": {"profile": PROFILE}, "msg_id": f"q-{RUN}", "text": QUOTE,
        }))
        await recv_op(app, {"message"})
        try:
            stray = await recv_op(app, {"handoff.alert"}, timeout=2)
            check("quoting the warning does not raise handoff.alert", False, str(stray)[:100])
        except TimeoutError:
            check("quoting the warning does not raise handoff.alert", True)

        # 2) The real warning raises handoff.alert on the profile's client.
        await ws.send_str(json.dumps({
            "op": "message", "target": {"profile": PROFILE}, "msg_id": f"w-{RUN}", "text": WARNING,
        }))
        frame = await recv_op(app, {"handoff.alert"})
        check("warning raises handoff.alert", frame.get("profile") == PROFILE, str(frame.get("profile")))

        # ...and not on the other profile's client.
        try:
            stray = await recv_op(other, {"handoff.alert"}, timeout=2)
            check("other profile gets no handoff.alert", False, str(stray)[:100])
        except TimeoutError:
            check("other profile gets no handoff.alert", True)

        # 3) CAS: first start wins, second loses.
        def start(profile):
            req = urllib.request.Request(
                f"{BASE}/api/v1/handoff/start",
                data=json.dumps({"profile": profile}).encode(),
                headers={"Authorization": f"Bearer {app_tok}", "Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                return json.loads(resp.read())

        first = start(PROFILE)
        second = start(PROFILE)
        check("first start wins", first.get("started") is True, str(first))
        check("second start loses (CAS)", second.get("started") is False, str(second))

        # 4) The running broadcast reaches the profile's client.
        running = await recv_op(app, {"handoff.running"})
        check("handoff.running broadcast", running.get("profile") == PROFILE, str(running.get("profile")))

        # 5) contacts carry the state (running) for cold-start recovery.
        req = urllib.request.Request(
            f"{BASE}/api/v1/contacts",
            headers={"Authorization": f"Bearer {app_tok}"},
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            contacts = json.loads(resp.read())["contacts"]
        row = next((c for c in contacts if c["profile"] == PROFILE), None)
        check("contacts carry handoff_state=running",
              row is not None and row.get("handoff_state") == "running",
              str(row.get("handoff_state") if row else None))

        # 6) resolve clears it everywhere.
        req = urllib.request.Request(
            f"{BASE}/api/v1/handoff/resolve",
            data=json.dumps({"profile": PROFILE}).encode(),
            headers={"Authorization": f"Bearer {app_tok}", "Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            json.loads(resp.read())
        resolved = await recv_op(app, {"handoff.resolved"})
        check("handoff.resolved broadcast", resolved.get("profile") == PROFILE, str(resolved.get("profile")))

        req = urllib.request.Request(
            f"{BASE}/api/v1/contacts",
            headers={"Authorization": f"Bearer {app_tok}"},
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            contacts = json.loads(resp.read())["contacts"]
        row = next((c for c in contacts if c["profile"] == PROFILE), None)
        check("contacts carry handoff_state=resolved",
              row is not None and row.get("handoff_state") == "resolved",
              str(row.get("handoff_state") if row else None))

        # 7) Claim lease: a dead owner must not brick the chat (owner report: 认领端死了，
        #    他端永久「他端处理中」，压缩彻底卡死). Backdate the claim beyond the lease and
        #    a new start must WIN the take-over.
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
        import asyncpg

        db = await asyncpg.connect(env["HERMESLINK_DB_URL"])
        try:
            await ws.send_str(json.dumps({
                "op": "message", "target": {"profile": PROFILE}, "node": NODE,
                "text": WARNING, "msg_id": f"handoff-warn2-{RUN}",
            }))
            await asyncio.sleep(1.0)  # warning -> pending again after the resolve
            won = start(PROFILE)
            check("re-warn then start wins", won.get("started") is True, str(won))

            await conn_backdate(db, PROFILE)
            won2 = start(PROFILE)
            check("stale claim is take-over-able (lease)", won2.get("started") is True, str(won2))

            # 8) Read-time degradation + re-fire protection: backdate again, re-fire the
            #    warning — it must NOT refresh the claim's clock, and contacts must read
            #    the stale running as actionable pending.
            await conn_backdate(db, PROFILE)
            await ws.send_str(json.dumps({
                "op": "message", "target": {"profile": PROFILE}, "node": NODE,
                "text": WARNING, "msg_id": f"handoff-warn3-{RUN}",
            }))
            await asyncio.sleep(1.0)
            req = urllib.request.Request(
                f"{BASE}/api/v1/contacts",
                headers={"Authorization": f"Bearer {app_tok}"},
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                contacts = json.loads(resp.read())["contacts"]
            row = next((c for c in contacts if c["profile"] == PROFILE), None)
            check("stale running reads as pending; re-fired warning did not refresh it",
                  row is not None and row.get("handoff_state") == "pending",
                  str(row.get("handoff_state") if row else None))
        finally:
            await db.close()

        # Leave nothing claimed behind.
        req = urllib.request.Request(
            f"{BASE}/api/v1/handoff/resolve",
            data=json.dumps({"profile": PROFILE}).encode(),
            headers={"Authorization": f"Bearer {app_tok}", "Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            json.loads(resp.read())

        for sock in (app, other, ws):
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
            await conn.execute("DELETE FROM handoff_state WHERE profile = $1", PROFILE)
        print(f"cleanup: rows for {NODE} deleted")
    finally:
        await store.close()

    ok = all(results)
    print("\n", "✅ HANDOFF STATE OK" if ok else "❌ FAILURES ABOVE")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
