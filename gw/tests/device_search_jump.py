#!/usr/bin/env python3
"""搜索命中必须落到命中那一行，而不是会话底部。

owner 2026-11-03 报："搜索功能失效了，点击搜索结果跳不到对应聊天窗口的搜索结果上下文处。"
当时没有任何门禁覆盖这条路径 —— 视口改反序布局那次重构把它打成了**静默 no-op**：
`LaunchedEffect(jumpToSeq)` 在冷启动首帧就跑，那时 `timeline` 还是空列表（`coldStartSettled`
之前），`loadOlder()` 立刻返回 0、渲染序列也是空的，于是下标算出 -1，什么都不做、也不报错。

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_search_jump.py

判据（两条缺一不可）：
  1. 点结果后，**命中那一条**在屏上；
  2. 最新一条**不在**屏上 —— 否则"落到上下文"和"落到会话底部"分不开。
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import aiohttp
import devhost

sys.path.insert(0, str(Path(__file__).resolve().parent))
import devhost  # noqa: E402

BASE = os.environ.get("HERMESLINK_GW_BASE", "http://127.0.0.1:9890")
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
RUN = str(int(time.time()))
NODE = f"sj-node-{RUN}"
PROFILE = f"sj-{RUN}"
# 命中串必须是 ASCII：`adb shell input text` 打不进非 ASCII，中文 needle 会让整个用例挂在
# "文字没落进输入框"上（device_send_no_pill 就是这么超时的）。
NEEDLE = f"needle{RUN}"
TOTAL = 45
HIT_INDEX = 3  # 故意放很老的位置：首屏 20 条里看不到它，必须翻页

results: list[bool] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def env() -> dict:
    out = {}
    for line in ENV_FILE.read_text().splitlines():
        if "=" in line and line.startswith("HERMESLINK_"):
            k, v = line.split("=", 1)
            out[k] = v.strip()
    return out


def dev(*args: str, timeout: int = 90) -> str:
    cmd = " ".join(f'"{a}"' if " " in a else a for a in args)
    out = devhost.run(
        f'export PATH=$HOME/android-sdk/platform-tools:$PATH; cd /tmp && python3 emu_ui.py {cmd}', timeout)
    return (out.stdout or "").strip()


def screen() -> list[str]:
    return [t for t in dev("dump").splitlines() if t.strip()]


def has(needle: str) -> bool:
    return dev("has", needle) == "yes"


def ensure_list() -> bool:
    for _ in range(5):
        if "Chats" in screen():
            return True
        if has("Send") or has("Back"):
            dev("back")
            time.sleep(1.0)
            continue
        dev("start")
        time.sleep(2.0)
    return "Chats" in screen()


async def seed(node_tok: str) -> None:
    """45 条：一条带 needle 的老消息 + 44 条填充。慢一点发，别撞上客户端反压。"""
    async with aiohttp.ClientSession() as session:
        ws = await session.ws_connect(
            BASE.replace("http", "ws") + "/node",
            headers={"Authorization": f"Bearer {node_tok}"},
        )
        await ws.send_str(json.dumps({
            "op": "hello", "protocol": 1, "node": NODE, "profiles": [PROFILE], "since_seq": 0,
        }))
        await asyncio.sleep(0.5)
        for i in range(TOTAL):
            text = f"{NEEDLE} hit here" if i == HIT_INDEX else f"sj filler {i:02d} " + "x" * 30
            await ws.send_str(json.dumps({
                "op": "message", "target": {"profile": PROFILE}, "node": NODE,
                "text": text, "msg_id": f"sj-{RUN}-{i}",
            }))
            await asyncio.sleep(0.03)
        await asyncio.sleep(1.5)
        await ws.close()


def cleanup() -> None:
    sql = (f"DELETE FROM messages WHERE node_id = '{NODE}';"
           f"DELETE FROM profiles WHERE node_id = '{NODE}';"
           f"DELETE FROM nodes WHERE node_id = '{NODE}';")
    subprocess.run(["docker", "exec", "hermeslink-pg", "psql", "-U", "hermeslink", "-d", devhost.db_name(),
                    "-qc", sql], check=False, capture_output=True)


async def main() -> int:
    node_tok = devhost.node_credential(NODE)
    if not node_tok:
        print("!! node credential mint failed")
        return 1

    await seed(node_tok)
    dev("force-stop")
    time.sleep(1.0)
    dev("start")
    time.sleep(2.5)
    check("chat list reachable", ensure_list(), str(screen()[:6]))
    dev("desc", "Refresh")
    time.sleep(2.0)

    # ---- 进搜索页 ----
    opened = False
    for _ in range(3):
        if "tapped" in dev("tap", "Search"):
            opened = True
            break
        if "tapped" in dev("desc", "Search"):
            opened = True
            break
        time.sleep(1.0)
    time.sleep(1.5)
    check("search page opened", opened and ("Search" in " ".join(screen())), str(screen()[:8]))

    # ---- 输入 needle（ASCII）----
    typed = False
    for _ in range(4):
        dev("type", NEEDLE)
        time.sleep(1.2)
        if NEEDLE in " ".join(screen()):
            typed = True
            break
    check("the needle landed in the search field", typed, str(screen()[:8]))

    # ---- 等服务端结果 ----
    hit_on_screen = False
    for _ in range(12):
        time.sleep(1.0)
        if any(NEEDLE in t and "hit here" in t for t in screen()):
            hit_on_screen = True
            break
    hits = [t for t in screen() if NEEDLE in t]
    check("the message hit is listed", hit_on_screen, str(hits[:3]))

    # ---- 点结果 ----
    # 点的是**结果行**，不是搜索框：needle 同时存在于输入框和结果标题里，按 needle 找会先命中
    # 输入框（点上去只是聚焦，页面不动 —— 实测就这样"点了没反应"）。结果标题里那份带 "hit here"，
    # 输入框里没有。
    tapped = False
    for _ in range(3):
        if "tapped" in dev("tap-contains", "hit here"):
            tapped = True
            break
        time.sleep(0.8)
    check("the hit row is tappable", tapped, str(screen()[:8]))
    time.sleep(3.0)

    # ---- 判据 ----
    # 先证"确实进了会话"。少了这条，点不动时搜索结果页上仍然带着 needle，"命中在屏上"会**假绿**
    # （2026-11-03 第一次跑就是这样：7/7 全过，而页面根本没跳）。
    rows = screen()
    joined = " | ".join(rows)
    in_chat = ("Send" in rows or "Attach image" in rows) and any(PROFILE in t for t in rows)
    check("tapping the hit opened its chat", in_chat, joined[:160])

    landed = any(NEEDLE in t for t in rows)
    newest_visible = any(f"sj filler {TOTAL - 1:02d}" in t for t in rows)
    check("the matched line is on screen", landed, joined[:160])
    check("the view did not just land on the tail", landed and not newest_visible,
          f"newest_visible={newest_visible} " + joined[:120])

    print(f"\n{sum(results)}/{len(results)} passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    try:
        code = asyncio.run(main())
    except Exception:
        import traceback
        traceback.print_exc()
        code = 1
    finally:
        cleanup()
    sys.exit(code)
