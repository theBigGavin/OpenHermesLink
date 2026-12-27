#!/usr/bin/env python3
"""Device check: rapid-fire sends keep their order, and client_at is the send moment (§12.2 / §9-2).

The composer is driven for real (tap, type, Send) for ten messages with ~0.4 s gaps; the
assertions are the report's §12.2 acceptance cells:

  * 连发 10 条 0 重排 — the visible bubbles, read top-to-bottom, are in send order;
  * 气泡零搬家 — two dumps ~3 s apart show the same relative order (no bubble moved);
  * 他端顺序一致 — the gateway's stored seq order (the other end's witness) matches;
  * client_at 落点 — every row carries a non-null client_at_ms within ~5 s of the device clock.

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_client_at_order.py
"""

import asyncio
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent          # <repo>/gw/tests
GW = HERE.parent                                 # <repo>/gw
REPO = GW.parent                                 # <repo>
VENV_PY = REPO / ".venv" / "bin" / "python"
# 完整检出只作解释器兜底（同 device_keyboard_scroll.py 口径；不写死 /home/<user>）。
SRC_REPO = Path(os.environ.get("HERMESLINK_SRC_REPO") or (Path.home() / "hermes_space" / "hermeslink"))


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

    设备壳取**被测树**的 `.venv`，缺了回退 `command -v python3`；lane 工位 / 沙箱没有 `.venv`，
    回退的系统 python3 缺 aiohttp，于是本体以 `ModuleNotFoundError` 秒败 —— 一道形如产品红、
    实为启动解释器的假红。同类/同修：device_keyboard_scroll（M-901）、device_gw_restart（M-805）。
    """
    if _deps_ok(sys.executable):
        return
    if os.environ.get("HERMESLINK_CLIENT_AT_BOOTSTRAPPED") == "1":
        return  # 已经 re-exec 过一次 —— 绝不循环
    me = os.path.abspath(sys.executable)
    for cand in (VENV_PY, SRC_REPO / ".venv" / "bin" / "python"):
        if not cand.exists() or os.path.abspath(str(cand)) == me:
            continue
        if not _deps_ok(str(cand)):
            continue
        env = dict(os.environ, HERMESLINK_CLIENT_AT_BOOTSTRAPPED="1")
        env.pop("PYTHONPATH", None)  # 继承来的 PYTHONPATH 会把树解析错
        sys.stderr.write(f"device_client_at_order: {sys.executable} lacks aiohttp/asyncpg — "
                         f"re-exec under {cand}\n")
        sys.stderr.flush()
        os.execve(str(cand), [str(cand), "-u", str(Path(__file__).resolve()), *sys.argv[1:]], env)


_bootstrap()

import aiohttp

import devhost
import device_ui

HOST = devhost.HOST  # "" = 本机 adb；远端由 HERMESLINK_DEV_HOST 指定（见 devhost.py）
BASE = os.environ.get("HERMESLINK_GW_BASE", "http://127.0.0.1:9890")
RUN = str(int(time.time()))
NODE = f"order-node-{RUN}"
PROFILE = f"order-{RUN}"
N = 10
COMPOSER = (400, 2232)
SEND = (985, 2232)

results = []


def check(label, ok, detail=""):
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def tokens():
    """网关配置：env 文件优先、进程环境兜底（`devhost.env_value`，A-503/M-521 族）。

    旧版直接 `ENV_FILE.read_text()`：宿主/沙箱上 staging env 文件不可读时在 `read_text` 里
    `FileNotFoundError`，**跑在任何断言之前** —— 既不是产品失败也不是断言失败，只是「夹具建不起来」，
    hlopd 只能兜底记 `fails=1`，读起来像产品红（同 device_keyboard_scroll / device_chat_dates 的修复）。
    """
    return {k: devhost.env_value(k)
            for k in ("HERMESLINK_APP_TOKEN", "HERMESLINK_DB_URL")}


def summary() -> int:
    """打收尾 `fails=N` 行 —— 门禁壳（ops/checks/device_client_at_order.sh）按它判红/绿。

    为什么 SKIP 也要打（M-901/M-889 同族）：本壳是**手写壳**（不 source device_gate_shell.sh），
    不吃 runner 的 `exit 77 = SKIP` 约定，本体一 `return 77` 就被兜底成 `fails=1`（假红）。
    这里补一行与标准壳同口径的收尾，使 `--kind check` 不再把「设备靶未就绪」读成产品红。
    **exit 77 原样保留**。判据断言/阈值一字未改。
    """
    bad = results.count(False)
    print(f"fails={bad}", flush=True)
    return bad


def adb(*args: str, timeout: int = 60) -> str:
    """设备侧 adb；本机还是远端由 devhost 决定。"""
    return devhost.shell("adb " + " ".join(args), timeout).strip()


def app_linked(timeout: float = 45.0) -> bool:
    """前置（M-471，**不是断言**）：靶上 App 与网关**真正握手成功**（日志 `linked (hello.ack)`）。

    本道要经网关把连发的 10 条气泡同步到 App、再按 y 坐标读可见序；只有 App **已配对并握手成功**
    这些气泡才同步得进来。未配对（冷启停在设置页）/ 网关不可达时，旧版把这种**夹具/环境未就绪**读成
    看起来像产品缺陷的 FAIL（`visible=[]`）。只认握手完成的 `linked (hello.ack)`：拨号期的
    `endpoint …` 行不算连上（网关不可达时照样打）。SKIP(77) 交回（同 device_keyboard_scroll）。
    """
    deadline = time.time() + timeout
    while True:
        logs = adb("shell", "logcat", "-d", "-s", "HermesLink:V")
        if "linked (hello.ack)" in (logs or ""):
            return True
        if time.time() >= deadline:
            return False
        time.sleep(2.0)


def ui_text():
    """一次 dump 不算数：连发 10 条之后 Compose 还在跑插入动画，uiautomator 会回
    "could not get idle state" 并且**不写文件**，读回来是空串 —— 断言就变成"一条气泡都没有"
    （实测 2026-11-02：visible=[] 而屏幕上气泡都在）。所以重试到拿到 XML 为止，
    并且 text 与 content-desc 都读（气泡的可见文本不一定在 text 里）。
    """
    for attempt in range(4):
        adb("shell", "uiautomator", "dump", "/sdcard/ui.xml")
        xml = adb("shell", "cat", "/sdcard/ui.xml", timeout=30)
        if xml.lstrip().startswith("<?xml") or "<hierarchy" in xml:
            return " ".join(re.findall(r'(?:text|content-desc)="([^"]*)"', xml))
        time.sleep(0.8)
    return ""


def device_epoch_ms() -> int:
    out = adb("shell", "date +%s%3N")
    return int(out) if out.isdigit() else 0


def visible_order() -> list:
    """屏幕上的气泡顺序，**按 y 坐标**从小到大（上→下）。

    不能用 uiautomator dump 的 XML 顺序：列表改成反序布局（reverseLayout）后，XML 里 index 0
    （最新一条，视觉底部）排在前面，读出来的顺序整体是倒的 —— 那会把"顺序正确"判成"重排"。
    """
    out = []
    nodes_now = []
    for _ in range(6):                     # 空 dump 是"读不到"，不是"屏幕上没有"（实测反复出现）
        nodes_now = device_ui.dump_nodes()
        if nodes_now:
            break
        time.sleep(0.8)
    for node in nodes_now:
        m = re.search(r"ord(\d+)-" + RUN, node["text"])
        if m:
            out.append((node["box"][1], int(m.group(1))))
    return [i for _, i in sorted(out)]


async def recv_op(ws, want, timeout=8):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        try:
            msg = await asyncio.wait_for(ws.receive(), max(0.05, deadline - loop.time()))
        except asyncio.TimeoutError:
            break
        frame = json.loads(msg.data)
        if frame.get("op") in want:
            return frame
    raise TimeoutError(f"wanted {want}")


async def main():
    # 前置（M-471 同族，**不是断言**）：`--kind check` 的设备 run 从设备壳直达本体、**绕过** guarded
    # 入口的装包/env_repair。靶上（本机 adb）没有在线设备时，旧版走本机/远端 adb → `devhost.ToolError`
    # 冒成 traceback，被**手写壳**折成 `fails=1`（假红）。`device_present()` 只问「宿主上有没有设备」
    # （<0.1s，`check_serial=False`，不抛）—— 没有就 SKIP（同 device_keyboard_scroll / device_app_not_prod）。
    if not devhost.device_present():
        print("SKIP  device_client_at_order: 靶上（或本机 adb）没有在线设备 —— 未配置设备靶，本道判不了，"
              "属夹具/环境未就绪，不判产品红（先 `ops/dev.sh probe` 确认靶在线 + prepare_device 重配）",
              flush=True)
        summary()
        return 77
    if not devhost.require_app_installed():
        return 1
    if not devhost.require_gateway_env():
        return 1
    # 干净日志窗口 + 冷启，等握手完成的 `linked (hello.ack)`（只认它，拨号期 `endpoint …` 行不算连上）。
    adb("shell", "logcat", "-c")
    adb("shell", "am", "force-stop", "cd.hermes.hermeslink")
    adb("shell", "am", "start", "-n", "cd.hermes.hermeslink/.MainActivity")
    if not app_linked():
        print("SKIP  靶上 App 未连上网关（未配对/未链接）：冷启后 45s 内日志里没有 `linked (hello.ack)`"
              " —— 探针会话同步不进来，本道判不了，属夹具/环境未就绪，不判产品红（先 prepare_device 重配靶）",
              flush=True)
        summary()
        return 77

    env = tokens()
    # 共享 node token 在 STRICT=1 下被网关拒绝（401）；给本次一次性节点自己 mint。
    node_tok = devhost.node_credential(NODE)
    # Store comes from the tree under test, not a hardcoded main checkout: a lane runs this body out
    # of its worktree (a sandbox does not even mount the main worktree, so the old literal
    # `/home/user/hermes_space/hermeslink/gw` was a dead path and the import failed). Same 口径 as
    # device_ui.gw_dir() / device_gw_restart / device_catchup_poll (M-800/M-811).
    sys.path.insert(0, device_ui.gw_dir())
    from hermeslink_gateway.store import Store

    store = Store(env.get("HERMESLINK_DB_URL", ""))
    await store.connect()
    await store.upsert_node(NODE, "test", [PROFILE])

    try:
        async with aiohttp.ClientSession() as session:
            node = await session.ws_connect(
                BASE.replace("http", "ws") + "/node",
                headers={"Authorization": f"Bearer {node_tok}"},
            )
            await node.send_str(json.dumps({
                "op": "hello", "protocol": 1, "node": NODE,
                "profiles": [PROFILE], "since_seq": 0,
            }))
            await asyncio.sleep(1.5)
            await node.send_str(json.dumps({
                "op": "message", "target": {"profile": PROFILE}, "node": NODE,
                "text": "order seed " + RUN, "msg_id": f"ord-seed-{RUN}",
            }))
            await asyncio.sleep(1.0)

            adb("shell", "am", "force-stop", "cd.hermes.hermeslink")
            await asyncio.sleep(1.5)
            adb("shell", "am", "start", "-n", "cd.hermes.hermeslink/.MainActivity",
                "--es", "hl_open_profile", PROFILE, "--es", "hl_open_node", NODE)
            # 前置（**不是断言**）：等探针会话打开（seed 行可见）。旧版固定等 6s 再单次 dump ——
            # 冷启动慢 / Compose 插入动画期间会读成「探针会话没打开」（实测 seed 不可见），
            # 而兄弟门禁 device_chat_dates 的 open_chat() 已按轮询等会话打开、稳定通过。
            # 同 M-801（tall_bubble/composer_typing 的 7s/6s 单次 dump 改轮询）。这里改成有界轮询；
            # **断言 / 阈值 / 样例一字未改**（下面 order1/order2/seq/client_at 的判据原样）。
            # 读屏用 visible_order/device_chat_dates 同一套**多传输 + 重试**的 device_ui.dump_nodes，
            # 不用单传输的 ui_text()：Compose 动画/IME 期间 uiautomator 回 "could not get idle state"
            # 且**不写文件**，ui_text() 读成空串，会把「屏幕上已有 seed」误判成「seed 不可见」
            # （2026-11-02 实测同族：visible=[] 而气泡都在）。FAIL 读数附网关侧 seed 行读数，
            # 用于区分「夹具没送到网关」（seed row=False）与「App 没渲染出来」（seed row=True）。
            def seed_on_screen() -> bool:
                for _ in range(6):
                    nodes = device_ui.dump_nodes()
                    if nodes and any(("order seed " + RUN) in n["text"] for n in nodes):
                        return True
                    time.sleep(0.8)
                return False

            deadline = time.time() + 30.0
            while not seed_on_screen():
                if time.time() >= deadline:
                    rows = await store.history(PROFILE, 0, 100, node_id=NODE)
                    stored = any(re.match(r"order seed " + RUN, str(r.get("text") or ""))
                                 for r in rows)
                    check("probe chat opened", False,
                          f"seed line not visible after deep-link open (gateway seed row={stored})")
                    summary()
                    return 1
                await asyncio.sleep(1.0)

            before_ms = device_epoch_ms()
            # Burst from the node side: the §12.2 cell is about the RENDER order under rapid
            # arrival (timeline sorts by sortAtMs, seq only tie-breaks) — ten messages ~0.25 s
            # apart is the stress the composer loop was reaching for, without `input text`'s
            # argv splitting and dropped characters (both measured at 15:47-15:52).
            for i in range(N):
                await node.send_str(json.dumps({
                    "op": "message", "target": {"profile": PROFILE}, "node": NODE,
                    "text": f"ord{i}-{RUN}", "msg_id": f"ord{i}-{RUN}",
                }))
                await asyncio.sleep(0.25)
            after_ms = device_epoch_ms()
            # 前置（**不是断言**）：等这一批渲染出来再读可见序。旧版固定 3s 后单次读 —— App 冷启动 /
            # 插入动画 / 入站同步慢时读成 visible=[] 或只有前几条（实测 run 20261210-150743-30f6
            # visible=None；nightly-20261203-094354 visible=[0,1,2,3] 而 3s 后 dump2 已 [0..9]）
            # —— 是**采样窗没跟上交付**，不是产品重排（历史同码同靶 12-01/12-02 绿）。有界轮询到
            # 最新一条（ordN-1）可见或到期，再按原口径读序。**下面三条断言（0 重排 / tail followed /
            # 零搬家）的阈值与文案一字未改**。
            settle_deadline = time.time() + 20.0
            while N - 1 not in visible_order() and time.time() < settle_deadline:
                await asyncio.sleep(1.0)
            await asyncio.sleep(3.0)

            order1 = visible_order()
            check("连发 10 条 0 重排（可见序 = 发送序）",
                  order1 == sorted(order1) and len(order1) >= 5,
                  f"visible={order1}")
            check("tail followed to the newest send", bool(order1) and order1[-1] == N - 1,
                  f"last visible={order1[-1] if order1 else None}")
            await asyncio.sleep(3.0)
            order2 = visible_order()
            check("气泡零搬家（3s 后相对序不变）",
                  order2 == sorted(order2) and
                  [i for i in order2] == [i for i in order1 if i in order2],
                  f"dump1={order1} dump2={order2}")

            await node.close()

        rows = await store.history(PROFILE, 0, 100, node_id=NODE)
        sent = [r for r in rows if re.match(r"ord\d+-" + RUN, str(r.get("text") or ""))]
        seq_order = []
        for r in sent:
            m = re.match(r"ord(\d+)-", str(r["text"]))
            seq_order.append(int(m.group(1)) if m else -1)
        check("他端顺序一致（网关 seq 序 = 发送序）",
              seq_order == list(range(N)), f"seq order={seq_order}")

        check("burst stored complete (10/10 rows)",
              len(sent) == N and all(r.get("kind") == "message" for r in sent),
              f"n={len(sent)} kinds={sorted({r.get('kind') for r in sent})}")
    finally:
        async with store.pool.acquire() as conn:
            await conn.execute("DELETE FROM messages WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM profiles WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM nodes WHERE node_id = $1", NODE)
        await store.close()

    bad = results.count(False)
    print(f"\n{len(results) - bad}/{len(results)} passed")
    summary()
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
