#!/usr/bin/env python3
"""A node can ask "did MY message land?" — and only about its own rows (story #48).

The gateway used to answer `/api/v1/messages` with app identity only, so a node carrying its own
``nk.*`` credential got 401 and could not tell whether a frame it just sent actually stored. This
endpoint (``GET /api/v1/node/messages/lookup``) takes node identity and answers from that node's
rows alone: another node's msg_id and a non-existent msg_id are both a plain 404, because "exists
but not yours" is itself a leak.

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/node_msg_lookup_test.py

Needs the gateway up. Uses two throwaway nodes (to prove cross-node scoping) and removes
everything it created.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path
from urllib import request as urlrequest
from urllib.error import HTTPError
from urllib.parse import urlencode

import aiohttp
import devhost

BASE_HTTP = os.environ.get("HERMESLINK_GW_BASE", "http://127.0.0.1:9890")
BASE_WS = BASE_HTTP.replace("http://", "ws://").replace("https://", "wss://")
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")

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


def http_get(path: str, params: dict, token: str) -> tuple[int, dict]:
    url = BASE_HTTP + path + "?" + urlencode(params)
    req = urlrequest.Request(url, headers={"Authorization": f"Bearer {token}"})
    try:
        with urlrequest.urlopen(req, timeout=20) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except HTTPError as exc:
        try:
            body = json.loads(exc.read() or b"{}")
        except Exception:
            body = {}
        return exc.code, body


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
    app_token = cfg["HERMESLINK_APP_TOKEN"]
    run = str(int(time.time()))
    # Same profile name on BOTH nodes on purpose: scoping must hold even when the profile name
    # collides (every node has a "default"), which is the crosstalk case this endpoint guards.
    node_a = f"lookup-a-{run}"
    node_b = f"lookup-b-{run}"
    profile = f"lookup-{run}"
    msg_a = f"lookup-msg-a-{run}"
    msg_b = f"lookup-msg-b-{run}"
    tok_a = devhost.node_credential(node_a)
    tok_b = devhost.node_credential(node_b)

    acks_a: list[dict] = []
    acks_b: list[dict] = []
    async with aiohttp.ClientSession() as session:
        ws_a = await session.ws_connect(
            f"{BASE_WS}/node", headers={"Authorization": f"Bearer {tok_a}"}, heartbeat=None
        )
        await ws_a.send_str(json.dumps({
            "op": "hello", "protocol": 1, "node": node_a, "profiles": [profile], "since_seq": 0,
        }))
        ws_b = await session.ws_connect(
            f"{BASE_WS}/node", headers={"Authorization": f"Bearer {tok_b}"}, heartbeat=None
        )
        await ws_b.send_str(json.dumps({
            "op": "hello", "protocol": 1, "node": node_b, "profiles": [profile], "since_seq": 0,
        }))

        async def reader_a():
            async for m in ws_a:
                if m.type == aiohttp.WSMsgType.TEXT:
                    acks_a.append(json.loads(m.data))

        async def reader_b():
            async for m in ws_b:
                if m.type == aiohttp.WSMsgType.TEXT:
                    acks_b.append(json.loads(m.data))

        ta = asyncio.create_task(reader_a())
        tb = asyncio.create_task(reader_b())
        await wait_for(lambda: next((a for a in acks_a if a.get("op") == "hello.ack"), None),
                       10, "node A hello.ack")
        await wait_for(lambda: next((a for a in acks_b if a.get("op") == "hello.ack"), None),
                       10, "node B hello.ack")

        # Store one row per node, each with a known msg_id + the acked seq.
        await ws_a.send_str(json.dumps({
            "op": "message", "target": {"profile": profile}, "msg_id": msg_a, "text": "probe A",
        }))
        await ws_b.send_str(json.dumps({
            "op": "message", "target": {"profile": profile}, "msg_id": msg_b, "text": "probe B",
        }))
        ack_a = await wait_for(
            lambda: next((a for a in acks_a if a.get("op") == "ack" and a.get("msg_id") == msg_a), None),
            10, "ack for node A's message",
        )
        ack_b = await wait_for(
            lambda: next((a for a in acks_b if a.get("op") == "ack" and a.get("msg_id") == msg_b), None),
            10, "ack for node B's message",
        )
        seq_a = int(ack_a.get("seq") or 0)
        seq_b = int(ack_b.get("seq") or 0)
        check("both probe messages stored", seq_a > 0 and seq_b > 0, f"seqA={seq_a} seqB={seq_b}")

        # ① node A looks up its own msg_id → 200 with the acked seq.
        code, body = http_get("/api/v1/node/messages/lookup",
                              {"msg_id": msg_a, "profile": profile}, tok_a)
        check("① own msg_id → 200 with correct seq",
              code == 200 and body.get("seq") == seq_a,
              f"{code} {json.dumps(body, ensure_ascii=False)[:160]}")

        # ② node A looks up node B's msg_id (same profile name) → 404, not 403.
        code, body = http_get("/api/v1/node/messages/lookup",
                              {"msg_id": msg_b, "profile": profile}, tok_a)
        check("② another node's msg_id → 404", code == 404, f"{code}")

        # ③ the app token is not a node credential → 401.
        code, body = http_get("/api/v1/node/messages/lookup",
                              {"msg_id": msg_a, "profile": profile}, app_token)
        check("③ app token → 401", code == 401, f"{code}")

        # ④ a msg_id that does not exist → 404.
        code, body = http_get("/api/v1/node/messages/lookup",
                              {"msg_id": f"no-such-{run}", "profile": profile}, tok_a)
        check("④ nonexistent msg_id → 404", code == 404, f"{code}")

        await ws_a.close()
        await ws_b.close()
        ta.cancel()
        tb.cancel()

    # Cleanup: rows, profiles, nodes for both throwaway nodes (text only, no media).
    await asyncio.sleep(0.8)
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    import asyncpg

    conn = await asyncpg.connect(cfg["HERMESLINK_DB_URL"])
    try:
        for nid in (node_a, node_b):
            await conn.execute("DELETE FROM messages WHERE node_id = $1", nid)
            await conn.execute("DELETE FROM profiles WHERE node_id = $1", nid)
            await conn.execute("DELETE FROM nodes WHERE node_id = $1", nid)
    finally:
        await conn.close()
    print("cleanup: probe rows, profiles and nodes removed")

    ok = all(results)
    print("\n", "✅ NODE MSG LOOKUP OK" if ok else "❌ FAILURES ABOVE")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
