#!/usr/bin/env python
"""Test the App's single WebSocket against the running gateway.

Proves the contract the App depends on:

  * ``/app`` rejects a bad token and accepts the app token;
  * ``hello``/``subscribe`` returns ``hello.ack`` and replays what the App missed;
  * a node reply and a tool audit arrive as pushed events (no polling);
  * presence changes are pushed when the node links/unlinks.

    ~/hermes_space/hermeslink/.venv/bin/python \
        ~/hermes_space/hermeslink/gw/tests/app_ws_test.py

Needs hermeslink-gw.service up. Uses a throwaway node link (so it does not disturb the real
one) and cleans its rows afterwards.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import aiohttp  # noqa: E402

from hermeslink_gateway.app import PROTOCOL_VERSION  # noqa: E402
import devhost

ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
BASE_WS = os.environ.get("HERMESLINK_GW_BASE", "http://127.0.0.1:9890").replace(
    "http://", "ws://").replace("https://", "wss://")


def env() -> dict:
    data = {}
    for line in ENV_FILE.read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            k, _, v = line.partition("=")
            data[k.strip()] = v.strip()
    return data


results: list[bool] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    """One assertion, in the `^PASS`/`^FAIL` shape the runner counts.

    The runner (run_device_gates.sh line 353, record_gate.py line 59) only counts lines that
    *start* with PASS/FAIL: this gate used to print `[7] … ✅` and nothing else, so every sweep
    recorded it as `pass=0` — green and red looked identical in gate_results.jsonl (measured
    2026-11-02 07:20 exit=0 passed=0, and 2026-11-03 08:35 exit=1 passed=0).
    """
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f" — {detail}" if detail else ""))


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
    node_id = f"ws-test-node-{run}"
    node_token = devhost.node_credential(node_id)
    profile = f"ws-{run}"
    events: list[dict] = []

    async with aiohttp.ClientSession() as session:
        # 1) bad token must be refused
        try:
            async with session.ws_connect(f"{BASE_WS}/app", headers={"Authorization": "Bearer nope"}):
                check("[1] /app rejects a bad token (401)", False, "handshake was accepted")
                return 1
        except aiohttp.WSServerHandshakeError as exc:
            check("[1] /app rejects a bad token (401)", exc.status == 401, f"status={exc.status}")

        # 2) app link subscribes
        app_ws = await session.ws_connect(
            f"{BASE_WS}/app", headers={"Authorization": f"Bearer {app_token}"}, heartbeat=None
        )
        await app_ws.send_str(json.dumps({"op": "hello", "profiles": [{"node": node_id, "profile": profile}], "since_seq": 0}))

        async def reader():
            async for msg in app_ws:
                if msg.type == aiohttp.WSMsgType.TEXT:
                    events.append(json.loads(msg.data))

        reader_task = asyncio.create_task(reader())
        ack = await wait_for(lambda: next((e for e in events if e["op"] == "hello.ack"), None),
                            10, "hello.ack")
        check("[2] hello.ack", True,
              f"protocol={ack['protocol']} profiles={ack['profiles']} nodes_online={ack['nodes_online']}")

        # 3) node links -> presence pushed
        node_ws = await session.ws_connect(
            f"{BASE_WS}/node", headers={"Authorization": f"Bearer {node_token}"}, heartbeat=None
        )
        await node_ws.send_str(json.dumps({
            "op": "hello", "protocol": PROTOCOL_VERSION, "node": node_id,
            "profiles": [profile], "since_seq": 0,
        }))
        presence = await wait_for(
            lambda: next((e for e in events if e["op"] == "presence" and e.get("node") == node_id), None),
            10, "presence online",
        )
        check("[3] presence pushed", True, f"node={presence['node']} online={presence['online']}")

        # 4) node replies + audits -> pushed to the app without polling
        await node_ws.send_str(json.dumps({
            "op": "message", "target": {"profile": profile}, "text": "reply over ws",
        }))
        await node_ws.send_str(json.dumps({
            "op": "audit", "target": {"profile": profile}, "tool_name": "terminal",
            "args": {"command": "echo ws"}, "result_summary": "ws",
        }))
        pushed = await wait_for(
            lambda: (next((e for e in events if e["op"] == "message" and e.get("text") == "reply over ws"), None)
                     and next((e for e in events if e["op"] == "audit" and e.get("tool_name") == "terminal"), None)),
            10, "message + audit pushes",
        )
        msg_event = next(e for e in events if e["op"] == "message" and e.get("text") == "reply over ws")
        audit_event = next(e for e in events if e["op"] == "audit" and e.get("tool_name") == "terminal")
        check("[4] pushed message", True, f"seq={msg_event['seq']} profile={msg_event['profile']}")
        check("[5] pushed audit", True,
              f"seq={audit_event['seq']} tool={audit_event['tool_name']} summary={audit_event['result_summary']!r}")

        # 5) node drops -> presence offline
        await node_ws.close()
        offline = await wait_for(
            lambda: next((e for e in events if e["op"] == "presence"
                          and e.get("node") == node_id and e["online"] is False), None),
            10, "presence offline",
        )
        check("[6] presence offline pushed", True, f"node={node_id}")

        # 7) replay: a *fresh* socket subscribing to this pair gets the backlog as one `replay`
        #    frame. Since 2026-11-03 a `subscribe` replays only the pairs that frame *adds*
        #    (app.py:2973-2986) — a new socket starts with an empty subscription set, so this pair
        #    counts as added. Re-subscribing on the SAME socket instead would legitimately replay
        #    nothing, and that is what this gate read as "red" during the 07:24 sweep.
        await app_ws.close()
        reader_task.cancel()
        events.clear()
        app_ws2 = await session.ws_connect(
            f"{BASE_WS}/app", headers={"Authorization": f"Bearer {app_token}"}, heartbeat=None
        )
        await app_ws2.send_str(json.dumps({"op": "subscribe", "profiles": [{"node": node_id, "profile": profile}], "since_seq": 0}))

        async def reader2():
            async for msg in app_ws2:
                if msg.type == aiohttp.WSMsgType.TEXT:
                    events.append(json.loads(msg.data))

        task2 = asyncio.create_task(reader2())
        # Since §8-④ the catch-up arrives as ONE `replay` frame per profile (a batch the client
        # applies in a single transaction), not as one `message` frame per row.
        batch = await wait_for(
            lambda: next((e for e in events if e["op"] == "replay"), None),
            10, "replayed backlog",
        )
        replayed = next((r for r in batch["messages"] if r["text"] == "reply over ws"), None)
        check("[7] backlog replay", replayed is not None,
              f"seq={(replayed or {}).get('seq')} text={(replayed or {}).get('text')!r} "
              f"({len(batch['messages'])} rows in one frame)")
        await app_ws2.close()
        task2.cancel()

    passed = sum(results)
    print(f"\n{passed}/{len(results)} passed")
    if passed != len(results):
        print("❌ APP WS FAILURES ABOVE")
        return 1
    print("✅ APP WS OK — one link carries replies, audits, presence and backlog")
    return 0


if __name__ == "__main__":
    try:
        code = asyncio.run(main())
    except Exception as exc:
        import traceback
        traceback.print_exc()
        # A wait_for timeout used to leave `passed=0 failed=0` in gate_results.jsonl (the 08:35
        # sweep reading): the record said "nothing failed" while the gate was red. One FAIL line
        # makes the dashboard and the record agree with the exit code.
        check("gate crashed", False, f"{type(exc).__name__}: {exc}")
        code = 1
    finally:
        # Drop every throwaway node this test ever created (it cleans up after itself so it
        # can be re-run without polluting the contact list).
        subprocess.run(
            ["docker", "exec", "hermeslink-pg", "psql", "-U", "hermeslink", "-d", devhost.db_name(), "-qc",
             "DELETE FROM messages WHERE node_id LIKE 'ws-test-node-%';"
             "DELETE FROM profiles WHERE node_id LIKE 'ws-test-node-%';"
             "DELETE FROM audit WHERE node_id LIKE 'ws-test-node-%';"
             "DELETE FROM nodes WHERE node_id LIKE 'ws-test-node-%';"],
            check=False, capture_output=True,
        )
    sys.exit(code)
