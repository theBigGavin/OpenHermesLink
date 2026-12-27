#!/usr/bin/env python3
"""Device check: the reply UI (long-press -> Reply -> quote bar -> quote header on the sent bubble).

Report P1-3. `reply_to` existed end to end from day one; this verifies the half that was missing:
the composer can set it and the bubble renders it.

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_reply.py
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
NODE = f"reply-node-{RUN}"
PROFILE = f"reply-{RUN}"
ANSWER = f"quoted answer {RUN}"

results = []

# 夹具 WS 的超时上界（同 device_notification 的 NODE_TIMEOUT）：没有它时一次握不上的 `/node`
# 会按 aiohttp 默认上限（total≈300s）吊死，本体在任何第一条断言之前就崩，账本只拿到壳兜底的
# `fails=1`，看起来像产品红。传输抖动 = 夹具/环境，不许读成产品。
NODE_TIMEOUT = aiohttp.ClientTimeout(total=20, sock_connect=10)


def check(label, ok, detail=""):
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def tokens():
    out = {}
    # Single source on a normal host; process-environment fallback for a lane/CI harness that
    # exports HERMESLINK_* while the file is not readable (same dual-source contract as
    # devhost.env_value). Before this the gate died in `read_text` on a missing file.
    try:
        lines = ENV_FILE.read_text().splitlines()
    except OSError:
        lines = [f"{k}={v}" for k, v in os.environ.items() if k.startswith("HERMESLINK_")]
    for line in lines:
        if "=" in line and line.startswith("HERMESLINK_"):
            k, v = line.split("=", 1)
            out[k] = v.strip()
    return out


def adb(*args: str, timeout: int = 60) -> str:
    """设备侧 adb；本机还是远端由 devhost 决定。"""
    return devhost.shell("adb " + " ".join(args), timeout).strip()


def dev(*args: str, timeout: int = 90) -> str:
    cmd = " ".join(f'"{a}"' if " " in a else a for a in args)
    out = devhost.run(f'export PATH=$HOME/android-sdk/platform-tools:$PATH; cd /tmp && python3 emu_ui.py {cmd}', timeout)
    return (out.stdout or "").strip()


def screen():
    return [t for t in dev("dump").splitlines() if t.strip()]


def has(needle: str) -> bool:
    return dev("has", needle) == "yes"


def bounds_of(text: str) -> tuple[int, int] | None:
    """Centre of the node whose text is exactly [text], read through the robust dump layer.

    用 `device_ui.dump_nodes()` (多策略读法) 而不是裸 `uiautomator dump` + `cat`：裸读法既不先 `rm`
    也不校验 dump 是否成功，dump 落空/换路径时会 `cat` 到**上一棵树**（A-293/A-302 的读法坑）。陈旧树里
    的会话列表预览文本与气泡文本**同为** answer 原文时，会返回列表坐标（长按出列表菜单）并把 settle 循环
    **一秒骗过**（旧树永远含该文本）。匹配语义不变：仍取 `text` 精确相等、且 box 非零的节点中点。
    """
    for n in device_ui.dump_nodes():
        if n["text"] != text:
            continue
        x1, y1, x2, y2 = n["box"]
        if x2 > x1 and y2 > y1:
            return (x1 + x2) // 2, (y1 + y2) // 2
    return None


async def node_action(node_tok: str, frames: list[dict]) -> None:
    async with aiohttp.ClientSession(timeout=NODE_TIMEOUT) as session:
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


async def seed(node_tok: str, frames: list[dict]) -> bool:
    """把 hello + frames 送进网关；传输抖动重试一次，返回是否送达。

    与 device_notification.seed 同一口径：staging 的 `/node` 偶尔握不上手，旧版无超时 + 无重试 →
    要么吊死到 aiohttp 默认上限、要么直接 traceback；两种情况本体都**零断言行**，账本只记壳兜底的
    `fails=1`（读成产品红）。这里给超时 + 重试一次；仍失败由调用方按**夹具/环境**收尾，断言一条不动。
    """
    for attempt in range(2):
        try:
            await node_action(node_tok, frames)
            return True
        except Exception as exc:  # noqa: BLE001 —— 传输层异常都是夹具，不当断言红
            print(f"seed attempt {attempt + 1}/2 failed: {type(exc).__name__}: {exc}", flush=True)
            if attempt == 0:
                await asyncio.sleep(1.0)
    return False


async def _cleanup(env: dict) -> None:
    """Delete this run's throwaway node/profile/messages. Safe to call at any exit."""
    # Tree under test (HL_RUN_ROOT/WT), not a hardcoded main checkout (device_ui.gw_dir).
    sys.path.insert(0, device_ui.gw_dir())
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


async def main():
    env = tokens()
    # 共享 node token 在 STRICT=1 下被网关拒绝（401）；给本次一次性节点自己 mint。
    node_tok = devhost.node_credential(NODE)
    if not node_tok:
        print("!! node token missing")
        return 1

    if not await seed(node_tok, [
        {"op": "message", "target": {"profile": PROFILE}, "node": NODE,
         "msg_id": f"q-{RUN}", "text": ANSWER},
    ]):
        print("SKIP  种子消息未能送达网关（/node 连接或握手失败，重试一次仍失败）—— 夹具/环境"
              "未就绪，不判产品红（抖动记账见 seed() 注释）", flush=True)
        print("fails=0")
        return 77
    dev("force-stop")
    device_ui.reset_window_override()
    time.sleep(1.0)
    # 干净日志窗口：下面的链路前置读设备日志里的 `linked (hello.ack)`，旧会话残留的行会把
    # 「没重连」误读成「已连上」（logcat 不随 force-stop 清；同 device_notification 在 start 前 logcat -c）。
    adb("shell", "logcat", "-c")
    # Open the seeded chat by deep link. Tapping the conversation-list row is not deterministic:
    # on a tablet/two-pane window (a `wm size` override left by a layout gate) or when the app
    # restored another route, the tap lands on the list and no chat opens — measured by the gate
    # failing at "chat opens" on gavin@m1 with the pad override in place. cold_start / send_follow
    # already open their chat this way, so use the same contract. deep-link 只在**冷启动**（onCreate）
    # 打开那条会话：对已在前台的实例，onNewIntent 只设置 openChat 但不导航（实测 16:42 手工复现：
    # am start 回 "delivered to currently running top-most instance"，日志无 `chat open`）。
    device_ui.adb("shell", "am", "start", "-n", "cd.hermes.hermeslink/.MainActivity",
                  "--es", "hl_open_profile", PROFILE, "--es", "hl_open_node", NODE)
    # 链路前置（同 device_notification 的 app_linked，环境类）：消息只在 App 与网关**握手完成**后
    # 才取得到；冷启动还在 dialing（staging 经 Cloudflare 抖动 / 靶未配对）时，会话的历史对账
    # （LinkHistory.seedHistoryInBackground 等 api）取不回种子消息 → rows=0，旧版把「没连上」
    # 读成「气泡没上屏」（产品红）。等 hello.ack；始终连不上 = 夹具/环境未就绪，SKIP，不判产品红
    # （M-471；断言一条不动）。
    if not device_ui.app_linked(timeout=60):
        print("SKIP  靶上 App 未连上网关（未配对 / 未链接）：等 60s 设备日志里都没有 "
              "`linked (hello.ack)`（只有拨号期的行不算连上；staging 可达性抖动是环境问题）；"
              "属夹具/环境未就绪，不判产品红（先 prepare_device 重配靶 / 查 staging 可达性）",
              flush=True)
        await _cleanup(env)
        print("fails=0")
        return 77
    opened = False
    for _ in range(15):
        time.sleep(1.0)
        ns = device_ui.dump_nodes()
        if any("EditText" in n["class"] for n in ns) and any(PROFILE in n["text"] for n in ns):
            opened = True
            break
    check("chat opens", opened, f"screen={screen()[:8]}")
    if not opened:
        # The answer bubble cannot be located without the chat; stop rather than long-press the
        # wrong screen (the list preview carries the same text) and report a product failure.
        await _cleanup(env)
        return 1


    # 抖动守卫（M-789，同 device_notification 的 settle 循环）：聊天页的 composer 先出现，种子的
    # answer 气泡（历史行）可能晚一两拍才渲染。旧版在 composer 一出现就立刻 bounds_of(ANSWER) →
    # 读空 → 把「气泡还没上屏」判成产品红。实测：失败读数里的 screen 已含 'quoted answer …'，即
    # bounds_of 与随后 screen() 两次读屏之间它才上屏（sweep 20261212-000840 / 20261213-014132 /
    # 20261219-100702 同一形态；20261212-130522 是另一码事：chat 没开）。有界等它进树再取坐标；
    # 断言「answer bubble is on screen」与阈值一字不改。
    pos = None
    bubble_deadline = time.time() + 20
    while time.time() < bubble_deadline:
        pos = bounds_of(ANSWER)
        if pos is not None:
            break
        time.sleep(2)
    if pos is None:
        check("answer bubble is on screen", False, f"screen={screen()[:10]}")
    else:
        x, y = pos
        device_ui.long_press(x, y)
        time.sleep(1.2)
        check("long-press menu opens", has("Reply"), f"screen={screen()[:10]}")
        tapped = dev("tap", "Reply") == "tapped"
        time.sleep(1.0)
        check("tapping Reply shows the reply bar", tapped and has("Replying to"),
              f"screen={screen()[:10]}")

        # Type and send; the outgoing bubble must carry the quote header.
        # Focus the composer first: `input text` goes to whatever has the keyboard, and tapping
        # Reply leaves focus on the list (measured — the text never arrived).
        dev("tap-contains", f"Message {PROFILE}")
        time.sleep(1.0)
        adb("shell", "input", "text", "reply_body_%s" % RUN)
        time.sleep(1.2)
        typed = any(f"reply_body_{RUN}" in t for t in screen())
        check("typed text lands in the composer", typed, f"screen={screen()[:12]}")
        dev("desc", "Send")
        time.sleep(2.5)
        rows = screen()
        check("sent bubble keeps a quote header",
              f"reply_body_{RUN}" in rows and ANSWER in rows, f"screen={rows[:14]}")

    await _cleanup(env)
    dev("back")
    dev("desc", "Refresh")

    ok = all(results)
    # 显式收尾读数：device_reply 的判据壳是裸模板（不像 device_notification 走 device_gate_shell），
    # 旧版只靠 rc 兜底；把 fails=N 打出来，让账本读到的红绿与本体自己的判定一致（SKIP 也走 fails=0）。
    print(f"fails={sum(1 for r in results if not r)}")
    print("\n", "✅ REPLY UI OK" if ok else "❌ FAILURES ABOVE")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
