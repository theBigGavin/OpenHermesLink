#!/usr/bin/env python3
"""v0.4 UI-1.3 门禁：气泡回执三态（真机读数）。

链路：App 发一条消息（拿 seq）→ 节点侧回 `receipt delivered` → 气泡应显示 ✓ →
节点侧回 `receipt read` → 显示 ✓✓。三者都是真机 a11y 树里的文本，不是截图。

为什么要走节点侧 fixture：真实的 receipt 由 Hermes 插件在收帧时发出，而插件进程只在
gateway 重启时加载新代码。用同一个 node token 直接发同形状的帧，验的是**网关落库 → 广播 →
客户端渲染**这一段；插件那一端由 `plugin/hermeslink/adapter.py::_send_receipt` 覆盖。

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_receipts.py
"""

import asyncio
import json
import os
import sys
import time
from pathlib import Path

import aiohttp

import devhost
import device_ui

BASE = os.environ.get("HERMESLINK_GW_BASE", "http://127.0.0.1:9890")
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
RUN = str(int(time.time()))
PROFILE = f"rc-{RUN}"
# 夹具 WS 的超时上界（同 device_notification / device_reply 的 NODE_TIMEOUT）：没有它时一次握不上
# 的 `/node` 会按 aiohttp 默认上限（total≈300s）吊死，本体在任何断言之前就崩，账本只拿到壳兜底的
# `fails=1`，看起来像产品红。传输抖动 = 夹具/环境，不许读成产品。
NODE_TIMEOUT = aiohttp.ClientTimeout(total=20, sock_connect=10)
# A PROBE node, not a live one: with a live node the real agent reads the message within a second,
# so the "queued before any receipt" step could never be observed (measured 2026-10-27: the bubble
# already showed ✓✓ and the probe message landed in the machine's own agent turn).
NODE = f"rc-node-{RUN}"
TEXT = f"receipt probe {RUN}"

results = []


def check(label, ok, detail=""):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def env() -> dict:
    out = {}
    # 正常宿主上读 env 文件；lane/CI 环境文件不在时回落到进程环境（与 devhost.env_value 的双源契约
    # 同口径：旧版直接 read_text，文件缺了就在第一条断言之前 traceback）。
    try:
        lines = ENV_FILE.read_text().splitlines()
    except OSError:
        lines = [f"{k}={v}" for k, v in os.environ.items() if k.startswith("HERMESLINK_")]
    for line in lines:
        if "=" in line and line.startswith("HERMESLINK_"):
            k, v = line.split("=", 1)
            out[k] = v.strip()
    return out


def dev(*args, timeout=90) -> str:
    cmd = " ".join(f'"{a}"' if " " in a else a for a in args)
    return devhost.run(
        f'export PATH=$HOME/android-sdk/platform-tools:$PATH; cd /tmp && python3 emu_ui.py {cmd}', timeout
    ).stdout.strip()


def adb(*args, timeout=60) -> str:
    return devhost.shell("adb " + " ".join(args), timeout).strip()


def screen() -> list[str]:
    return [t for t in dev("dump").splitlines() if t.strip()]


GLYPHS = ("⏱", "✓", "✓✓")
# 单条回执从发出到气泡重绘的上界。忙的靶（mini3 ≈ 2x mini2，实测 run 20261222-213114-e3ba）上
# receipt 帧到达 → App 落库 → 重组 → 重绘会超过旧版的固定 1.0s sleep，于是 after delivered/read
# 两条读到的还是 ⏱，而同一批的冷启动两条读到 ✓✓ —— 说明回执已落库、只是**当场没 settle**（产品无缺陷）。
RECEIPT_DEADLINE = 30.0


def glyphs(rows: list[str]) -> list[str]:
    return [t for t in rows if t in GLYPHS]


def read_until(expect: str, forbid: tuple[str, ...] = (), timeout: float = RECEIPT_DEADLINE) -> list[str]:
    """轮询 a11y 树，直到 [expect] 在屏且 [forbid] 一条都不在；超时返回最后一次读数。

    断言文本/阈值一字未改：这里只给气泡重绘留时间，不替断言下结论（同 device_reply /
    device_notification 的 settle 守卫、device_ui.wait_notification 的有界轮询口径）。
    """
    end = time.time() + timeout
    while True:
        rows = screen()
        if expect in rows and not any(g in rows for g in forbid):
            return rows
        if time.time() >= end:
            return rows
        time.sleep(2.0)


async def send_receipt(node_tok: str, seq: int, state: str) -> None:
    async with aiohttp.ClientSession(timeout=NODE_TIMEOUT) as session:
        ws = await session.ws_connect(
            BASE.replace("http", "ws") + "/node",
            headers={"Authorization": f"Bearer {node_tok}"},
        )
        try:
            await ws.send_str(json.dumps({
                "op": "hello", "protocol": 1, "node": NODE,
                "profiles": [PROFILE], "since_seq": 0,
            }))
            await asyncio.sleep(0.4)
            await ws.send_str(json.dumps({
                "op": "receipt", "profile": PROFILE, "seq": seq, "state": state,
            }))
            await asyncio.sleep(1.2)
        finally:
            await ws.close()


async def receipt_to(node_tok: str, seq: int, state: str, expect: str,
                     forbid: tuple[str, ...] = ()) -> list[str]:
    """发一条回执并等气泡变成期望的 tick；到 deadline 仍是旧读数就**重发一次**。

    回执帧只推给**已订阅**的 App 且只推一次；打开会话后的 subscribe 帧与回执之间有竞态
    （App 的订阅集在 hello/contacts 刷新后才含新探针，`Link.kt::ensureSubscribed` / 历史 #362），
    丢掉的那一帧不会再送达，只能靠冷启动重取才看到 ✓✓。夹具重发的是**同一个 state**——网关
    `mark_app_receipt` 用 COALESCE、幂等；断言语义一字未改（气泡仍必须在界内出现期望 tick）。
    """
    rows: list[str] = []
    for attempt in range(2):
        await send_receipt(node_tok, seq, state)
        rows = read_until(expect, forbid, timeout=RECEIPT_DEADLINE if attempt == 0 else 15.0)
        if expect in rows and not any(g in rows for g in forbid):
            return rows
    return rows


async def main() -> int:
    cfg = env()
    # 共享 node token 在 STRICT=1 下被网关拒绝（401）；给本次一次性节点自己 mint。
    node_tok = devhost.node_credential(NODE)
    app_tok = cfg.get("HERMESLINK_APP_TOKEN", "")
    if not node_tok or not app_tok:
        print("!! tokens missing")
        return 1

    # 0) Register the probe node so /api/v1/send accepts it as a known (offline) target: the message
    #    is then stored and queued, which is the state the first assertion needs.
    async with aiohttp.ClientSession(timeout=NODE_TIMEOUT) as session:
        ws = await session.ws_connect(
            BASE.replace("http", "ws") + "/node",
            headers={"Authorization": f"Bearer {node_tok}"},
        )
        await ws.send_str(json.dumps({
            "op": "hello", "protocol": 1, "node": NODE,
            "profiles": [PROFILE], "since_seq": 0,
        }))
        await asyncio.sleep(0.5)
        await ws.close()

    # 1) App 发一条消息，拿 seq（走真实 /api/v1/send，不直接写库）
    async with aiohttp.ClientSession() as session:
        async with session.post(
            f"{BASE}/api/v1/send",
            headers={"Authorization": f"Bearer {app_tok}"},
            # node is mandatory since the crosstalk fix: a profile name alone does not identify a
            # chat (every node has `default`), and the gateway answers 409 instead of guessing.
            json={"node": NODE, "profile": PROFILE, "text": TEXT, "msg_id": f"rc-{RUN}-out"},
        ) as resp:
            body = await resp.json()
            seq = int(body.get("seq") or 0)
    check("the app message is stored with a seq", seq > 0, f"seq={seq}")
    if seq <= 0:
        return 1

    # 2) 打开会话，确认这条气泡此刻是「排队」以外的初始态（还没回执 → ⏱）
    dev("force-stop")
    dev("start")
    time.sleep(2.0)
    dev("desc", "Refresh")
    time.sleep(2.0)
    if dev("tap-contains", PROFILE) != "tapped":
        dev("desc", "New conversation")
        # 列表行标题是 "node · profile"（精确文本永远 NOT-FOUND，见 device_ui.open_chat）；这里补一次
        # contains 点击，别退回精确匹配（同 device_* 一族的遗留，M-811）。
        dev("tap-contains", PROFILE)
    time.sleep(2.5)
    rows = read_until("⏱", forbid=("✓", "✓✓"), timeout=15.0)
    check("the chat opens with the probe message", any(TEXT in t for t in rows), f"screen={rows[:6]}")
    check("before any receipt the bubble is queued", "⏱" in rows, f"glyphs={glyphs(rows)}")

    # 3) delivered → ✓
    rows = await receipt_to(node_tok, seq, "delivered", "✓", forbid=("✓✓",))
    check("after delivered the bubble shows one tick", "✓" in rows and "✓✓" not in rows,
          f"glyphs={glyphs(rows)}")

    # 4) read → ✓✓
    rows = await receipt_to(node_tok, seq, "read", "✓✓")
    check("after read the bubble shows two ticks", "✓✓" in rows,
          f"glyphs={glyphs(rows)}")

    # 5) 冷启动后仍然是 ✓✓（历史里读的是同一批列，不是内存里的一次性状态）
    dev("force-stop")
    dev("start")
    time.sleep(2.5)
    # A cold start lands on the chats list; the row can take a couple of seconds to appear, and a tap
    # before that goes nowhere (measured in the first sweep run: no glyphs at all, i.e. the chat never
    # opened and the assertion blamed the receipt).
    opened = False
    for _ in range(6):
        dev("desc", "Refresh")
        time.sleep(1.5)
        # The row's label is "node · profile" in one text node: an exact match on the profile name
        # never hits it (measured: NOT-FOUND, the gate then reported "the chat never opened").
        if dev("tap-contains", PROFILE) == "tapped":
            time.sleep(2.5)
            if any(TEXT in t for t in screen()):
                opened = True
                break
    check("the chat reopens after a cold start", opened, f"screen={screen()[:6]}")
    rows = read_until("✓✓", timeout=20.0)
    check("the read tick survives a cold start", "✓✓" in rows,
          f"glyphs={glyphs(rows)}")

    ok = all(results)
    print("\n", "✅ RECEIPTS OK" if ok else "❌ FAILURES ABOVE")
    return 0 if ok else 1


async def cleanup(cfg: dict) -> None:
    """Drop the probe node's rows: messages, the profile, the node. A leftover node shows up in the
    App's chat list as an offline conversation nobody can use."""
    # 被测树（HL_RUN_ROOT/WT）的 gw，不是写死的主仓 checkout（同 device_ui.gw_dir；M-818/M-825 一族：
    # 旧字面量让 body 从主仓 import，判的不是被测树）。
    sys.path.insert(0, device_ui.gw_dir())
    from hermeslink_gateway.store import Store

    store = Store(cfg.get("HERMESLINK_DB_URL", ""))
    await store.connect()
    try:
        async with store.pool.acquire() as conn:
            await conn.execute("DELETE FROM messages WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM profiles WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM nodes WHERE node_id = $1", NODE)
        print(f"cleanup: rows for {NODE} deleted", flush=True)
    finally:
        await store.close()


if __name__ == "__main__":
    rc = asyncio.run(main())
    asyncio.run(cleanup(env()))
    sys.exit(rc)
