#!/usr/bin/env python3
"""State convergence for interactive rows (report §11: F3/F4/F6/F7).

The defect class is "three copies of one state (memory / Room cache / server) that converge only
through a transient broadcast". Each assertion below closes one of the holes:

  F6  a resolution that arrives **before** its card row must not be dropped      -> buffered
  F3  the card re-broadcast must be the **whole row** (text/meta/msg_id/at)      -> nothing erased
  F7  the resolution must remember what the command did (`result_text`)          -> re-entry useful
  F4  a client that missed the broadcast can ask: `POST /api/v1/messages/meta-check`

    ~/hermes_space/hermeslink/.venv/bin/python ~/hermes_space/hermeslink/gw/tests/convergence_test.py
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
NODE = f"conv-probe-{RUN}"
PROFILE = f"conv-probe-{RUN}"
SESSION = f"sk-conv-{RUN}"
CARD_ID = f"card-conv-{RUN}"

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


def rest(path, app_tok, payload=None):
    req = urllib.request.Request(
        f"{BASE}{path}",
        data=json.dumps(payload).encode() if payload is not None else None,
        headers={"Authorization": f"Bearer {app_tok}", "Content-Type": "application/json"},
        method="POST" if payload is not None else "GET",
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.loads(resp.read())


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
            "op": "hello", "profiles": [{"node": NODE, "profile": PROFILE}], "since_seq": 0, "client_id": "conv-test",
        }))
        await collect(app, 1.0)

        # ---- F6: resolution first, card second ------------------------------------------
        await node.send_str(json.dumps({
            "op": "approval.resolved", "session_key": SESSION, "choice": "once",
            "resolved": 1, "result_text": "exit 0",
        }))
        await collect(app, 1.0)  # nothing should be broadcast yet
        await node.send_str(json.dumps({
            "op": "approval", "target": {"profile": PROFILE},
            "session_key": SESSION, "subkind": "exec", "command": "ls -al",
            "description": "list files", "text": "",
        }))
        frames = await collect(app, 3.0)
        card = next((f for f in frames if f.get("op") in ("approval", "message")), None)
        meta = (card or {}).get("meta") or {}
        check("F6: buffered resolution applied when the card row lands",
              meta.get("resolved_choice") == "once", str(meta)[:140])
        check("F7: the stored resolution remembers the result text",
              meta.get("result_text") == "exit 0", str(meta.get("result_text")))
        appr_seq = (card or {}).get("seq")

        # ---- F3: card re-broadcast carries the whole row --------------------------------
        await node.send_str(json.dumps({
            "op": "card", "target": {"profile": PROFILE}, "card_id": CARD_ID,
            "subkind": "choice", "title": "Pick a path", "text": "Choose one",
            "options": [{"value": "a", "label": "A"}, {"value": "b", "label": "B"}],
        }))
        frames = await collect(app, 3.0)
        card_frame = next((f for f in frames if f.get("op") == "card"), None)
        card_seq = (card_frame or {}).get("seq")

        await node.send_str(json.dumps({
            "op": "card.resolved", "card_id": CARD_ID, "value": "b", "ok": True,
            "result_text": "switched to B",
        }))
        frames = await collect(app, 3.0)
        resolved = next(
            (f for f in frames
             if f.get("op") == "message" and f.get("kind") == "card"
             and (f.get("meta") or {}).get("resolved_value") == "b"),
            None,
        )
        check("F3: resolved card is re-broadcast", resolved is not None)
        check("F3: the re-broadcast keeps the card text", (resolved or {}).get("text") == "Choose one",
              repr((resolved or {}).get("text")))
        check("F3: the re-broadcast keeps msg_id", bool((resolved or {}).get("msg_id")),
              str((resolved or {}).get("msg_id")))
        check("F3: the re-broadcast carries a timestamp", bool((resolved or {}).get("at")),
              str((resolved or {}).get("at")))

        # ---- F4: a client that missed the broadcast can ask ----------------------------
        rows = rest("/api/v1/messages/meta-check", app_tok, {
            "seqs": [card_seq, appr_seq],
        })["rows"]
        by_seq = {r["seq"]: r for r in rows}
        card_meta = by_seq.get(card_seq, {}).get("meta") or {}
        appr_meta = by_seq.get(appr_seq, {}).get("meta") or {}
        if isinstance(card_meta, str):
            card_meta = json.loads(card_meta)
        if isinstance(appr_meta, str):
            appr_meta = json.loads(appr_meta)
        check("F4: meta-check returns the resolved card",
              card_meta.get("resolved_value") == "b", str(card_meta)[:120])
        check("F4: meta-check returns the resolved approval",
              appr_meta.get("resolved_choice") == "once", str(appr_meta)[:120])

        await app.close()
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
    print("\n", "✅ CONVERGENCE OK" if ok else "❌ FAILURES ABOVE")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
