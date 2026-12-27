#!/usr/bin/env python3
"""门禁：智能交接先 /stop 再发指令——压缩被阻塞但 agent 仍在干活时，交接指令不能排在活后面。

Owner 实测的 bug：压缩异常（阻塞）触发交接，但 agent 的当前 turn 没结束，【自动交接】指令
只是排队，永远不被处理。修复后 startHandoff 的顺序必须是：CAS 认领 → stop 当前 turn →
等 turn 落地 → 发交接指令。这条门禁从**节点侧**断言帧顺序：先收到 stop，后收到含
【自动交接】的 deliver。

链路全真：假节点发出压缩阻塞警告原文 → 网关广播 handoff.alert → App 出现「立即交接」→
模拟器真点按钮 → 假节点记录收到的帧序列。

前置：靶上 App 必须已配对并连上网关。未配对时（重装 / 冷启动后，屏上是设置页「未配置」）
会话列表里不会出现夹具会话 —— 这是**夹具/环境未就绪**，记 SKIP(77) 不判产品红（M-471；
与 device_forward / device_handoff_gate 同口径）。

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_handoff_stop_first.py
"""

import asyncio
import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import aiohttp

import devhost
import device_ui as ui

HOST = devhost.HOST  # "" = 本机 adb；远端由 HERMESLINK_DEV_HOST 指定（见 devhost.py）
BASE = "http://127.0.0.1:9890"
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
RUN = str(int(time.time()))
NODE = f"hs-node-{RUN}"
PROFILE = f"hs-{RUN}"
START_LABELS = ("Start handoff", "立即交接")
# Same markers the gateway keys on (_is_compression_blocked_warning).
BLOCKED_WARNING = (
    "⚠ Context is over the compression threshold and compression is currently blocked. "
    "Please hand off to a new session."
)

results = []


def check(label, ok, detail=""):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def tokens():
    """Gateway config for the fixture: the staging env file first, then the process environment.

    Reading ENV_FILE with a bare `read_text()` crashes with FileNotFoundError *before the first
    assertion* wherever the config is injected as HERMESLINK_* (or the sandbox does not mount the
    file) — the fixture then dies and the runner records a red that judged nothing (run
    20261120-105206-ed24; same class as device_forward / device_handoff_gate / device_diagnostics,
    M-521 / M-522 / M-517). devhost.env_value() is the suite's one source with that
    file-then-environment fallback, so use it instead of a second copy of the read.
    """
    out = {}
    try:
        for line in ENV_FILE.read_text().splitlines():
            if "=" in line and line.startswith("HERMESLINK_"):
                k, v = line.split("=", 1)
                out[k] = v.strip()
    except OSError:
        pass
    for key in ("HERMESLINK_APP_TOKEN", "HERMESLINK_DB_URL"):
        out.setdefault(key, devhost.env_value(key))
    return out


def ssh(cmd: str, timeout: int = 90) -> str:
    """设备侧命令；本机还是远端由 devhost 决定。"""
    return devhost.shell(cmd, timeout)


def dev(*args: str, timeout: int = 90) -> str:
    cmd = " ".join(f'"{a}"' if " " in a else a for a in args)
    return ssh(f'export PATH=$HOME/android-sdk/platform-tools:$PATH; cd /tmp && python3 emu_ui.py {cmd}',
               timeout).strip()


def screen_text() -> str:
    return " | ".join(t for t in dev("dump").splitlines() if t.strip())


def app_linked() -> bool:
    """Is the target app actually linked to the gateway under test?

    Two same-source signals, either present means "the app reached the gateway":
      * an `endpoint …` logcat line — devhost.app_endpoint(), the same signal device_pad_three_column uses;
      * the canonical `linked (hello.ack)` line prepare_device.sh / the runbook judge "paired" by.

    Only when NEITHER is present is the app unpaired (fixture/environment → SKIP, M-471). When it IS
    linked but the fixture chat never opened, that is a product failure, not a fixture one. The
    earlier check used the endpoint line alone, so a linked app that logged hello.ack but no endpoint
    line was misread as "unpaired" and a real product failure got masked as a SKIP. Same口径 as
    device_forward / device_handoff_gate (M-521 / M-522).
    """
    if devhost.app_endpoint():
        return True
    logs = devhost.shell("adb logcat -d -s HermesLink:V", 45)
    return "linked (hello.ack)" in (logs or "")


def post_json(path: str, token: str, body: dict) -> int:
    req = urllib.request.Request(
        BASE + path, data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status
    except Exception as exc:
        return getattr(exc, "code", -1)


async def cleanup(env):
    # Store comes from the tree under test, not a hardcoded path to the main repo: a lane runs this
    # body out of its worktree (and a sandbox does not mount the main worktree -> the literal
    # "/home/user/hermes_space/hermeslink/gw" raised ModuleNotFoundError after the assertions,
    # killing the summary line too). Same 口径 as device_forward / device_handoff_gate.
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from hermeslink_gateway.store import Store
    store = Store(env.get("HERMESLINK_DB_URL", ""))
    await store.connect()
    try:
        async with store.pool.acquire() as conn:
            await conn.execute("DELETE FROM messages WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM profiles WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM nodes WHERE node_id = $1", NODE)
    finally:
        await store.close()
    dev("back")


async def main() -> int:
    env = tokens()
    app_tok = env.get("HERMESLINK_APP_TOKEN", "")
    # 夹具 env 读不到（app token / DB 缺失）时，本体会在 mint/建夹具那步 traceback，被账本兜底记成
    # 产品红（run 20261120-105206-ed24 的 `PASS count: 1` 就是这种「判据没判成」的形状）。这是
    # **夹具/环境未就绪**，不是产品缺陷 —— 按 runner 约定记 SKIP(77)，与 device_forward /
    # device_handoff_gate 同口径（M-471：夹具/工具故障不许读成产品红）。
    if not app_tok:
        print("SKIP  网关夹具 env 缺失（HERMESLINK_APP_TOKEN 读不到）：夹具/环境未就绪，"
              "不判产品红（见 devhost.require_gateway_env / infra runbook staging.md）", flush=True)
        return 77
    # 共享 node token 在 STRICT=1 下被网关拒绝（401）；给本次一次性节点自己 mint。
    node_tok = devhost.node_credential(NODE)

    received = []  # frames the node got FROM the gateway, in order

    # 夹具清理必须覆盖**所有**出口，尤其是下面的 SKIP 77：此时节点已 mint、seed 消息已进 staging，
    # SKIP 直接 return 会把 node/profile/messages 残留在共享 staging 库（patrol「库无测试残留」/
    # 「staging 测试节点」会捞到，变成一条新的假红）。try/finally 与 device_handoff_gate /
    # device_forward 同口径 —— 同一类清理只此一处，别在每个 return 前各补一行。
    try:
        async with aiohttp.ClientSession() as session:
            ws = await session.ws_connect(BASE.replace("http", "ws") + "/node",
                                          headers={"Authorization": f"Bearer {node_tok}"})
            await ws.send_str(json.dumps({
                "op": "hello", "protocol": 1, "node": NODE,
                "profiles": [PROFILE], "since_seq": 0,
            }))

            async def reader():
                async for msg in ws:
                    if msg.type != aiohttp.WSMsgType.TEXT:
                        continue
                    frame = json.loads(msg.data)
                    received.append(frame)
                    # The gateway waits for stop.ack before reporting the stop result; answer it.
                    if frame.get("op") == "stop":
                        await ws.send_str(json.dumps({
                            "op": "stop.ack", "target": {"profile": PROFILE}, "stopped": True,
                        }))

            reader_task = asyncio.create_task(reader())
            await asyncio.sleep(0.5)

            # Seed the conversation first.
            await ws.send_str(json.dumps({
                "op": "message", "target": {"profile": PROFILE}, "node": NODE,
                "text": "handoff-stop probe " + RUN, "msg_id": f"hs-seed-{RUN}",
            }))

            # Drive the app INTO the chat first: handoff.alert is a live broadcast, and the app
            # must be linked and looking at the chat when it fires — the same seat the owner was
            # in when he hit the bug.
            dev("force-stop")
            # 干净日志窗口：下面用 App 自己的 `endpoint …` / `linked (hello.ack)` 行判「靶上客户端
            # 有没有连上网关」（见 app_linked()，两个信号二选一）；旧会话残留的这两类行会把
            # 「未配对」误读成「已连接」（logcat 不随重装清）。
            ui.adb("shell", "logcat", "-c")
            dev("start")
            time.sleep(3.0)
            # Start the app twice if the first launch did not take: inside a sweep a leftover system
            # dialog or the launcher can swallow the launch, and then every later tap in this gate lands
            # on nothing while the assertions blame the banner (measured 2026-10-26: 1/5 twice in a row
            # inside sweeps, 5/5 standalone).
            for _ in range(2):
                text = screen_text()
                if PROFILE in text or "Chats" in text or "会话" in text:
                    break
                dev("back")
                dev("start")
                time.sleep(3.0)
            if PROFILE not in screen_text():
                dev("desc", "Refresh")
                row_deadline = time.time() + 40
                while time.time() < row_deadline and PROFILE not in screen_text():
                    time.sleep(2)
            # 探针会话越攒越多，目标行很可能在折叠线以下：dump 里能看到它，但按坐标点会落到
            # 视口外（实测 2026-11-02：tap 返回 tapped，App 其实还在列表页，后面一路判"没有横幅"）。
            # 先滚到它真的在屏幕上，再点。
            ui.scroll_until(PROFILE, max_swipes=6)
            # 列表行把节点和 profile 拼成一条标题（"hs-node-x · hs-x"），精确匹配找不到节点 ——
            # dev("tap", PROFILE) 一直返回 NOT-FOUND，后面每一步都判"没有横幅"（实测 2026-11-02）。
            opened = dev("tap-contains", PROFILE)
            if opened != "tapped":
                opened = dev("tap", PROFILE)
            time.sleep(3.0)
            if opened != "tapped":
                # Say what was on screen instead of letting the banner checks fail for the wrong reason.
                print(f"      (could not open {PROFILE}: screen={screen_text()[:200]})", flush=True)
                # 靶上 App 没连上网关（重装 / 冷启动后未配对，屏上是设置页「未配置」）时，会话列表里
                # 根本不会出现这次夹具的会话 —— 这是**夹具/环境未就绪**（runner 的 env_repair 负责
                # 重建「已配对 + 能 link」），与本体的交接行为无关。M-471：夹具/工具故障不许读成产品红。
                # app_linked() 二选一（`endpoint …` 或 `linked (hello.ack)`）：只认 endpoint 行会把
                # 「已链接但端点已缓存、没打 endpoint 行」的靶误读成未配对，把真产品缺陷遮成 SKIP。
                if not app_linked():
                    print("SKIP  能进到夹具会话（如果打开了 banner 就能点） — 靶上 App 未连上网关"
                          "（未配对 / 未链接）：设备日志里既无 `endpoint …` 行也无 "
                          f"`linked (hello.ack)`；属夹具/环境未就绪，不判产品红 screen={screen_text()[:200]}",
                          flush=True)
                    return 77

            # NOW raise the compression-blocked warning for real.
            #
            # The banner is driven by the LIVE frame, not by history: a warning that lands while the app
            # is still attaching to the socket (or re-linking after the gateway restart in the previous
            # gate) is fetched by REST and never raises the banner. So: send, wait, and if no banner
            # appeared, send the same warning again — the assertion here is about ordering, not about
            # frame delivery, and a one-shot send made this gate flaky inside sweeps only
            # (measured 2026-10-26: 1/5 in two sweeps, 5/5 standalone).
            tapped = False
            for attempt in range(3):
                await ws.send_str(json.dumps({
                    "op": "message", "target": {"profile": PROFILE}, "node": NODE,
                    "text": BLOCKED_WARNING, "msg_id": f"hs-warn-{RUN}-{attempt}",
                }))
                banner_deadline = time.time() + 25
                while time.time() < banner_deadline:
                    for lbl in START_LABELS:
                        if dev("tap", lbl) == "tapped":
                            tapped = True
                            break
                    if tapped:
                        break
                    time.sleep(2)
                if tapped:
                    break
                # Say where the app actually is — this is the one thing the failure logs never had.
                print(f"      (no banner after attempt {attempt + 1}: screen={screen_text()[:220]})", flush=True)
            check("「立即交接」banner appears and is tappable", tapped)

            # The ordering assertion: stop must reach the node BEFORE the instruction deliver.
            stop_idx = -1
            instr_idx = -1
            order_deadline = time.time() + 60
            while time.time() < order_deadline and (stop_idx < 0 or instr_idx < 0):
                for i, frame in enumerate(received):
                    if frame.get("op") == "stop" and stop_idx < 0:
                        stop_idx = i
                    if frame.get("op") == "deliver" and "【自动交接】" in str(frame.get("text") or "") \
                            and instr_idx < 0:
                        instr_idx = i
                if stop_idx >= 0 and instr_idx >= 0:
                    break
                await asyncio.sleep(1)
            check("node received stop for this profile", stop_idx >= 0,
                  f"frames: {[f.get('op') for f in received]}")
            check("node received the handoff instruction", instr_idx >= 0,
                  "" if instr_idx >= 0 else "no 【自动交接】 deliver in 60s")
            check("stop lands BEFORE the instruction", 0 <= stop_idx < instr_idx,
                  f"stop@{stop_idx} instr@{instr_idx}")

            reader_task.cancel()
            await ws.close()

        # The handoff run is still open server-side (no document will ever arrive); resolve it so
        # the banner drops on every device, and leave nothing claimed behind.
        code = post_json("/api/v1/handoff/resolve", app_tok, {"profile": PROFILE})
        check("handoff resolved afterwards (nothing left claimed)", code == 200, f"http={code}")
    finally:
        await cleanup(env)

    ok = all(results)
    print("\n", "✅ HANDOFF STOPS THE TURN FIRST" if ok else "❌ FAILURES ABOVE")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
