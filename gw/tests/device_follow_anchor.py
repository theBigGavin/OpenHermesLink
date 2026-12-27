#!/usr/bin/env python3
"""Device check: an arriving message must never move the viewport off the tail by itself.

Owner report (2026-11-02, phone 0.7.49): while the agent's long answer streamed in, the chat
jumped **from the bottom to the top** (164 rows, viewport 164 → 10 in 460 ms) and then correctly
refused to follow (`follow skip(not near tail)`). Two follow effects exist:

  * `LaunchedEffect(newestSeq)` → `scrollToTail()`, targets `renderedLastIndex`, which is computed
    from `timeline.size` **at composition time** and clamped with `coerceAtLeast(0)` — an empty
    timeline therefore means "scroll to item 0", i.e. the top of the chat;
  * `LaunchedEffect(newestSeq, draft…)` → the near-tail follow (this one logs its decision).

The gate holds a long chat at the tail and makes content arrive three ways: a plain message, a
streamed answer, and a message after the socket was forced to reconnect. In every case the newest
row must still be on screen and the first seed row must not be.

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_follow_anchor.py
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
NODE = f"fa-node-{RUN}"
PROFILE = f"fa-{RUN}"
ROWS = 60
FIRST = f"seed 000 {RUN}"
LAST = f"seed {ROWS - 1:03d} {RUN}"

results = []


def check(label, ok, detail=""):
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def env() -> dict:
    out = {}
    for line in ENV_FILE.read_text().splitlines():
        if "=" in line and line.startswith("HERMESLINK_"):
            k, v = line.split("=", 1)
            out[k] = v.strip()
    return out


def adb(*args: str, timeout: int = 60) -> str:
    return devhost.shell("export PATH=$HOME/android-sdk/platform-tools:$PATH; adb " + " ".join(args), timeout)


def ui(*args: str, timeout: int = 90) -> str:
    cmd = " ".join(f'"{a}"' if " " in a else a for a in args)
    return devhost.shell(
        f'export PATH=$HOME/android-sdk/platform-tools:$PATH; cd /tmp && python3 emu_ui.py {cmd}',
        timeout).strip()


def screen_text() -> str:
    return " | ".join(t for t in ui("dump").splitlines() if t.strip())


def at_tail(marker: str, forbid: str) -> tuple:
    """(newest row visible?, first row hidden?) —— 两条一起才是"还在尾部"。"""
    s = screen_text()
    return marker in s, forbid not in s, s[:160]


async def main() -> int:
    cfg = env()
    sys.path.insert(0, "/home/user/hermes_space/hermeslink/gw")
    from hermeslink_gateway.store import Store

    store = Store(cfg["HERMESLINK_DB_URL"])
    await store.connect()
    await store.upsert_node(NODE, "test", [PROFILE])
    try:
        async with aiohttp.ClientSession() as session:
            node = await session.ws_connect(
                BASE.replace("http", "ws") + "/node",
                headers={"Authorization": "Bearer " + devhost.node_credential(NODE)},
            )
            await node.send_str(json.dumps({
                "op": "hello", "protocol": 1, "node": NODE, "profiles": [PROFILE], "since_seq": 0,
            }))
            await asyncio.sleep(1.0)
            for i in range(ROWS):
                await node.send_str(json.dumps({
                    "op": "message", "target": {"profile": PROFILE}, "node": NODE,
                    "text": (FIRST if i == 0 else LAST if i == ROWS - 1 else f"seed {i:03d} {RUN}"),
                    "msg_id": f"fa-{RUN}-{i}",
                }))
                if i % 30 == 0:
                    await asyncio.sleep(0.05)
            await asyncio.sleep(2.0)

            adb("shell", "am", "force-stop", "cd.hermes.hermeslink")
            await asyncio.sleep(1.0)
            adb("shell", "am", "start", "-n", "cd.hermes.hermeslink/.MainActivity",
                "--es", "hl_open_profile", PROFILE, "--es", "hl_open_node", NODE)
            await asyncio.sleep(9.0)
            ok_last, ok_first, s = at_tail(LAST, FIRST)
            check("the long chat opens at the tail", ok_last and ok_first, s)
            if not ok_last:
                return 1

            # 1) A plain message arrives while the user is at the tail.
            await node.send_str(json.dumps({
                "op": "message", "target": {"profile": PROFILE}, "node": NODE,
                "text": f"arrive plain {RUN}", "msg_id": f"fa-plain-{RUN}",
            }))
            await asyncio.sleep(3.5)
            ok_last, ok_first, s = at_tail(f"arrive plain {RUN}", FIRST)
            check("a plain message keeps the viewport at the tail", ok_last and ok_first, s)

            # 2) A streamed answer — the shape that was reported: many flushes, then the final row.
            body = ""
            for i in range(10):
                body += f"stream line {i} {RUN}\n" + "y" * 60 + "\n"
                await node.send_str(json.dumps({
                    "op": "stream", "target": {"profile": PROFILE}, "node": NODE,
                    "text": body, "final": False,
                }))
                await asyncio.sleep(0.9)
            await node.send_str(json.dumps({
                "op": "stream", "target": {"profile": PROFILE}, "node": NODE,
                "text": body, "final": True,
            }))
            await asyncio.sleep(1.5)
            await node.send_str(json.dumps({
                "op": "message", "target": {"profile": PROFILE}, "node": NODE,
                "text": f"stream final {RUN}", "msg_id": f"fa-final-{RUN}",
            }))
            await asyncio.sleep(4.0)
            ok_last, ok_first, s = at_tail(f"stream final {RUN}", FIRST)
            check("a streamed answer keeps the viewport at the tail", ok_last and ok_first, s)

            # 3) Same, after the socket was forced to reconnect — the state the owner's phone was
            #    in (a replay burst lands right before the jump).
            adb("shell", "svc", "data", "disable")
            await asyncio.sleep(6.0)
            adb("shell", "svc", "data", "enable")
            # Wait for the reconnect to land. 18 秒是"空闲机器上的值"：全量扫描时模拟器是热的，
            # 数据开关来回一次要更久，固定等 18+4.5 秒会把"还没重连完"读成"跳走了"
            # （实测 2026-11-02 全量：3/4，单跑 4/4）。改成轮询到这条消息真的上屏。
            await asyncio.sleep(5.0)
            marker = f"arrive after reconnect {RUN}"
            await node.send_str(json.dumps({
                "op": "message", "target": {"profile": PROFILE}, "node": NODE,
                "text": marker, "msg_id": f"fa-re-{RUN}",
            }))
            appeared = False
            for _ in range(40):
                if marker in screen_text():
                    appeared = True
                    break
                await asyncio.sleep(1.0)
            check("the post-reconnect message reached the App", appeared,
                  "never rendered within 40s — the socket did not come back")
            await asyncio.sleep(1.5)
            if appeared:
                ok_last, ok_first, s = at_tail(marker, FIRST)
                check("a message after a reconnect keeps the viewport at the tail",
                      ok_last and ok_first, s)
            else:
                print("      (tail check skipped: the message never reached the App)", flush=True)

            await node.close()
    finally:
        async with store.pool.acquire() as conn:
            await conn.execute("DELETE FROM messages WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM profiles WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM nodes WHERE node_id = $1", NODE)
        await store.close()

    bad = results.count(False)
    print(f"\n{len(results) - bad}/{len(results)} passed")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
