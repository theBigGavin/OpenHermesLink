#!/usr/bin/env python3
"""发送后视口立刻跟随本地气泡（不等网关 seq），且 seq 回来后不再跳第二次（T-7 / issue #3）。

Owner 报（账上 #3）：发出一条消息后，屏幕不跟着走到自己刚发的那条气泡；要等网关回 seq、
`newestSeq` 前进之后才贴底。网络慢的时候这段时间很明显（本地行已经画出来了，视口还停在上面一条）。

根因（已在 ChatScreen 修掉）：发送时用旧的 `newestSeq` 同步跳一次（本地待发行还没进时间线，落在
旧的最新一条上），真正贴底靠一个 `sendTailFrom` 效果在 seq 前进时补跳 —— 既晚，又把"发完就往上翻
历史"的用户拽回底部。

「故意延迟才回 seq」的实现：seq 由**网关**在 POST 时分配，节点桩延迟不了它（改网关即违反边界）。
真正拖慢 seq 的是产品的**发送宽限窗口**（默认 10s，`SecureStore.sendGraceSeconds`）：本地待发行
（LOCAL_PENDING）先画出来，POST 要等窗口到期才发出，seq 那时才回来。本门禁就用这段窗口当
"seq 迟到"的观察窗：发送后立刻断言气泡在底，等 seq 落地（网关库出现 direction=app 的那一行）再
断言视口没跳。节点桩保持在线，只保证消息能 `delivered`。

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_send_follow.py
"""

from __future__ import annotations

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
NODE = f"sf-node-{RUN}"
PROFILE = f"sf-{RUN}"
# 必须 ASCII：`adb shell input text` 打不进非 ASCII（见 device_send_no_pill 的注释）。
SENT = f"follow me {RUN}"
N_SEED = 12

results: list[bool] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def env() -> dict:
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
            k, _, v = line.partition("=")
            out[k.strip()] = v.strip()
    return out


def texts() -> list[str]:
    return [n["text"] for n in device_ui.dump_nodes() if n["text"].strip()]


def in_probe_chat(nodes: list[dict] | None = None) -> bool:
    """聊天页在前台吗（不是会话列表 / 别的屏）。

    判据是聊天页专有的输入框占位 `Message <profile>`（`R.string.message_hint`）：会话列表没有
    输入框，这条占位只有聊天页有。M-759 的守卫用的就是它，这里提上来让每个读数共用。

    为什么每个读数都要它（M-1059，`sweep-20261216-040616`）：一条会话在列表里的**行**会把它的
    最后一条消息当**预览**印出来（`ContactsScreen.kt` `markdownPreview(contact.preview)`，单行）。
    于是在列表上，「seed 11 / 刚发出的文本 / 入站 marker」这些**最新文本**都在屏上、却**没有输入框**，
    任何只问「屏上有没有 X 文本」的读数都会命中那条列表行：check 4 读到 `bubble=yes composer=no`、
    check 7/8 把整张列表当作聊天读。**断言一字未改**——只是读数现在拒绝在聊天屏之外作答。
    """
    if nodes is None:
        nodes = device_ui.dump_nodes()
    return any(f"Message {PROFILE}" in (n["text"] + " " + n["desc"]) for n in nodes)


def sent_bubble(nodes: list[dict] | None = None) -> dict | None:
    """The node carrying the sent message text (the bubble), not the composer EditText.

    只在探针聊天页上读（`in_probe_chat`）：列表里同一条文本是会话行的**预览**，旧读数会把它
    当成气泡（M-1059）。
    """
    if nodes is None:
        nodes = device_ui.dump_nodes()
    if not in_probe_chat(nodes):
        return None
    for n in nodes:
        if SENT in n["text"] and "EditText" not in n["class"]:
            b = n["box"]
            if b[2] > b[0] and b[3] > b[1]:
                return n
    return None


def composer_top(nodes: list[dict] | None = None) -> int | None:
    """Top y of the chat composer (the only EditText on a chat screen); None off the chat screen."""
    if nodes is None:
        nodes = device_ui.dump_nodes()
    if not in_probe_chat(nodes):
        return None
    for n in nodes:
        if "EditText" in n["class"]:
            return n["box"][1]
    return None


def sent_on_screen() -> bool:
    return any(SENT in t for t in texts())


async def app_row_seen(store, text: str) -> int | None:
    """seq of the app-direction row for [text], once the gateway has stored it (0 = not yet)."""
    rows = await store.history(PROFILE, 0, 100, node_id=NODE)
    for r in rows:
        if r.get("direction") == "app" and (r.get("text") or "").strip() == text:
            return int(r["seq"])
    return None


async def reopen_probe_chat(timeout: float = 15.0) -> bool:
    """把探针聊天拉回前台（bounded）；已在聊天页则立即返回。

    走 App 自己的 `hl_open_profile` intent（`MainActivity.handleOpenIntent`），与 M-759 守卫同一
    条路。为什么需要：长时间扫描后设备内存吃紧，App 进程可能被系统回收、重建到**会话列表**
    （start destination `home`），而打开聊天的那条 intent 早已被消费 —— 之后每次读屏都落在那张
    列表上（040616 的三条 FAIL 即此）。
    """
    if in_probe_chat():
        return True
    device_ui.adb("shell", "am", "start", "-n", "cd.hermes.hermeslink/.MainActivity",
                  "--es", "hl_open_profile", PROFILE, "--es", "hl_open_node", NODE)
    deadline = time.time() + timeout
    while time.time() < deadline:
        await asyncio.sleep(1.0)
        if in_probe_chat():
            return True
    return in_probe_chat()


async def ensure_probe_chat() -> bool:
    """探针聊天在前台**且**停在尾部（最新一条种子消息可见）。

    成功条件必须包含 `in_probe_chat`：`seed 11` 这条**最新文本**在会话列表的预览里也有，单看它
    会把列表页误判成聊天页 —— 这正是 M-759 守卫在 040616 提前返回、随后 check 7 读到列表的原因。
    """
    if not await reopen_probe_chat():
        return False
    deadline = time.time() + 15.0
    while time.time() < deadline:
        if in_probe_chat() and any(t.startswith(f"seed {N_SEED - 1:02d}") for t in texts()):
            return True
        await asyncio.sleep(1.0)
    return False


def app_linked_probe(deadline_s: float = 15.0) -> str:
    """冷启动 App 并读它自己打出的 `endpoint …` logcat 行；'' = 它没有连任何网关。

    靶上 App 未配对时（重装 / `pm clear` 后没再配对，冷启动停在设置页「未配置」，从不拨号），
    种子的 12 条历史**一条也不会渲染**：聊天页能按 intent 打开，但 `ensure_probe_chat` 等不到
    `seed 11`，check 1 落 FAIL —— 看起来像产品缺陷，其实是**夹具/环境未就绪**（本门禁的核心断言
    根本没被评估）。这是前置不成立，不是产品缺陷（M-471），由 [main] 转成 SKIP(77)；与
    device_list / device_pad_three_column / device_adaptive / device_card_regression /
    device_image_zoom_edges 同口径（判据本体 == main，断言/阈值一字未改）。先 `logcat -c` 清窗口：
    旧会话的 endpoint 行会在重装后残留，把「未配对」误读成「已连接」。只报读数、不判红绿。
    """
    device_ui.adb("shell", "logcat", "-c")
    device_ui.adb("shell", "am", "force-stop", "cd.hermes.hermeslink")
    time.sleep(1.0)
    device_ui.adb("shell", "am", "start", "-n", "cd.hermes.hermeslink/.MainActivity",
                  "--es", "hl_locale", "en")
    deadline = time.time() + deadline_s
    ep = ""
    while time.time() < deadline:
        ep = devhost.app_endpoint()
        if ep:
            break
        time.sleep(1.5)
    return ep


async def main() -> int:
    # 前置：靶上 App 必须已装、网关 fixture env 可读、App 已配对并连上网关。任一不成立时逐条
    # 断言都会把**夹具/环境未就绪**读成产品红 —— 记 SKIP(77) 不判产品红（M-471；与 device_list /
    # device_pad_three_column / device_adaptive / device_card_regression 同口径）。断言/阈值一字未改。
    if not devhost.require_app_installed():
        return 1
    if not devhost.env_value("HERMESLINK_APP_TOKEN") or not devhost.env_value("HERMESLINK_DB_URL"):
        print("SKIP  the gateway fixture env is available — 环境未配置：HERMESLINK_APP_TOKEN / "
              "HERMESLINK_DB_URL 读不到；夹具/环境未就绪，不判产品红"
              "（见 devhost.require_gateway_env / infra runbook staging.md）", flush=True)
        return 77
    if not app_linked_probe():
        print(f"SKIP  the target app is linked to a gateway — 靶上 App 未连上网关（未配对 / 未配置）："
              f"设备日志里没有任何 endpoint 行；属夹具/环境未就绪，不判产品红"
              f"（先 prepare_device 重配靶 → {BASE}）", flush=True)
        return 77
    cfg = env()
    # Tree under test (HL_RUN_ROOT/WT), not a hardcoded main checkout (device_ui.gw_dir).
    sys.path.insert(0, device_ui.gw_dir())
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
            # 种一段历史，让"底部"有东西可贴：发完消息"视口停在旧最新一条"和"视口跟着新气泡"
            # 的差别，只有在底部已经有一条旧消息时才分得出来。
            for i in range(N_SEED):
                await node.send_str(json.dumps({
                    "op": "message", "target": {"profile": PROFILE}, "node": NODE,
                    "text": f"seed {i:02d} {RUN}", "msg_id": f"sf-{RUN}-{i}",
                }))
            await asyncio.sleep(1.5)

            device_ui.adb("shell", "am", "force-stop", "cd.hermes.hermeslink")
            await asyncio.sleep(1.0)
            device_ui.reset_window_override()
            device_ui.adb("shell", "am", "start", "-n", "cd.hermes.hermeslink/.MainActivity",
                          "--es", "hl_open_profile", PROFILE, "--es", "hl_open_node", NODE)
            # 等聊天打开、停在尾部（最新一条种子消息可见）。判据含 `in_probe_chat`：`seed 11` 在列表
            # 预览里也有，单看它会把会话列表当作聊天页（M-1059）。
            opened = await ensure_probe_chat()
            check("the probe chat opens at the tail (newest seed visible)", opened,
                  " | ".join(texts())[:120])
            if not opened:
                return 1

            # 把文字先打进输入框，再点 Send。t0 是"按下发送"的时刻。
            device_ui.ui("tap-contains", f"Message {PROFILE}")
            await asyncio.sleep(1.5)
            device_ui.ui("type", SENT)
            typed = False
            for _ in range(10):
                await asyncio.sleep(0.6)
                if SENT in " | ".join(texts()):
                    typed = True
                    break
                device_ui.ui("type", SENT)
            check("the text landed in the composer", typed, " | ".join(texts())[:80])
            if not typed:
                return 1
            t0 = time.time()
            device_ui.ui("desc", "Send")

            # Send 之后 App 可能因内存压力被重建到会话列表（040616）—— 列表上根本没有这条本地
            # 气泡，只有那条会话行的预览。先把探针聊天确认在前台（健康时已在聊天页，立即返回），
            # 再量位置。不改断言，只保证量的是聊天屏。
            await reopen_probe_chat()

            # ---- 在 seq 到达之前：气泡已渲染，且位于视口底部 -----------------------------
            # 只用**一次** dump 同时读气泡与输入框：分两次 dump 时机器一忙，一次读到气泡、另一次
            # 读不到 EditText，会落成假的 `bubble=yes composer=no`（M-1059）。两个读数必须同屏。
            before_box = None
            before_comp = None
            for _ in range(30):  # 最多 ~6s；宽限窗口 10s，气泡应在 ~1s 内出现
                await asyncio.sleep(0.2)
                nodes = device_ui.dump_nodes()
                b = sent_bubble(nodes)
                c = composer_top(nodes)
                if b is not None and c is not None:
                    before_box = b["box"]
                    before_comp = c
                    break
            check("the sent bubble rendered before the seq arrived",
                  before_box is not None,
                  f"after {time.time() - t0:.1f}s")

            # 位置判据：气泡底边紧贴视口底（composer 顶之上一点点）。
            if before_box is not None and before_comp is not None:
                gap = before_comp - before_box[3]
                check("the sent bubble sits at the viewport bottom before seq",
                      0 <= gap <= 350,
                      f"gap={gap}px bubble_bottom={before_box[3]} composer_top={before_comp} "
                      f"at {time.time() - t0:.1f}s")
            else:
                check("the sent bubble sits at the viewport bottom before seq", False,
                      f"bubble={'yes' if before_box else 'no'} composer={'yes' if before_comp else 'no'}")

            # ---- 等 seq 落地（网关库出现 direction=app 的那一行）----------------------
            seq = None
            t_seq = None
            deadline = time.time() + 40
            while time.time() < deadline:
                seq = await app_row_seen(store, SENT)
                if seq is not None:
                    t_seq = time.time()
                    break
                await asyncio.sleep(0.5)
            check("the gateway assigned a seq (grace window expired)", seq is not None,
                  f"seq={seq} delay={t_seq - t0:.1f}s" if seq else "no app row within 40s")
            if seq is None:
                return 1

            # 给 App 一点时间把 seq 拉回来（seedHistory → 内存 → 重组），再量一次位置。
            await asyncio.sleep(3.0)
            # 同上：这 3s 里 App 若被重建到会话列表，`sent_bubble` 在聊天屏之外返回 None ⇒ 落成假的
            # 「气泡不见了」（after=no）。先确认/拉回探针聊天，再读位置。断言/阈值不变。
            await reopen_probe_chat()
            after = sent_bubble()
            if before_box is not None and after is not None:
                dy = abs(after["box"][1] - before_box[1])
                check("no second jump after the seq arrived (viewport position stable)",
                      dy <= 80,
                      f"top_y before={before_box[1]} after={after['box'][1]} |Δy|={dy}px "
                      f"delay={t_seq - t0:.1f}s")
            else:
                check("no second jump after the seq arrived (viewport position stable)",
                      after is not None,
                      f"bubble still on screen={'yes' if after else 'no'}")

            # ---- 对照：用户先往上滑（读历史），再来一条入站消息，不许被拽回底部 -----------
            await asyncio.sleep(1.0)

            # 抖动守卫（M-759，M-1059 从「只守卫滑历史段」扩到「每次读聊天前」）：末尾那条断言读
            # 的是**整屏**。若 App 在滑进历史之前已不在探针聊天（被系统回收后回到会话列表 / 重新
            # 布局），会话列表里**这条会话行**的预览正是最新文本 ⇒ 读数变成假"视口被拽回"，而聊天
            # 本身没动过（同一代码实测一红一绿：run 20261202-063631-f1f7 红 / run 20261202-064655-2478
            # 绿）。判据本体不变（marker 仍不得出现在聊天里）：先确认探针聊天在前台**且停在尾部**
            # （`ensure_probe_chat` 的成功条件含聊天页专有的输入框占位，单看 `seed 11` 会在列表预览
            # 上误判 —— 040616 的假绿守卫即此）。观察窗 / 阈值 / 断言一字不改。
            await ensure_probe_chat()

            def in_history() -> bool:
                rows = texts()
                newest_gone = not any(x.startswith(f"seed {N_SEED - 1:02d}") for x in rows)
                early_visible = sum(
                    1 for i in range(4) if any(f"seed {i:02d}" in x for x in rows)) >= 2
                return newest_gone and early_visible

            scrolled = False
            for _ in range(12):
                if in_history():
                    scrolled = True
                    break
                device_ui.swipe(540, 700, 540, 1800, 300)  # 手指向下 = 看更早的消息
                await asyncio.sleep(0.5)
            check("the user really scrolled into history (newest seed gone, older seeds visible)",
                  scrolled, " | ".join(texts())[:120])

            marker = f"arrive while reading {RUN}"
            await node.send_str(json.dumps({
                "op": "message", "target": {"profile": PROFILE}, "node": NODE,
                "text": marker, "msg_id": f"sf-arr-{RUN}",
            }))
            await asyncio.sleep(3.0)
            # 这 3s 里 App 若又飘回会话列表（040616），列表预览里就会出现 marker ⇒ 假红。先回到
            # 聊天页并重新滑进历史，再读（断言不变：marker 仍不得出现在聊天里）。
            if not in_probe_chat():
                await reopen_probe_chat()
                for _ in range(12):
                    if in_history():
                        break
                    device_ui.swipe(540, 700, 540, 1800, 300)
                    await asyncio.sleep(0.5)
            marker_visible = any(marker in t for t in texts())
            check("an incoming message while reading history did not yank the viewport",
                  not marker_visible,
                  f"marker_visible={'yes' if marker_visible else 'no'} "
                  f"| {' | '.join(texts())[:120]}")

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
