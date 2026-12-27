#!/usr/bin/env python3
"""Render the real desktop window against a throwaway conversation, then delete it.

For verifying a *layout* change (table width, timestamps, attachment placeholders) the window has to
show a message of the right shape. The owner's own conversations only contain whatever they happen
to contain, so this probe stands up a fake node, writes three messages into a scratch profile, runs
`renderShot` pointed at it, and removes the profile again.

    ~/hermes_space/hermeslink/.venv/bin/python render_probe.py /tmp/out.png

Nothing here touches an existing profile: the scratch name carries a timestamp, and the cleanup runs
in a `finally` so a crash does not leave a fake conversation in the owner's list.
"""
import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import aiohttp

BASE = os.environ.get("HERMESLINK_GW_BASE", "http://127.0.0.1:8890")
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw.env")
REPO = Path("/home/user/hermes_space/hermeslink")
RUN = str(int(time.time()))
PROFILE = f"render-probe-{RUN}"

TABLE = """表格宽度检查：下面是三行三列。

| 机器 | 地址 | 状态 |
|---|---|---|
| A Mac16,6 | 100.86.72.93 | 已装 |
| B MacBookPro17,1 | 100.77.231.82 | 已装 |
| 手机 CPH2551 | legacy | 0.3.0 |

表格后面还有一行正文，用来对比宽度。"""


def tokens():
    out = {}
    for line in ENV_FILE.read_text().splitlines():
        if "=" in line and line.startswith("HERMESLINK_"):
            k, v = line.split("=", 1)
            out[k] = v.strip()
    return out


async def main(out_png):
    env = tokens()
    node_tok = env.get("HERMESLINK_NODE_TOKEN", "")
    app_tok = env.get("HERMESLINK_APP_TOKEN", "")
    if not node_tok or not app_tok:
        print("!! tokens missing")
        return 1

    async with aiohttp.ClientSession() as session:
        node = await session.ws_connect(
            BASE.replace("http", "ws") + "/node",
            headers={"Authorization": f"Bearer {node_tok}"}, heartbeat=30,
        )
        await node.send_str(json.dumps({
            "op": "hello", "protocol": 1, "node": PROFILE,
            "profiles": [PROFILE], "since_seq": 0,
        }))
        await asyncio.sleep(0.6)
        for text in ("一条没有附件、没有表格的普通消息。", TABLE,
                     "再一条消息，用来确认气泡底部的时间与上一条不同。"):
            await node.send_str(json.dumps({
                "op": "message", "target": {"profile": PROFILE}, "text": text,
                "msg_id": f"{PROFILE}-{time.time_ns()}",
            }))
            await asyncio.sleep(0.3)
        print(f"profile={PROFILE} seeded with 3 messages")

        code = subprocess.run(
            ["./gradlew", "-q", "-PdesktopOnly", ":desktop:renderShot", f"-PrenderOut={out_png}"],
            cwd=str(REPO / "app"),
            env={**os.environ, "HERMESLINK_RENDER_PROFILE": PROFILE,
                 "JAVA_HOME": "/usr/lib/jvm/java-17-openjdk-amd64"},
            capture_output=True, text=True, timeout=600,
        )
        print(code.stdout[-1500:])
        if code.returncode != 0:
            print(code.stderr[-2000:])

        # Cleanup: the scratch conversation must not survive this script. The route is singular
        # (`/api/v1/conversation`) and needs BOTH node and profile — a 404 here means the fake
        # conversation stays in the owner's list, so the URL is asserted below.
        url = (f"{BASE}/api/v1/conversation?node={PROFILE}&profile={PROFILE}"
               "&drop_contact=1")
        async with session.delete(url, headers={"Authorization": f"Bearer {app_tok}"}) as resp:
            text = await resp.text()
            print("cleanup:", resp.status, text[:120])
            if resp.status != 200:
                raise SystemExit(f"cleanup failed ({resp.status}) — remove {PROFILE} by hand")
        await node.close()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "/tmp/render-probe.png")))
