#!/usr/bin/env python3
"""Device check: with the keyboard up, scrolling up must STAY up (owner-reported bug).

Symptom reported: with the IME open, scrolling up to peek at occluded bubbles snapped the list
back to the bottom as soon as the finger paused.

Cause (fixed): the tail-following effect was keyed on `userScrolledAway` as well as the newest
seq, so any flip of that flag — and opening the keyboard flips it, because the list resizes —
yanked the list to the bottom. This script reproduces the scenario and asserts the visible top row
does not change while the list sits idle.

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_keyboard_scroll.py
"""

import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import aiohttp

import devhost
import device_ui

HOST = devhost.HOST  # "" = 本机 adb；远端由 HERMESLINK_DEV_HOST 指定（见 devhost.py）
BASE = os.environ.get("HERMESLINK_GW_BASE", "http://127.0.0.1:9890")
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
RUN = str(int(time.time()))
NODE = f"kb-node-{RUN}"
PROFILE = f"kb-{RUN}"

results = []


def check(label, ok, detail=""):
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def tokens():
    out = {}
    for line in ENV_FILE.read_text().splitlines():
        if "=" in line and line.startswith("HERMESLINK_"):
            k, v = line.split("=", 1)
            out[k] = v.strip()
    return out


def adb(*args: str, timeout: int = 60) -> str:
    """设备侧 adb；本机还是远端由 devhost 决定。"""
    return devhost.shell("adb " + " ".join(args), timeout).strip()


def dev(*args: str, timeout: int = 90) -> str:
    cmd = " ".join(f'"{a}"' if " " in a else a for a in args)
    return devhost.run(f'export PATH=$HOME/android-sdk/platform-tools:$PATH; cd /tmp && python3 emu_ui.py {cmd}', timeout).stdout.strip()


def screen():
    return [t for t in dev("dump").splitlines() if t.strip()]


async def node_action(node_tok: str, frames: list[dict]) -> None:
    async with aiohttp.ClientSession() as session:
        ws = await session.ws_connect(
            BASE.replace("http", "ws") + "/node",
            headers={"Authorization": f"Bearer {node_tok}"},
        )
        await ws.send_str(json.dumps({
            "op": "hello", "protocol": 1, "node": NODE,
            "profiles": [PROFILE], "since_seq": 0,
        }))
        await asyncio.sleep(0.3)
        for frame in frames:
            await ws.send_str(json.dumps(frame))
            await asyncio.sleep(0.2)
        await asyncio.sleep(0.3)
        await ws.close()


async def main():
    env = tokens()
    # 共享 node token 在 STRICT=1 下被网关拒绝（401）；给本次一次性节点自己 mint。
    node_tok = devhost.node_credential(NODE)
    if not node_tok:
        print("!! node token missing")
        return 1

    # Enough rows that the chat scrolls even with the keyboard up.
    await node_action(node_tok, [
        {"op": "message", "target": {"profile": PROFILE},
         "msg_id": f"kb-{RUN}-{i}", "text": f"line {i:02d} " + "y" * 50} for i in range(24)
    ])
    dev("force-stop")
    dev("start")
    time.sleep(2.0)
    dev("desc", "Refresh")
    time.sleep(2.5)
    dev("tap", PROFILE)
    if PROFILE not in screen():
        dev("desc", "New conversation")
        dev("tap", PROFILE)
    time.sleep(2.5)
    check("chat opens with content", has_line(screen()), f"screen={screen()[:6]}")

    # 键盘弹起不许盖住"刚才看到的最下面那条"。判据用几何：那条气泡的底边必须在输入框顶边之上
    # （输入框在上面，键盘在它下面）。正序时代靠 animateScrollBy(+ime) 实现，换反序布局后符号反了，
    # owner 2026-11-03 报的正是这个遮挡。
    (before_row, composer_top_before) = bubble_bounds()
    check("a bottom-most bubble is measurable before the keyboard",
          before_row is not None and composer_top_before is not None,
          f"row={before_row} composer_top={composer_top_before}")

    # Open the keyboard by tapping the composer, then scroll up twice and let go.
    dev("tap-contains", f"Message {PROFILE}")
    time.sleep(2.5)
    # Piping inside `adb shell` needs the shell to see the pipe; passing "|" as an argument makes
    # adb run dumpsys with a literal pipe argument (the check silently said "keyboard down").
    ime_dump = adb("shell", "dumpsys", "input_method")
    ime = "mInputShown=true" in ime_dump
    check("keyboard is up", ime, "")

    time.sleep(1.5)   # 让补偿滚动落定
    (after_row, composer_top_after) = bubble_bounds()
    check("the bubble that was at the bottom is still on screen after the keyboard",
          before_row is not None and after_row is not None
          and after_row[2] == before_row[2],
          f"before={before_row[2] if before_row else None!r} "
          f"after={after_row[2] if after_row else None!r}")
    check("the keyboard did not cover it",
          after_row is not None and composer_top_after is not None
          and after_row[1] < composer_top_after,
          f"bubble_bottom={after_row[1] if after_row else None} "
          f"composer_top={composer_top_after}")
    dev("swipe-up")
    dev("swipe-up")
    time.sleep(0.8)
    top_before = top_line(screen())
    time.sleep(4.0)          # the reported symptom appeared as soon as the user paused
    top_after = top_line(screen())
    check("the list stays where it was put while idle",
          top_before is not None and top_before == top_after,
          f"before={top_before!r} after={top_after!r}")

    dev("swipe-up")
    time.sleep(0.8)
    top_mid = top_line(screen())
    time.sleep(3.0)
    check("scrolling up again does not snap back either",
          top_mid is not None and top_line(screen()) == top_mid,
          f"mid={top_mid!r} now={top_line(screen())!r}")

    sys.path.insert(0, "/home/user/hermes_space/hermeslink/gw")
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
    adb("shell", "input", "keyevent", "4")
    dev("back")
    dev("desc", "Refresh")

    ok = all(results)
    print("\n", "✅ KEYBOARD SCROLL OK" if ok else "❌ FAILURES ABOVE")
    return 0 if ok else 1


def has_line(rows):
    return any(r.startswith("line ") for r in rows)



def bubble_bounds():
    """最下面那条消息的 (文本, 顶, 底)，以及输入框的顶边（= 键盘上沿）。"""
    rows, composer_top = [], None
    for n in device_ui.dump_nodes():
        t = n["text"]
        if t.startswith("line "):
            rows.append((n["box"][1], n["box"][3], t))
        elif t.startswith("Message "):
            composer_top = n["box"][1]
    rows.sort()
    return (rows[-1] if rows else None), composer_top

def top_line(rows):
    import re
    for r in rows:
        m = re.match(r"^line \d\d", r)
        if m:
            return r
    return None


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
