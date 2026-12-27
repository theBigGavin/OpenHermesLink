#!/usr/bin/env python
"""Publish a mini-app manifest through the real node protocol (no gateway restart needed).

Useful for verifying the app-side mini-app flow while the running gateway still holds the
old plugin: this opens its own node link with a throwaway node id and sends
``manifest.upsert``, which is exactly what the plugin does on connect.

    ~/hermes_space/hermeslink/.venv/bin/python \
        ~/hermes_space/hermeslink/gw/tests/publish_manifest.py [--clean]

``--clean`` removes the throwaway node's manifest rows afterwards.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import aiohttp  # noqa: E402

from hermeslink_gateway.app import PROTOCOL_VERSION  # noqa: E402
import devhost
import time

ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
NODE = "manifest-helper"
APPS = [{"slug": "stockscan", "title": "Stock Scan", "url": "https://ss.example.com"},
        {"slug": "smoke", "title": "Smoke Page", "url": "https://example.com"}]


def env() -> dict:
    data = {}
    for line in ENV_FILE.read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            k, _, v = line.partition("=")
            data[k.strip()] = v.strip()
    return data


async def main() -> int:
    # 只验 manifest 发布链路，凭据用一次性节点即可
    token = devhost.node_credential(f"manifest-probe-{int(time.time())}")
    async with aiohttp.ClientSession() as session:
        ws = await session.ws_connect(
            "ws://127.0.0.1:9890/node", headers={"Authorization": f"Bearer {token}"}
        )
        await ws.send_str(json.dumps({
            "op": "hello", "protocol": PROTOCOL_VERSION,
            "node": NODE, "profiles": ["default"], "since_seq": 0,
        }))
        await ws.receive()  # hello.ack
        await ws.send_str(json.dumps({"op": "manifest.upsert", "node": NODE, "apps": APPS}))
        await asyncio.sleep(0.6)
        await ws.close()
    print(f"published {len(APPS)} mini app(s) as node {NODE}")
    return 0


if __name__ == "__main__":
    code = asyncio.run(main())
    if "--clean" in sys.argv:
        subprocess.run(
            ["docker", "exec", "hermeslink-pg", "psql", "-U", "hermeslink", "-d", devhost.db_name(),
             "-qc", f"DELETE FROM manifest WHERE node_id = '{NODE}';"],
            check=False, capture_output=True,
        )
        print("cleaned up")
    sys.exit(code)
