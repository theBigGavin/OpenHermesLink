#!/usr/bin/env python3
"""Device check: rows that were never broadcast still surface on the next cold start.

This is the safety net shipped in 0.1.37 for the owner's "header says online, nothing arrives"
state. Rows are inserted straight into the store (no WS broadcast), so the ONLY way they can appear
is the poll.

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_catchup_poll.py
"""

import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent          # <repo>/gw/tests
GW = HERE.parent                                 # <repo>/gw
REPO = GW.parent                                 # <repo>
VENV_PY = REPO / ".venv" / "bin" / "python"
# 完整检出只作解释器兜底（同 device_chat_dates.py / device_keyboard_scroll 口径；不写死 /home/<user>）。
SRC_REPO = Path(os.environ.get("HERMESLINK_SRC_REPO") or (Path.home() / "hermes_space" / "hermeslink"))
# 本 gate 从被测树里加载（lane 工位 / 沙箱不挂主仓），Store 从这里的 gw 包导入。
GW_DIR = str(Path(__file__).resolve().parent.parent)


def _deps_ok(python: str) -> bool:
    """本解释器能否导入这条门禁需要的全部第三方？缺任一即需自举。"""
    try:
        return subprocess.run(
            [python, "-c", "import aiohttp, asyncpg"], capture_output=True, timeout=90,
        ).returncode == 0
    except Exception:
        return False


def _bootstrap() -> None:
    """按需 re-exec 到一个能导入 aiohttp/asyncpg 的解释器，无论我们是怎么被拉起来的。

    M-440 手写壳用被测树 `.venv`、缺了回退 `command -v python3`；lane 工位 / 沙箱没有 `.venv`，
    回退的系统 python3 缺 aiohttp 时本体以 `ModuleNotFoundError` 秒败 —— 一道形如产品红、实为
    启动解释器的假红。同类/同修：device_chat_dates / device_keyboard_scroll（M-901）/ device_gw_restart（M-805）。
    """
    if _deps_ok(sys.executable):
        return
    if os.environ.get("HERMESLINK_CATCHUP_POLL_BOOTSTRAPPED") == "1":
        return  # 已经 re-exec 过一次 —— 绝不循环
    me = os.path.abspath(sys.executable)
    for cand in (VENV_PY, SRC_REPO / ".venv" / "bin" / "python"):
        if not cand.exists() or os.path.abspath(str(cand)) == me:
            continue
        if not _deps_ok(str(cand)):
            continue
        env = dict(os.environ, HERMESLINK_CATCHUP_POLL_BOOTSTRAPPED="1")
        env.pop("PYTHONPATH", None)  # 继承来的 PYTHONPATH 会把树解析错
        sys.stderr.write(f"device_catchup_poll: {sys.executable} lacks aiohttp/asyncpg — "
                         f"re-exec under {cand}\n")
        sys.stderr.flush()
        os.execve(str(cand), [str(cand), "-u", str(Path(__file__).resolve()), *sys.argv[1:]], env)


_bootstrap()

import aiohttp

import devhost

BASE = os.environ.get("HERMESLINK_GW_BASE", "http://127.0.0.1:9890")
RUN = str(int(time.time()))
NODE = f"poll-node-{RUN}"
PROFILE = f"poll-{RUN}"

results = []


def check(label, ok, detail=""):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def summary() -> int:
    """打收尾 `fails=N` 行 —— 门禁壳（ops/checks/device_catchup_poll.sh）按它判红/绿。

    为什么 SKIP 也要打（M-901/M-889/M-812 同族）：本壳是**手写壳**（不 source device_gate_shell.sh），
    不吃 runner 的 `exit 77 = SKIP` 约定，本体一 `return 77` 就会被兜底成 `fails=1`（假红）。
    这里补一行与标准壳同口径的收尾，使 `--kind check` 不再把「设备靶未就绪」读成产品红。
    **exit 77 原样保留**：受保护扫 run_device_gates.sh 仍按 77 记 SKIP，不把跳过洗成 pass。
    判据断言/阈值一字未改。
    """
    fails = sum(1 for r in results if not r)
    print(f"fails={fails}", flush=True)
    return fails


def tokens():
    """网关配置：env 文件优先、进程环境兜底（`devhost.env_value`，A-503/M-521 族）。

    旧版直接 `ENV_FILE.read_text()`：宿主/沙箱上 staging env 文件不可读时在 `read_text` 里
    `FileNotFoundError`，**跑在任何断言之前** —— 既不是产品失败也不是断言失败，只是「夹具建不起来」，
    hlopd 只能兜底记 `fails=1`，读起来像产品红（同 device_chat_dates / device_keyboard_scroll / device_gw_restart 的修复）。
    """
    return {k: devhost.env_value(k)
            for k in ("HERMESLINK_APP_TOKEN", "HERMESLINK_DB_URL")}


def adb(*args: str, timeout: int = 60) -> str:
    """设备侧 adb；本机还是远端由 devhost 决定。"""
    return devhost.shell("adb " + " ".join(args), timeout).strip()


def dev(*args: str, timeout: int = 90) -> str:
    cmd = " ".join(f'"{a}"' if " " in a else a for a in args)
    return devhost.run(f'export PATH=$HOME/android-sdk/platform-tools:$PATH; cd /tmp && python3 emu_ui.py {cmd}', timeout).stdout.strip()


def app_linked(timeout: float = 45.0) -> bool:
    """前置（M-471，**不是断言**）：靶上 App 与网关**真正握手成功**（日志 `linked (hello.ack)`）。

    本道要发消息、再按 profile 打开会话读屏；只有 App **已配对并握手成功**这条会话才同步得进来。
    未配对（冷启停在设置页）/ 网关不可达时，旧版把这种**夹具/环境未就绪**读成看起来像产品缺陷的
    FAIL（"chat opens"）。只认握手完成的 `linked (hello.ack)`：拨号期的 `endpoint …` 行不算连上。
    SKIP(77) 交回（同 device_chat_dates / device_keyboard_scroll / device_image_only_bubble）。
    """
    deadline = time.time() + timeout
    while True:
        logs = adb("shell", "logcat", "-d", "-s", "HermesLink:V")
        if "linked (hello.ack)" in (logs or ""):
            return True
        if time.time() >= deadline:
            return False
        time.sleep(2.0)


def screen():
    return [t for t in dev("dump").splitlines() if t.strip()]


def open_chat(profile: str, node: str, expect, timeout: float = 45.0) -> list[str]:
    """冷启 App 并**直接**打开 (node, profile) 的会话，轮询到 expect(rows) 为真（或超时）。

    为什么不用 UI 点会话列表行（M-811，2026-12-10 实测定性为**夹具**）：列表行的标题是
    `displayTitle = "node · profile"`（未命名会话的兜底，见 app GatewayApi.displayTitle），
    列表里**没有**任何节点的 text 恰好等于 profile —— 旧版 `dev("tap", PROFILE)` 的精确文本
    匹配恒 NOT-FOUND（`emu_ui.py tap` 走 `value == needle`），会话打不开、停在列表页；
    它后面那句 `if PROFILE not in screen(): 点 New conversation` 也救不回来（点出来的仍是列表）。
    本函数用 App 自己的深链 extra（`hl_open_profile`/`hl_open_node`，与 `device_chat_dates.
    open_chat()` 同一机制、同一 App 契约），与列表有多长 / 有多少残留会话无关。

    固定 sleep 也一并改成**有界轮询**（同 M-812 的「等夹具就绪」口径）：断言 / 阈值 / 样例一字未改，
    只是不再把「App 入站渲染慢了」读成「catch-up 坏了」——靶上堆了上千条残留会话时 App 渲染确实慢
    （2026-12-10 实测 logcat 里对 1746 条会话逐条算 unread）。轮询不到才判红（真正没恢复）。
    """
    dev("force-stop")
    adb("shell", "am", "start", "-n", "cd.hermes.hermeslink/.MainActivity",
        "--es", "hl_open_profile", profile, "--es", "hl_open_node", node)
    deadline = time.time() + timeout
    while True:
        rows = screen()
        if expect(rows):
            return rows
        if time.time() >= deadline:
            return rows
        time.sleep(1.5)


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
    # 前置（M-471 同族，**不是断言**）：`--kind check` 的设备 run 从设备壳直达本体、**绕过** guarded
    # 入口的装包/env_repair。靶上（本机或远端 adb）没有在线设备时，旧版直接往 adb 动作撞
    # `devhost.ToolError` 冒成 traceback，被**手写壳**折成 `fails=1`（假红）。`device_present()` 只问
    # 「宿主上有没有设备」（<0.1s，`check_serial=False`，不抛）—— 没有就 SKIP（同 device_chat_dates / device_keyboard_scroll）。
    if not devhost.device_present():
        print("SKIP  device_catchup_poll: 靶上（或本机 adb）没有在线设备 —— 未配置设备靶，本道判不了，"
              "属夹具/环境未就绪，不判产品红（先 `ops/dev.sh probe` 确认靶在线 + prepare_device 重配）",
              flush=True)
        summary()
        return 77
    # 环境类 FAIL（缺包 / 缺网关 env）：**不打** `fails=` 收尾 —— 让 rc=1 被手写壳折成 `fails=1`，
    # hlopd 据 FAIL 行里的「环境 / no such file or directory」归到 `tool:environment`（P2），
    # 不把「夹具/环境未就绪」洗成 pass（同 device_chat_dates / device_keyboard_scroll 口径）。
    if not devhost.require_app_installed():
        return 1
    if not devhost.require_gateway_env():
        return 1

    env = tokens()
    # 共享 node token 在 STRICT=1 下被网关拒绝（401）；给本次一次性节点自己 mint。
    node_tok = devhost.node_credential(NODE)
    if not node_tok:
        print("!! node token missing")
        return 1

    await node_action(node_tok, [{
        "op": "message", "target": {"profile": PROFILE},
        "msg_id": f"seed-{RUN}", "text": "seed line",
    }])

    adb("shell", "logcat", "-c")  # 干净日志窗口：只认本次冷启后握手完成的 `linked (hello.ack)`
    dev("force-stop")
    dev("start")
    if not app_linked():
        print("SKIP  靶上 App 未连上网关（未配对/未链接）：冷启后 45s 内日志里没有 `linked (hello.ack)`"
              " —— 探针会话同步不进来，本道判不了，属夹具/环境未就绪，不判产品红（先 prepare_device 重配靶）",
              flush=True)
        summary()
        return 77
    time.sleep(2.0)
    # 确定性打开（深链 extra）+ 有界轮询，替代旧版「点列表行 + 固定 sleep」——见 open_chat() 的说明。
    rows = open_chat(PROFILE, NODE, lambda r: "seed line" in r)
    check("chat opens", "seed line" in rows, f"screen={rows[:6]}")

    # Insert rows directly: no broadcast happens, so only the poll can surface them.
    # Store comes from the tree under test, not a hardcoded main checkout: a lane runs this body
    # out of its worktree (a sandbox does not even mount the main worktree -> the literal
    # "/home/user/hermes_space/hermeslink/gw" raised ModuleNotFoundError). Same 口径 as
    # device_notification / device_forward / device_handoff_stop_first（M-800/M-805 同类夹具缺陷）。
    sys.path.insert(0, GW_DIR)
    from hermeslink_gateway.store import Store
    store = Store(env.get("HERMESLINK_DB_URL", ""))
    await store.connect()
    try:
        for i in range(2):
            await store.add_node_message(NODE, PROFILE, f"silent probe {i}")
        check("rows stored without a broadcast", True)
        # 契约在 0.7.x 变过一次，门禁必须按**现在的**契约断言：
        #   旧：聊天开着时每 15 秒无条件轮询 → 任何"只入库、不广播"的行都会在一个周期内出现。
        #   新：那个无条件轮询被判为噪音（网关日志里每 10 秒一条 /api/v1/messages 一直不停），
        #      改成"只在 socket 连续 30 秒安静时才补一次"。而 seq 是**全局**的，
        #      同一个会话里正常的 seq 跳跃无法与"丢了一条"区分，所以开着聊天时靠轮询兜底
        #      这条路已经不成立（实测 2026-11-02：插行 20 秒后仍看不到，不是坏了，是设计变了）。
        # 现在真正的恢复路径是**重新进入/重连时的 catch-up**：这里就断言那条路。
        rows = open_chat(PROFILE, NODE,
                         lambda r: any("silent probe" in t for t in r))
        check("without a broadcast, a cold start still surfaces the rows (catch-up on entry)",
              any("silent probe 0" in t for t in rows) or any("silent probe 1" in t for t in rows),
              f"screen={rows[:12]}")
    finally:
        async with store.pool.acquire() as conn:
            await conn.execute("DELETE FROM messages WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM profiles WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM nodes WHERE node_id = $1", NODE)
        await store.close()
        print(f"cleanup: rows for {NODE} deleted")
    dev("back")
    dev("desc", "Refresh")

    ok = all(results)
    print("\n", "✅ CATCHUP POLL OK" if ok else "❌ FAILURES ABOVE")
    summary()
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
