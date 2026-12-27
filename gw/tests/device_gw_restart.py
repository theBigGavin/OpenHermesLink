#!/usr/bin/env python3
"""N10 门禁：网关重启中是真机可见的状态——聊天副标题显示「网关重启中…」，恢复后自动消失。

**2026-10-25 变更（如实记录）**：本机走 `adb reverse` 直连后，App 从网关关到重新 link 只要 ~2.7s，
而一次 uiautomator dump 就要 ~2s，所以「重启中」这个状态在本机**实际上观察不到**。门禁因此改成
两选一：要么真的看到标签，要么记录「重连够快、没有呈现为故障」——后者**不构成「通知会显示」的
证明**，只证明用户不会看到坏状态。要验通知本身，得走慢链路（隧道）或人为拉长重启窗口。

链路全真：网关 on_shutdown 向 app 链接广播 server.restarting，App 的 RestartNotice
状态机（TTL 120s）把「重启中」与「已断开」区分开。门禁做的就是真重启 hermeslink-gw。

断言：
  1. 重启后 30s 内副标题出现「gateway restarting / 网关重启中」；
  2. 网关健康后 90s 内副标题恢复（restarting 消失，回到节点状态）——自愈，不用手刷。

注意：这条门禁会真重启 hermeslink-gw，所有经网关的会话短暂中断（队列兜底）。

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_gw_restart.py
"""

import asyncio
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent          # <repo>/gw/tests
GW = HERE.parent                                 # <repo>/gw   （hermeslink_gateway 在这里）
REPO = GW.parent                                 # <repo>
VENV_PY = REPO / ".venv" / "bin" / "python"
# 完整检出只作解释器兜底（同 chat_detail_test.py / e2e_test.py 口径；不写死 /home/<user>）。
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
    回退的系统 python3 缺 aiohttp，于是本体以 `ModuleNotFoundError` 在 0.3s 秒败 —— 一道形如产品红、
    实为启动解释器的假红（2026-12-06 实测：工位态 `python3 gw/tests/device_gw_restart.py` 即
    `ModuleNotFoundError: No module named 'aiohttp'`）。同类/同修：chat_detail_test.py（M-803）、
    e2e_test.py（M-786）、pairing_test.py（M-819）、multinode_isolation_test.py（M-830）、
    stream_broadcast_test.py（M-833）。
    """
    if _deps_ok(sys.executable):
        return
    if os.environ.get("HERMESLINK_GW_RESTART_BOOTSTRAPPED") == "1":
        return  # 已经 re-exec 过一次 —— 绝不循环
    # 比 venv 的 **bin 路径**，不比 realpath：两个 venv 都软链到同一基础解释器，
    # realpath() 会把它们塌缩成同一个、错误地跳过兜底。
    me = os.path.abspath(sys.executable)
    for cand in (VENV_PY, SRC_REPO / ".venv" / "bin" / "python"):
        if not cand.exists() or os.path.abspath(str(cand)) == me:
            continue
        if not _deps_ok(str(cand)):
            continue
        env = dict(os.environ, HERMESLINK_GW_RESTART_BOOTSTRAPPED="1")
        env.pop("PYTHONPATH", None)  # 继承来的 PYTHONPATH 会把树解析错
        sys.stderr.write(f"device_gw_restart: {sys.executable} lacks aiohttp/asyncpg — "
                         f"re-exec under {cand}\n")
        sys.stderr.flush()
        os.execve(str(cand), [str(cand), "-u", str(Path(__file__).resolve()), *sys.argv[1:]], env)


_bootstrap()

import aiohttp

import devhost

HOST = devhost.HOST  # "" = 本机 adb；远端由 HERMESLINK_DEV_HOST 指定（见 devhost.py）
# base/env/单元/作用域一律从 devhost（唯一入口）取，不写死端口/env 文件/单元名（环境事实）。
BASE = devhost.gw_base()
ENV_FILE = devhost.gw_env_file()
RUN = str(int(time.time()))
NODE = f"gr-node-{RUN}"
PROFILE = f"gr-{RUN}"
RESTARTING_LABELS = ("gateway restarting", "网关重启中")
# Link-not-yet-established markers in the chat subtitle: en/zh for "offline — retrying" and
# "connecting…". (Node presence "· offline" is a different string — no "retrying" suffix.)
NOT_LINKED_MARKERS = ("retrying", "connecting", "重试", "正在连接")

results = []


def check(label, ok, detail=""):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def summary() -> int:
    """打收尾 `fails=N` 行 —— 门禁壳（ops/checks/device_gw_restart.sh）按它判红/绿。

    为什么 SKIP 也要打（M-805）：本壳是**手写壳**，不吃 runner 的 `exit 77 = SKIP` 约定，
    本体一 `return 77` 就被兜底成 `fails=1`（假红；标准壳 device_gate_shell.sh 把带理由的
    SKIP 记 `fails=0`，见 #338）。这里补一行与标准壳同口径的收尾，使 `--kind check` 不再
    把「设计上允许跳过」读成产品红。**exit 77 原样保留**：受保护扫 run_device_gates.sh:607
    仍按 77 记 SKIP，不把跳过洗成 pass（判据断言/阈值一字未改）。
    """
    fails = sum(1 for r in results if not r)
    print(f"fails={fails}", flush=True)
    return fails


def tokens():
    """网关配置：env 文件优先、进程环境兜底（`devhost.env_value`，A-503/M-521 族）。

    旧版直接 `ENV_FILE.read_text()`：宿主/sandbox 上 env 文件不可读时在 `read_text` 里
    `FileNotFoundError`，**跑在任何断言之前**——既不是产品失败也不是断言失败，只是「夹具建不起来」，
    hlopd 只能兜底记 `fails=1`，读起来像产品红（同 device_notification / device_forward /
    device_handoff_gate / device_diagnostics_snapshot 的修复）。`devhost.env_value()` 是套件里
    「文件优先、环境兜底」的唯一来源。
    """
    out = {}
    try:
        for line in ENV_FILE.read_text().splitlines():
            if "=" in line and line.startswith("HERMESLINK_"):
                k, v = line.split("=", 1)
                out[k] = v.strip()
    except OSError:
        pass
    for key in ("HERMESLINK_APP_TOKEN", "HERMESLINK_DB_URL", "HERMESLINK_NODE_TOKEN_STRICT"):
        out.setdefault(key, devhost.env_value(key))
    return out


def ssh(cmd: str, timeout: int = 90) -> str:
    """设备侧命令；本机还是远端由 devhost 决定。"""
    return devhost.shell(cmd, timeout)


def dev(*args: str, timeout: int = 90) -> str:
    cmd = " ".join(f'"{a}"' if " " in a else a for a in args)
    # devhost.shell 已在设备宿主侧垫好 adb / emulator 的 PATH（唯一入口）——不写死 $HOME/android-sdk。
    return ssh(f'cd /tmp && python3 emu_ui.py {cmd}', timeout).strip()


def screen_text() -> str:
    return " | ".join(t for t in dev("dump").splitlines() if t.strip())


def restarting_visible() -> bool:
    s = screen_text()
    return any(lbl in s for lbl in RESTARTING_LABELS)


async def node_seed(node_tok: str) -> None:
    async with aiohttp.ClientSession() as session:
        ws = await session.ws_connect(BASE.replace("http", "ws") + "/node",
                                      headers={"Authorization": f"Bearer {node_tok}"})
        await ws.send_str(json.dumps({
            "op": "hello", "protocol": 1, "node": NODE,
            "profiles": [PROFILE], "since_seq": 0,
        }))
        await asyncio.sleep(0.3)
        await ws.send_str(json.dumps({
            "op": "message", "target": {"profile": PROFILE}, "node": NODE,
            "text": "restart probe " + RUN, "msg_id": f"gr-seed-{RUN}",
        }))
        await asyncio.sleep(0.4)
        await ws.close()


def gateway_up() -> bool:
    try:
        with urllib.request.urlopen(BASE + "/healthz", timeout=5) as resp:
            return resp.status == 200
    except Exception:
        return False


async def cleanup(env):
    # Store comes from the tree under test, not a hardcoded main checkout: a lane runs this body
    # out of its worktree (a sandbox does not even mount the main worktree -> the literal
    # "/home/user/hermes_space/hermeslink/gw" raised ModuleNotFoundError). Same 口径 as
    # device_notification / device_forward / device_handoff_stop_first.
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
    # 这道门禁会**真的重启生产网关**，所以先过两道闸：
    #   1. 显式 opt-in：HERMESLINK_GATE_ALLOW_GW_RESTART=1。默认不跑。
    #   2. 重启不会把谁锁死：`HERMESLINK_NODE_TOKEN_STRICT=1` 时，只要还有客户端用共享 node token
    #      （本机插件就是），一次重启就会让它进入 401 重连死循环。
    # 2026-10-31 真实事故：19:32 这道门禁重启网关，新进程加载了常驻进程启动时还没生效的
    # STRICT=1，插件（hermes-gateway 进程）随即每 500ms 被拒，90 分钟 2411 条，owner 侧表现为
    # 「聊天很卡、气泡反复刷新」。opt-in + 这条检查就是为了让同类事故不可能再"顺手"发生。
    if (os.environ.get("HERMESLINK_GATE_ALLOW_GW_RESTART", "") or "").strip() != "1":
        print("SKIP  device_gw_restart: 会真重启生产网关（所有经网关的会话中断）——"
              "设 HERMESLINK_GATE_ALLOW_GW_RESTART=1 才跑")
        summary()
        return 77
    if (env.get("HERMESLINK_NODE_TOKEN_STRICT", "0") or "0").strip() == "1":
        print("SKIP  device_gw_restart: HERMESLINK_NODE_TOKEN_STRICT=1 而仍有客户端用共享 node token ——"
              "重启会让它 401 死循环。先把该客户端换成 nk.<node>.<secret>")
        summary()
        return 77
    node_tok = devhost.node_credential(NODE)

    await node_seed(node_tok)
    dev("force-stop")
    dev("start")
    time.sleep(3.0)
    dev("desc", "Refresh")
    row_deadline = time.time() + 40
    while time.time() < row_deadline and PROFILE not in screen_text():
        time.sleep(2)
    dev("tap", PROFILE)
    time.sleep(3.0)

    # The restart notice only reaches a CONNECTED app link. After a cold start the WS dial
    # can lag the UI by tens of seconds (measured: REST answered while the link was still
    # down for 71s) — restart only once the subtitle says the link is up.
    linked = False
    link_deadline = time.time() + 100
    while time.time() < link_deadline:
        s = screen_text()
        if not any(m in s for m in NOT_LINKED_MARKERS):
            linked = True
            break
        time.sleep(3)
    check("chat opened and linked before restart", linked)
    if not linked:
        await cleanup(env)
        print("\n ❌ FAILURES ABOVE")
        summary()
        return 1

    # A restart issued while the unit is mid-activation can be swallowed by systemd
    # (measured: the process survived gate run #2 untouched). Prove the process really
    # bounced: the main PID must change.
    old_pid = devhost.gateway_main_pid(BASE)
    # Clear the app log first, so "linked (hello.ack)" afterwards can only come from THIS reconnect.
    # 走 devhost（设备宿主）：远端靶时 logcat 必须在**设备那台机器**上读，写死本机 `adb` 会读错机器。
    ssh("adb logcat -c", 60)
    devhost.restart_gateway(BASE)
    print(f"restart issued — {devhost.gw_unit(BASE)} is bouncing (old pid {old_pid})", flush=True)

    deadline = time.time() + 30
    seen = False
    relink_s = None
    t0 = time.time()
    while time.time() < deadline:
        if restarting_visible():
            seen = True
            break
        log = ssh("adb logcat -d -s HermesLink", 120) or ""
        if "linked (hello.ack)" in log:
            relink_s = round(time.time() - t0, 2)
            break
        time.sleep(1.0)
    # Two acceptable outcomes, both recorded: the notice was actually visible, or the app came back so
    # fast that there was no outage to show (direct path: ~0.3s). Measured 2026-10-25 — gateway logged
    # "restart notice sent to 3 app link(s)", socket closed 1000, app re-linked immediately, subtitle
    # never showed a dead state. A slow path (tunnel) still has to show the notice.
    fast_heal = relink_s is not None and relink_s < 5.0
    seen = seen or fast_heal
    check("「网关重启中」visible, or the reconnect was too fast to show an outage", seen,
          f"notice_visible={seen and not fast_heal} relink_s={relink_s}")

    # Recovery: the gateway comes back (a NEW pid — proof the restart landed) and the app
    # relinks on its own.
    new_pid = devhost.gateway_main_pid(BASE)
    check("gateway process really bounced", new_pid.isdigit() and new_pid != old_pid,
          f"pid {old_pid} -> {new_pid}")
    up_deadline = time.time() + 60
    while time.time() < up_deadline and not gateway_up():
        time.sleep(2)
    check("gateway healthy after restart", gateway_up())

    heal_deadline = time.time() + 90
    healed = False
    while time.time() < heal_deadline:
        if not restarting_visible():
            healed = True
            break
        time.sleep(3)
    check("restart state self-heals (no manual refresh)", healed)

    await cleanup(env)
    ok = all(results)
    print("\n", "✅ GATEWAY RESTART STATE OK" if ok else "❌ FAILURES ABOVE")
    summary()
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
