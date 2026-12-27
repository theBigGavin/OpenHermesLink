#!/usr/bin/env python3
"""演示节点：在线状态 + 模型目录 + typing + 审批卡（截图期间保持）。

    .venv/bin/python tools/demo_nodes.py
"""

import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, "/home/user/hermes_space/hermeslink/gw")

import aiohttp

ENV = Path("/home/user/.hermes/hermeslink-demo.env")
BASE = "http://127.0.0.1:8893"

cfg = {}
for line in ENV.read_text().splitlines():
    if "=" in line and not line.startswith("#"):
        k, _, v = line.partition("=")
        cfg[k.strip()] = v.strip()

NODES = [("work-mac", "ops"), ("home-storage", "backup"), ("cloud-server", "deploy")]

MODELS = {
    "providers": [
        {"label": "Anthropic", "models": ["claude-sonnet-4.6", "claude-haiku-4.5"]},
        {"label": "OpenAI", "models": ["gpt-5.2", "gpt-5.2-mini"]},
    ]
}


async def main() -> int:
    async with aiohttp.ClientSession() as session:
        sockets = {}
        for node, profile in NODES:
            ws = await session.ws_connect(
                BASE.replace("http", "ws") + "/node",
                headers={"Authorization": "Bearer " + cfg["HERMESLINK_NODE_TOKEN"]},
            )
            await ws.send_str(json.dumps({
                "op": "hello", "protocol": 1, "node": node, "profiles": [profile],
                "since_seq": 0, "agent_version": "0.9.1",
            }))
            sockets[node] = ws
        await asyncio.sleep(0.6)
        for node, ws in sockets.items():
            await ws.send_str(json.dumps({"op": "models", **MODELS}))
        await asyncio.sleep(0.4)

        # 审批卡只在 demo_seed 里发一次：这里再发就会在界面上出现第二张（截图会重影）
        await sockets["work-mac"].send_str(json.dumps({
            "op": "typing", "target": {"profile": "ops"}, "node": "work-mac", "active": True,
        }))
        print("demo nodes online; holding 900s", flush=True)
        await asyncio.sleep(900)
        for ws in sockets.values():
            await ws.close()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
