#!/usr/bin/env python3
"""Device gate (A-384): 决策面板背景必须与列表/对话页**同一套主题色**，不能明显偏深。

owner 2026-11-22 报：决策面板背景色与其它页面差太远（偏深）。根因（读代码）：面板 Surface 用了
`colorScheme.surface` **加 `tonalElevation = 2dp`**，而 `Theme.kt` 里 `surface == background`
（同一 token），差的正是那层 tonal（被 accent 染色的 elevation overlay）—— 页面是纯背景色，面板
被这层叠色压深。修法（A-384）：面板改画 `colorScheme.background`，去掉 tonalElevation。

本门禁是**像素判据**：截「对话页（面板关）」与「面板开着」两张屏，各取中带的**众数色**（背景占
多数像素，众数即背景），比 RGB 各通道差值；超阈值即红。反向：把面板改回 surface+tonalElevation，
差值超阈值 → 红。

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_panel_background_consistency.py
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from collections import Counter

import aiohttp

import devhost

BASE = devhost.gw_base()
PKG = "cd.hermes.hermeslink"
RUN = str(int(time.time()))
NODE = f"pb-node-{RUN}"
PROFILE = f"pb-{RUN}"

# 单通道差值上限。同一套主题色 → 0；A-384 的旧色（surface + tonalElevation=2dp，约 7% 的
# surfaceTint 叠色）在浅色主题上单通道偏差实测 >10，故阈值取 6 既不为噪声假红、又能抓住旧行为。
MAX_DELTA = 6

results: list[bool] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f" — {detail}" if detail else ""), flush=True)


def adb(*args: str, timeout: int = 90) -> str:
    return devhost.shell("export PATH=$HOME/android-sdk/platform-tools:$PATH; adb " + " ".join(args), timeout)


def ui(*args: str, timeout: int = 120) -> str:
    cmd = " ".join(f'"{a}"' if " " in a else a for a in args)
    return devhost.shell(
        f'export PATH=$HOME/android-sdk/platform-tools:$PATH; cd /tmp && python3 emu_ui.py {cmd}', timeout
    ).strip()


def screen() -> str:
    return " | ".join(t for t in ui("dump").splitlines() if t.strip())


def shot_local(tag: str) -> str:
    remote = f"/tmp/pb-{tag}.png"
    adb("shell", "screencap", "-p", f"/sdcard/pb-{tag}.png", timeout=60)
    adb("pull", f"/sdcard/pb-{tag}.png", remote, timeout=60)
    local = f"/tmp/pb-{tag}_local.png"
    devhost.pull(remote, local)
    return local


def middle_band_mode(path: str) -> tuple[int, int, int]:
    """The modal colour of the vertical middle band (background dominates there)."""
    from PIL import Image
    im = Image.open(path).convert("RGB")
    w, h = im.size
    y0, y1 = int(h * 0.38), int(h * 0.62)
    counter: Counter[tuple[int, int, int]] = Counter()
    for y in range(y0, y1, 4):
        for x in range(0, w, 4):
            counter[im.getpixel((x, y))] += 1
    return counter.most_common(1)[0][0]


def delta(a: tuple[int, int, int], b: tuple[int, int, int]) -> int:
    return max(abs(a[i] - b[i]) for i in range(3))


async def seed(node_tok: str, text: str) -> None:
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
        await ws.send_str(json.dumps({
            "op": "message", "target": {"profile": PROFILE},
            "msg_id": f"pb-{RUN}", "text": text,
        }))
        await asyncio.sleep(0.5)
        await ws.close()


def open_chat(text: str) -> bool:
    adb("shell", "am", "force-stop", PKG)
    time.sleep(1.0)
    adb("shell", "am", "start", "-n", f"{PKG}/.MainActivity",
        "--es", "hl_locale", "en",
        "--es", "hl_open_profile", PROFILE, "--es", "hl_open_node", NODE)
    deadline = time.time() + 25
    while time.time() < deadline:
        if text in screen():
            return True
        time.sleep(1.0)
    return False


def open_panel() -> bool:
    for _ in range(6):
        if ui("desc", "打开决策面板") == "tapped" or ui("desc", "Open decision panel") == "tapped":
            time.sleep(1.8)
            if any(t == "决策面板" or t == "Decisions" for t in screen().split(" | ")):
                return True
        time.sleep(1.2)
    return False


async def main() -> int:
    if not devhost.require_app_installed():
        return 1
    if not devhost.require_gateway_env():
        return 1
    app_tok = devhost._app_token()
    node_tok = devhost.node_credential(NODE, app_tok)
    text = f"panel background probe {RUN}"
    await seed(node_tok, text)
    check("the seeded chat opens", open_chat(text), "profile=" + PROFILE)

    chat = middle_band_mode(shot_local("chat"))
    check("the panel can be opened", open_panel(), "handle desc=打开决策面板")
    panel = middle_band_mode(shot_local("panel"))
    d = delta(chat, panel)
    check("the decision panel background matches the chat page background",
          d <= MAX_DELTA,
          f"chat={chat} panel={panel} max_delta={d} (limit {MAX_DELTA})")

    _db_cleanup(NODE)
    ok = all(results)
    print("\n" + ("✅ PANEL BACKGROUND CONSISTENCY OK" if ok else "❌ FAILURES ABOVE"))
    return 0 if ok else 1


def _db_cleanup(node: str) -> None:
    async def _run() -> None:
        import asyncpg
        conn = await asyncpg.connect(devhost.db_url())
        try:
            await conn.execute("DELETE FROM messages WHERE node_id = $1", node)
            await conn.execute("DELETE FROM profiles WHERE node_id = $1", node)
            await conn.execute("DELETE FROM nodes WHERE node_id = $1", node)
        finally:
            await conn.close()
        print("cleanup: rows removed")
    try:
        asyncio.get_event_loop().run_until_complete(_run())
    except Exception as exc:  # cleanup must not turn a green gate red
        print(f"!! cleanup: {exc}")


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
