#!/usr/bin/env python3
"""An offline node gets EVERY queued message back, not just the first 200.

The reconnect drain used to send one page of 200 and stop; the rest was only requested on the NEXT
reconnect, so a node that had been offline for a while silently lost messages 201..N — the app
showed "sent", the agent never saw them (assessed 2026-10-28).

This test drives the live gateway with a throwaway node:
  1. connect a probe node, then disconnect it (it is now "offline");
  2. queue 250 app messages for it over REST;
  3. reconnect and count `deliver` frames;
  4. assert 250, in ascending seq order, and that re-sending is idempotent (no duplicates).

    ~/hermes_space/hermeslink/.venv/bin/python ~/hermes_space/hermeslink/gw/tests/backlog_drain_test.py

Rows for the probe node are deleted at the end (AGENTS §11.7.1).
"""

import asyncio
import json
import os
import subprocess
import sys
import time
import urllib.request
import devhost

GW = "http://127.0.0.1:9890"
NODE = f"probe-backlog-{int(time.time())}"
PROFILE = "default"
COUNT = 250
CONTAINER = "hermeslink-pg"

env = {}
for line in open(os.path.expanduser("~/.hermes/hermeslink-gw-staging.env")):
    if "=" in line and not line.strip().startswith("#"):
        k, v = line.split("=", 1)
        env[k.strip()] = v.strip().strip('"')


def api(path, payload=None, method=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(GW + path, data=data, method=method or ("POST" if data else "GET"))
    req.add_header("Authorization", "Bearer " + env["HERMESLINK_APP_TOKEN"])
    req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read() or b"{}")


def probe_credential() -> str:
    """A credential for this throwaway node.

    The shared node token is refused once HERMESLINK_NODE_TOKEN_STRICT=1 (the fleet is all
    per-node now), so a test that hardcodes it fails with 401 and proves nothing.
    """
    return api("/api/v1/nodes/credential", {"node_id": NODE})["credential"]


async def connect_node():
    import aiohttp

    session = aiohttp.ClientSession()
    ws = await session.ws_connect(GW + "/node", headers={
        "Authorization": "Bearer " + probe_credential(),
    })
    # `protocol` is required — the handshake rejects a hello without it, and a rejected hello
    # means no link, no drain, and a test that "proves" nothing (measured while writing this).
    await ws.send_json({"op": "hello", "protocol": 1, "node": NODE,
                        "profiles": [PROFILE], "instance": "backlog-probe", "since_seq": 0})
    try:
        first = await asyncio.wait_for(ws.receive(), timeout=5)
        if first.type.name == "TEXT":
            frame = json.loads(first.data)
            if frame.get("op") == "error":
                raise SystemExit(f"handshake rejected: {frame}")
    except asyncio.TimeoutError:
        pass
    return session, ws


async def main() -> int:
    # 1. one short connect, so the gateway knows the node, then drop the socket
    session, ws = await connect_node()
    await ws.close()
    await session.close()
    await asyncio.sleep(0.5)

    # `/api/v1/send` only accepts a node it has seen (live or in `nodes`). Make the probe known
    # before queueing — the row a real node leaves behind after its first hello.
    subprocess.run(
        ["docker", "exec", CONTAINER, "psql", "-U", "hermeslink", "-d", devhost.db_name(), "-c",
         f"insert into nodes (node_id, last_seen) values ('{NODE}', now()) "
         f"on conflict (node_id) do nothing;"
         f"insert into profiles (node_id, profile, last_active) values ('{NODE}', '{PROFILE}', now()) "
         f"on conflict (node_id, profile) do nothing;"],
        check=False, capture_output=True,
    )

    # 2. queue messages while it is offline
    sent = 0
    for i in range(COUNT):
        api("/api/v1/send", {"node": NODE, "profile": PROFILE, "text": f"backlog probe {i}", "msg_id": f"bl-{NODE}-{i}"})
        sent += 1
    print(f"queued {sent} messages for offline node {NODE}")

    # 3. reconnect and collect `deliver` frames
    session, ws = await connect_node()
    delivered = []
    deadline = time.time() + 30
    while time.time() < deadline and len(delivered) < COUNT:
        try:
            msg = await asyncio.wait_for(ws.receive(), timeout=5)
        except asyncio.TimeoutError:
            break
        if msg.type.name != "TEXT":
            break
        frame = json.loads(msg.data)
        if frame.get("op") == "deliver":
            delivered.append(frame["seq"])
    await ws.close()
    await session.close()

    seqs = [s for s in delivered if isinstance(s, int)]
    unique = sorted(set(seqs))
    print(f"delivered {len(seqs)} frame(s), unique {len(unique)}, span {unique[0] if unique else '-'}..{unique[-1] if unique else '-'}")

    ok = len(seqs) == COUNT and len(unique) == COUNT and seqs == sorted(seqs)

    # 4. cleanup: this probe's rows only
    subprocess.run(
        ["docker", "exec", CONTAINER, "psql", "-U", "hermeslink", "-d", devhost.db_name(), "-c",
         f"delete from messages where node_id = '{NODE}';"
         f"delete from profiles where node_id = '{NODE}';"
         f"delete from nodes where node_id = '{NODE}';"],
        check=False, capture_output=True,
    )
    print("cleanup done")

    if not ok:
        print(f"FAIL expected {COUNT} unique in-order frames, got {len(seqs)}/{len(unique)}")
        return 1
    print(f"PASS backlog drain delivers all {COUNT} queued messages, in order, once each")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
