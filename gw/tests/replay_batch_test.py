#!/usr/bin/env python3
"""Replay batching: one frame per profile, capped, and a persisted cursor means no storm.

Report §8-④. The cold-start storm had two halves and both are asserted here:

  * a fresh App (`since_seq=0`) must get **one** `replay` frame per profile, not 200 `message`
    frames, and that frame must carry no more than REPLAY_LIMIT rows;
  * an App that already holds rows (`since_seq=<max>`) must get **no** replay frame at all —
    that is what the App now sends on every start, because its cursor lives in Room.

    ~/hermes_space/hermeslink/.venv/bin/python ~/hermes_space/hermeslink/gw/tests/replay_batch_test.py

Seeds rows straight into the store under a throwaway profile (no agent session, nothing routed)
and deletes them at the end (AGENTS §11.7.1).
"""

import asyncio
import json
import os
import sys
import time
from pathlib import Path

import aiohttp
import devhost

BASE = os.environ.get("HERMESLINK_GW_BASE", "http://127.0.0.1:9890")
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
RUN = str(int(time.time()))
NODE = f"replay-probe-{RUN}"
PROFILE = f"replay-probe-{RUN}"
SEED = 120  # more than the cap, so "capped" is actually exercised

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


async def drain(ws, seconds=2.5):
    """Every frame that arrives within `seconds`."""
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
    if not app_tok:
        print("!! app token missing from the env file")
        return 1

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from hermeslink_gateway.store import Store

    store = Store(env.get("HERMESLINK_DB_URL", ""))
    await store.connect()
    try:
        # ---- seed: N rows for one throwaway profile -----------------------------------
        await store.upsert_node(NODE, "test", [PROFILE])
        seqs = []
        for i in range(SEED):
            seq = await store.add_node_message(NODE, PROFILE, f"backlog {i}")
            seqs.append(seq)
        newest = max(seqs)
        print(f"seeded {SEED} rows into {PROFILE} (seq {min(seqs)}..{newest})")

        async with aiohttp.ClientSession() as session:
            # ---- 1. fresh client: since_seq=0 -------------------------------------
            ws = await session.ws_connect(
                BASE.replace("http", "ws") + "/app",
                headers={"Authorization": f"Bearer {app_tok}"},
            )
            await ws.send_str(json.dumps({
                "op": "hello", "profiles": [{"node": NODE, "profile": PROFILE}], "since_seq": 0, "client_id": "replay-test",
            }))
            frames = await drain(ws, 3.0)
            replays = [f for f in frames if f.get("op") == "replay"]
            per_row = [f for f in frames if f.get("op") == "message"]
            check("fresh client gets exactly one replay frame per profile", len(replays) == 1,
                  f"{len(replays)} replay / {len(per_row)} message frames")
            rows = (replays[0].get("messages") if replays else []) or []
            limit = int(os.environ.get("HERMESLINK_REPLAY_LIMIT", "50"))
            check(f"replay is capped at REPLAY_LIMIT ({limit})", 0 < len(rows) <= limit,
                  f"{len(rows)} rows")
            check("replay frame says there is more", bool(replays and replays[0].get("more")))
            check("replay rows are the NEWEST ones, ascending",
                  bool(rows) and rows[-1]["seq"] == newest
                  and [r["seq"] for r in rows] == sorted(r["seq"] for r in rows),
                  f"last={rows[-1]['seq'] if rows else None} newest={newest}")
            check("replay carries meta/attachments keys", all(
                "attachments" in r and "meta" in r for r in rows))
            await ws.close()

            # ---- 2. client that already holds everything ---------------------------
            ws2 = await session.ws_connect(
                BASE.replace("http", "ws") + "/app",
                headers={"Authorization": f"Bearer {app_tok}"},
            )
            await ws2.send_str(json.dumps({
                "op": "hello", "profiles": [{"node": NODE, "profile": PROFILE}], "since_seq": newest,
                "client_id": "replay-test-2",
            }))
            frames = await drain(ws2, 2.0)
            check("up-to-date cursor gets no replay at all",
                  not [f for f in frames if f.get("op") == "replay"],
                  f"{len(frames)} frames")
            # A live message must still arrive as a normal single frame — through the real node
            # path, because a store-level insert does not broadcast (only the node WS does).
            node_tok = devhost.node_credential(NODE)
            node_ws = await session.ws_connect(
                BASE.replace("http", "ws") + "/node",
                headers={"Authorization": f"Bearer {node_tok}"}, heartbeat=30,
            )
            await node_ws.send_str(json.dumps({
                "op": "hello", "protocol": 1, "node": NODE,
                "profiles": [PROFILE], "since_seq": 0,
            }))
            await drain(node_ws, 1.0)
            await node_ws.send_str(json.dumps({
                "op": "message", "target": {"profile": PROFILE},
                "msg_id": f"live-{RUN}", "text": "live one",
            }))
            frames = await drain(ws2, 3.0)
            live = [f for f in frames if f.get("op") == "message"]
            check("live messages still arrive as single frames", len(live) == 1,
                  f"{len(frames)} frames, ops={[f.get('op') for f in frames]}")
            await node_ws.close()
            await ws2.close()
    finally:
        async with store.pool.acquire() as conn:
            await conn.execute("DELETE FROM messages WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM profiles WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM nodes WHERE node_id = $1", NODE)
        await store.close()
        print(f"cleanup: rows for {NODE} deleted")

    ok = all(results)
    print("\n", "✅ REPLAY BATCHING OK" if ok else "❌ FAILURES ABOVE")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
