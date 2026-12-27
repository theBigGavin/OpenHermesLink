#!/usr/bin/env python3
"""待决的过期必须对齐 Hermes 自己的窗口，且以 Hermes 为权威。

Owner's rule (2026-10-25): 待决要超时，对齐 hermes 的超时（应该以 hermes 为权威）。The node publishes
its deadline (`approvals.timeout`, default 300s, fail-closed) on the card as `expires_at_ms`; the
gateway must not invent a second window — it only refuses to keep calling the card pending past
that number, and stamps it `timeout` the first time anybody asks.

Asserts, against the live store:
  * a card past its deadline is NOT in /api/v1/pending and NOT counted in contacts.pending_approvals;
  * asking once stamps it (resolved_choice=timeout) — the read-time write-through, no sweeper;
  * a card with a future deadline stays pending and is untouched;
  * a card with NO deadline (older app/older node) is never expired — absence of the node's number
    must not turn into invented expiry.

    ~/hermes_space/hermeslink/.venv/bin/python ~/hermes_space/hermeslink/gw/tests/approval_expiry_test.py
"""

import asyncio
import json
import os
import sys
import time
import urllib.request
from pathlib import Path

import asyncpg
import aiohttp
import devhost

BASE = os.environ.get("HERMESLINK_GW_BASE", "http://127.0.0.1:9890")
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
RUN = str(int(time.time()))
NODE = f"expiry-probe-{RUN}"
PROFILE = f"expiry-probe-{RUN}"

results = []


def check(label, ok, detail=""):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def tokens():
    out = {}
    for line in ENV_FILE.read_text().splitlines():
        if "=" in line and line.startswith("HERMESLINK_"):
            k, v = line.split("=", 1)
            out[k] = v.strip()
    return out


def get(path, token):
    req = urllib.request.Request(f"{BASE}{path}", headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read())


async def node_send(token, frames):
    async with aiohttp.ClientSession() as session:
        async with session.ws_connect(
            BASE.replace("http", "ws") + "/node",
            headers={"Authorization": f"Bearer {token}"},
        ) as ws:
            await ws.send_str(json.dumps({
                "op": "hello", "protocol": 1, "node": NODE,
                "profiles": [PROFILE], "since_seq": 0,
            }))
            await asyncio.sleep(0.4)
            for frame in frames:
                await ws.send_str(json.dumps(frame))
                await asyncio.sleep(0.35)
            await asyncio.sleep(0.6)


async def main():
    env = tokens()
    app_token = env["HERMESLINK_APP_TOKEN"]
    node_token = devhost.node_credential(NODE)
    now_ms = int(time.time() * 1000)

    def approval(msg_id, expires_at_ms):
        return {
            "op": "approval", "target": {"profile": PROFILE},
            "node": NODE, "msg_id": msg_id,
            "session_key": f"{msg_id}-session",
            "command": "rm -rf /tmp/expiry-probe",
            "text": f"Approval required ({msg_id})",
            "subkind": "exec",
            "expires_at_ms": expires_at_ms,
            "actions": [{"label": "Approve once", "choice": "once", "style": "primary"},
                        {"label": "Deny", "choice": "deny", "style": "danger"}],
        }

    overdue = "expiry-overdue"
    future = "expiry-future"
    undated = "expiry-undated"
    frames = [
        approval(overdue, now_ms - 60_000),      # Hermes' window already closed
        approval(future, now_ms + 600_000),      # still open
        approval(undated, None),                 # no deadline published
    ]
    await node_send(node_token, frames)

    truth = get("/api/v1/pending", app_token)
    profiles = {i["profile"] for i in truth["items"]}
    texts = " ".join(i.get("text") or "" for i in truth["items"] if i["profile"] == PROFILE)
    check("the card past its deadline is gone from the queue", "expiry-overdue" not in texts,
          f"queue profiles={sorted(profiles)}")
    check("the open card is still there", "expiry-future" in texts)
    check("a card without a deadline is never expired", "expiry-undated" in texts)

    contacts = get("/api/v1/contacts", app_token)["contacts"]
    mine = [c for c in contacts if c["profile"] == PROFILE]
    check("the badge counts only the two live cards", mine and mine[0]["pending_approvals"] == 2,
          str([(c["profile"], c["pending_approvals"]) for c in mine]))

    url = [l.split("=", 1)[1].strip() for l in ENV_FILE.read_text().splitlines()
           if l.startswith("HERMESLINK_DB_URL=")][0]
    conn = await asyncpg.connect(url)
    try:
        rows = await conn.fetch(
            "select msg_id, meta from messages where node_id=$1 and profile=$2 order by seq", NODE, PROFILE)
        by_id = {r["msg_id"]: (json.loads(r["meta"]) if isinstance(r["meta"], str) else r["meta"])
                 for r in rows}
        check("the read-time pass stamped the overdue card",
              (by_id.get(overdue) or {}).get("resolved_choice") == "timeout",
              str((by_id.get(overdue) or {}).get("resolved_choice")))
        check("the open card is untouched",
              not (by_id.get(future) or {}).get("resolved_choice"))
        check("the undated card is untouched",
              not (by_id.get(undated) or {}).get("resolved_choice"))
        # Second read must not re-stamp or flip anything else.
        get("/api/v1/pending", app_token)
        again = await conn.fetchval(
            "select count(*) from messages where node_id=$1 and profile=$2 "
            "and meta->>'resolved_choice'='timeout'", NODE, PROFILE)
        check("a second read changes nothing", again == 1, f"timeout rows={again}")
    finally:
        await conn.execute("delete from messages where node_id=$1", NODE)
        await conn.execute("delete from nodes where node_id=$1", NODE)
        await conn.close()

    print(f"\n{sum(results)}/{len(results)} passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
