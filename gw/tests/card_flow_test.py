#!/usr/bin/env python3
"""Rich-card round trip: node publishes a card, app taps it, node resolves, all devices heal.

This exercises the protocol the app renders, without needing a live Hermes agent:

  fake node --op=card--> gateway --> stored as kind='card', broadcast
  test      --POST /api/v1/card--> gateway --op=card.resolve--> fake node
  fake node --op=card.resolved--> gateway --> meta stamped, row re-broadcast

Asserts both directions and that a second tap is refused (409) once resolved.

    ~/hermes_space/hermeslink/.venv/bin/python ~/hermes_space/hermeslink/gw/tests/card_flow_test.py
"""

import asyncio
import json
import os
import sys
import time
import uuid
from pathlib import Path

import aiohttp
import devhost

BASE = os.environ.get("HERMESLINK_GW_BASE", "http://127.0.0.1:9890")
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
RUN = str(int(time.time()))
NODE = f"card-probe-{RUN}"
PROFILE = f"card-probe-{RUN}"

results = []


def check(label, ok, detail=""):
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}")


async def recv_op(ws, want, timeout=10, match=None):
    """Next frame whose op is in `want` (and, if given, passes `match`).

    Both sockets also receive frames this test did not ask for: `presence` when a node comes
    online, `ack` for app messages, and replayed history on hello. Reading exactly one frame
    per step makes the whole test depend on that interleaving — it passed for weeks and then
    started failing on a presence frame the moment another node connected first. Skip them.
    """
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    last = None
    while loop.time() < deadline:
        remain = max(0.05, deadline - loop.time())
        try:
            msg = await asyncio.wait_for(ws.receive(), remain)
        except asyncio.TimeoutError:
            break
        try:
            frame = json.loads(msg.data)
        except Exception:
            continue
        last = frame
        if frame.get("op") in want and (match is None or match(frame)):
            return frame
    raise TimeoutError(f"wanted {want}, last frame: {str(last)[:160]}")


def tokens():
    out = {}
    for line in ENV_FILE.read_text().splitlines():
        if "=" in line and line.startswith("HERMESLINK_"):
            k, v = line.split("=", 1)
            out[k] = v.strip()
    return out


async def main():
    env = tokens()
    node_tok = devhost.node_credential(NODE)
    app_tok = env.get("HERMESLINK_APP_TOKEN", "")
    if not node_tok or not app_tok:
        print("!! tokens missing from the env file")
        return 1

    async with aiohttp.ClientSession() as session:
        # ---- fake node connects ------------------------------------------------
        ws = await session.ws_connect(
            BASE.replace("http", "ws") + "/node",
            headers={"Authorization": f"Bearer {node_tok}"},
            heartbeat=30,
        )
        await ws.send_str(json.dumps({
            "op": "hello", "protocol": 1, "node": NODE,
            "profiles": [PROFILE], "since_seq": 0,
        }))
        ack = await recv_op(ws, {"hello.ack"})
        check("node handshake", ack.get("op") == "hello.ack", str(ack.get("op")))

        # ---- app socket, to see the broadcast ---------------------------------
        app_ws = await session.ws_connect(
            BASE.replace("http", "ws") + "/app",
            headers={"Authorization": f"Bearer {app_tok}"},
        )
        await app_ws.send_str(json.dumps({
            "op": "hello", "profiles": [{"node": NODE, "profile": PROFILE}], "since_seq": 0, "client_id": "card-test",
        }))
        await recv_op(app_ws, {"hello.ack"})

        # ---- node publishes a model card --------------------------------------
        card_id = uuid.uuid4().hex[:16]
        await ws.send_str(json.dumps({
            "op": "card", "target": {"profile": PROFILE}, "card_id": card_id,
            "subkind": "model", "title": "Choose a model", "text": "Current: a · p",
            "options": [],
            "payload": {"current_model": "a", "current_provider": "p",
                        "providers": [{"provider": "p", "label": "P", "models": [{"model": "a", "current": True}]}]},
        }))

        frame = await recv_op(app_ws, {"card"})
        check("app receives the card live", frame.get("op") == "card", str(frame.get("op")))
        check("card carries its option payload", frame.get("meta", {}).get("card_id") == card_id)
        seq = frame.get("seq")

        # ---- app taps it -------------------------------------------------------
        async with session.post(
            f"{BASE}/api/v1/card", json={"card_id": card_id, "value": "p|b"},
            headers={"Authorization": f"Bearer {app_tok}"},
        ) as resp:
            body = await resp.json()
            check("POST /api/v1/card accepted", resp.status == 200 and body.get("ok") is True,
                  f"{resp.status} {body}")

        resolve = await recv_op(ws, {"card.resolve"})
        check("node receives card.resolve with the value",
              resolve.get("op") == "card.resolve" and resolve.get("value") == "p|b", str(resolve))

        # ---- node reports completion ------------------------------------------
        await ws.send_str(json.dumps({
            "op": "card.resolved", "card_id": card_id, "value": "p|b",
            "ok": True, "result_text": "Switched to b",
        }))
        healed = await recv_op(app_ws, {"message"},
                              match=lambda f: (f.get("meta") or {}).get("card_id") == card_id)
        meta = healed.get("meta") or {}
        check("app is re-broadcast the resolved card",
              healed.get("op") == "message" and meta.get("resolved_value") == "p|b", str(meta)[:120])
        check("result text rides along", meta.get("result_text") == "Switched to b", str(meta.get("result_text")))

        # ---- a second tap must be refused -------------------------------------
        async with session.post(
            f"{BASE}/api/v1/card", json={"card_id": card_id, "value": "p|c"},
            headers={"Authorization": f"Bearer {app_tok}"},
        ) as resp:
            check("second tap refused (already resolved)", resp.status == 409, str(resp.status))

        # ---- cold start replays it with the resolution intact -----------------
        app_ws2 = await session.ws_connect(
            BASE.replace("http", "ws") + "/app",
            headers={"Authorization": f"Bearer {app_tok}"},
        )
        await app_ws2.send_str(json.dumps({
            "op": "hello", "profiles": [{"node": NODE, "profile": PROFILE}], "since_seq": 0, "client_id": "card-test-2",
        }))
        await recv_op(app_ws2, {"hello.ack"})
        # Cold start now delivers the catch-up as one `replay` batch per profile (§8-④), so look
        # for the row inside that batch instead of waiting for a per-row `message` frame.
        replayed = None
        for _ in range(6):
            try:
                f = json.loads((await asyncio.wait_for(app_ws2.receive(), 5)).data)
            except Exception:
                break
            if f.get("op") == "replay":
                found = next((row for row in (f.get("messages") or []) if row.get("seq") == seq), None)
                if found is not None:
                    replayed = dict(found, op="message")
                    break
            elif f.get("seq") == seq:
                replayed = f
                break
        # Replay frames carry JSONB as a string (asyncpg), live frames as an object. The app
        # parses both; the test has to as well, or this assertion silently stops testing.
        rmeta = (replayed or {}).get("meta")
        if isinstance(rmeta, str):
            rmeta = json.loads(rmeta)
        check("replay keeps kind=card and its meta",
              bool(replayed) and replayed.get("kind") == "card"
              and (rmeta or {}).get("resolved_value") == "p|b",
              str(rmeta)[:120] if replayed else "not found")

        await app_ws.close()
        await app_ws2.close()
        await ws.close()

    # ---- cleanup -------------------------------------------------------------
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
    print("\n", "✅ CARD FLOW OK" if ok else "❌ FAILURES ABOVE")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
