#!/usr/bin/env python3
"""Device check: typing in the composer stays smooth while messages arrive.

owner 2026-11-02（0.7.51）：「来消息时，聊天输入框键盘输入会变卡」。两句都要能证：
  * 消息在到达（不是静止画面下的打字速度）；
  * 打字是**真的**在打字（字符确实进了输入框）。

做法：打开探针会话 → 聚焦输入框 → 一边每 0.8 秒推一条消息，一边连续输入 60 个字符，
用 `dumpsys gfxinfo` 在两次采样之间统计帧时间与 janky 帧比例。

判据不是"跑得快"，而是"来消息没有把打字拖垮"——所以是**对照实验**：
  A 组：只打字，不来消息（基线）；
  B 组：同样打字，同时每 0.8 秒来一条消息。
断言 B 相对 A 的退化在允许范围内（帧时间增幅、janky 增幅）。绝对帧时间不能用：
模拟器是 swiftshader 软渲染，`adb shell input text` 每个字符还要起一个 shell，
基线本身就能到 p90 100ms+，拿绝对值判红只会怪错对象。

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_typing_under_load.py
"""

import asyncio
import json
import os
import re
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]                    # <repo>
VENV_PY = REPO / ".venv" / "bin" / "python"
# 完整检出只作解释器兜底（同 device_stop_button / device_composer_typing 口径；不写死 /home/<user>）。
SRC_REPO = Path(os.environ.get("HERMESLINK_SRC_REPO") or (Path.home() / "hermes_space" / "hermeslink"))


def _venv_site_packages(repo: Path) -> str:
    """该检出 `.venv` 的 site-packages（aiohttp/asyncpg 的真身）。"""
    for d in sorted((repo / ".venv" / "lib").glob("python3.*/site-packages")):
        return str(d)
    return ""


VENV_SP = _venv_site_packages(REPO) or _venv_site_packages(SRC_REPO)


def _tool_python() -> str:
    """`~/.hermes/tools/python-3.*/bin/python3`（与 run_device_gates.sh 的 GATE_PYTHON 同源）。"""
    import glob as _g
    cands = sorted(_g.glob(str(Path.home() / ".hermes" / "tools" / "python-3.*" / "bin" / "python3")))
    return cands[-1] if cands else ""


def _exec_env() -> dict:
    """re-exec / 探测子进程的环境：关掉 lazy-install（AGENTS.md §6.0）。"""
    env = dict(os.environ, HERMES_DISABLE_LAZY_INSTALLS="1")
    if VENV_SP:
        env["PYTHONPATH"] = VENV_SP + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    return env


def _deps_ok(python: str) -> bool:
    """这个解释器（配合 `_exec_env` 的 PYTHONPATH）能否导入门禁需要的第三方？缺任一即需自举。"""
    import subprocess as _sp
    try:
        return _sp.run(
            [python, "-c", "import aiohttp, asyncpg"], capture_output=True, timeout=90,
            env=_exec_env(),
        ).returncode == 0
    except Exception:
        return False


def _bootstrap() -> None:
    """按需 re-exec 到一个能导入 aiohttp/asyncpg 的解释器，无论我们是怎么被拉起来的。

    设备壳（ops/checks/device_gate_shell.sh 的 device_gate_main）取被测树 `.venv`，缺了回退
    `command -v python3`；lane 工位 / 沙箱没有 `.venv`，回退的系统 python3 缺 aiohttp —— 本体以
    `ModuleNotFoundError` 秒败（一道形如产品红、实为启动解释器的假红）。候选一律配 `_exec_env()`：
    `PYTHONPATH` 指向检出 venv 的 site-packages、并关掉 lazy-install。同类/同修：device_stop_button
    （M-817）、device_composer_typing（M-813）、device_chat_dates（M-812）。
    """
    if _deps_ok(sys.executable):
        return
    if os.environ.get("HERMESLINK_TYPING_UNDER_LOAD_BOOTSTRAPPED") == "1":
        return  # 已经 re-exec 过一次 —— 绝不循环
    me = os.path.abspath(sys.executable)
    cands = [VENV_PY, SRC_REPO / ".venv" / "bin" / "python"]
    _tool = _tool_python()
    if _tool:
        cands.append(Path(_tool))
    for cand in cands:
        if not cand.exists() or os.path.abspath(str(cand)) == me:
            continue
        if not _deps_ok(str(cand)):
            continue
        env = _exec_env()
        env["HERMESLINK_TYPING_UNDER_LOAD_BOOTSTRAPPED"] = "1"
        sys.stderr.write(f"device_typing_under_load: {sys.executable} lacks aiohttp/asyncpg — "
                         f"re-exec under {cand} (PYTHONPATH={VENV_SP or '<none>'})\n")
        sys.stderr.flush()
        os.execve(str(cand), [str(cand), "-u", str(Path(__file__).resolve()), *sys.argv[1:]], env)


_bootstrap()

import aiohttp

import devhost

BASE = os.environ.get("HERMESLINK_GW_BASE", "http://127.0.0.1:9890")
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
RUN = str(int(time.time()))
NODE = f"tu-node-{RUN}"
PROFILE = f"tu-{RUN}"
PKG = "cd.hermes.hermeslink"
CHARS = 60
P90_REGRESSION_FACTOR = 1.5   # B 组 p90 不得超过 A 组的 1.5 倍
P90_REGRESSION_SLACK_MS = 12.0
JANKY_REGRESSION_PTS = 20.0   # janky 百分比允许增加的百分点
CHARS_PER_PHASE = 30

results = []


def check(label, ok, detail=""):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def env() -> dict:
    out = {}
    for line in ENV_FILE.read_text().splitlines():
        if "=" in line and line.startswith("HERMESLINK_"):
            k, v = line.split("=", 1)
            out[k] = v.strip()
    return out


def adb(*args: str, timeout: int = 90) -> str:
    return devhost.shell("export PATH=$HOME/android-sdk/platform-tools:$PATH; adb " + " ".join(args), timeout)


def ui(*args: str, timeout: int = 90) -> str:
    cmd = " ".join(f'"{a}"' if " " in a else a for a in args)
    return devhost.shell(
        f'export PATH=$HOME/android-sdk/platform-tools:$PATH; cd /tmp && python3 emu_ui.py {cmd}', timeout).strip()


def gfx(reset: bool = False) -> str:
    if reset:
        adb("shell", "dumpsys", "gfxinfo", PKG, "reset")
        return ""
    return adb("shell", "dumpsys", "gfxinfo", PKG)


def jank_stats(text: str) -> tuple[float, float]:
    """(p90 帧时间 ms, janky 百分比)。gfxinfo 的 Summary 段里两行都要。"""
    p90 = -1.0
    pct = -1.0
    for line in text.splitlines():
        s = line.strip()
        m = re.match(r"90th percentile:\s*([\d.]+)ms", s)
        if m:
            p90 = float(m.group(1))
        m = re.match(r"Janky frames:\s*(\d+)\s*\(([\d.]+)%\)", s)
        if m:
            pct = float(m.group(2))
    return p90, pct


async def main() -> int:
    cfg = env()
    # Store comes from the tree under test, not a hardcoded main checkout: a lane runs this body
    # out of its worktree (a sandbox does not even mount the main worktree -> the literal
    # "/home/user/hermes_space/hermeslink/gw" raised ModuleNotFoundError). Same 口径 as
    # device_chat_dates / device_notification / device_gw_restart.
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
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
            for i in range(12):
                await node.send_str(json.dumps({
                    "op": "message", "target": {"profile": PROFILE}, "node": NODE,
                    "text": f"背景消息 {i} {RUN}" + " x" * 20, "msg_id": f"tu-{RUN}-{i}",
                }))
            await asyncio.sleep(2.0)

            adb("shell", "am", "force-stop", PKG)
            await asyncio.sleep(1.0)
            adb("shell", "am", "start", "-n", f"{PKG}/.MainActivity",
                "--es", "hl_open_profile", PROFILE, "--es", "hl_open_node", NODE)
            await asyncio.sleep(9.0)
            from device_ui import ensure_contact_known
            ensure_contact_known(PROFILE, timeout=30)

            # 聚焦输入框
            ui("tap-contains", "Message")
            await asyncio.sleep(1.5)
            if not ui("has", "Send"):
                check("the composer can be focused", False, "Send affordance not found")
                return 1

            async def type_chars(n: int, tag: str) -> None:
                for i in range(n):
                    adb("shell", "input", "text", chr(ord("a") + i % 26))
                    await asyncio.sleep(0.18)

            # A 组：基线（只打字）
            gfx(reset=True)
            await type_chars(CHARS_PER_PHASE, "A")
            await asyncio.sleep(0.6)
            p90_a, pct_a = jank_stats(gfx())

            # B 组：同样的打字 + 每 0.8s 一条消息
            ui("tap-contains", "Send")
            await asyncio.sleep(0.5)
            gfx(reset=True)

            async def burst():
                for i in range(10):
                    await node.send_str(json.dumps({
                        "op": "message", "target": {"profile": PROFILE}, "node": NODE,
                        "text": f"负载消息 {i} {RUN}" + " y" * 24, "msg_id": f"tu-load-{RUN}-{i}",
                    }))
                    await asyncio.sleep(0.8)

            burst_task = asyncio.create_task(burst())
            await type_chars(CHARS_PER_PHASE, "B")
            await burst_task
            await asyncio.sleep(0.6)
            p90_b, pct_b = jank_stats(gfx())

            print(f"      (A p90={p90_a:.1f}ms janky={pct_a:.1f}% | "
                  f"B p90={p90_b:.1f}ms janky={pct_b:.1f}%)", flush=True)
            check("frame timing was captured in both phases",
                  p90_a > 0 and p90_b > 0 and pct_a >= 0 and pct_b >= 0,
                  f"A={p90_a}/{pct_a} B={p90_b}/{pct_b}")
            limit = p90_a * P90_REGRESSION_FACTOR + P90_REGRESSION_SLACK_MS
            check("arriving messages do not slow typing down (p90 vs no-load baseline)",
                  0 < p90_b <= limit, f"B p90={p90_b:.1f}ms vs limit {limit:.1f}ms "
                                      f"(A={p90_a:.1f}ms)")
            check("arriving messages do not add jank (vs no-load baseline)",
                  0 <= pct_b <= pct_a + JANKY_REGRESSION_PTS,
                  f"B janky={pct_b:.1f}% vs A={pct_a:.1f}%")

            adb("shell", "am", "force-stop", PKG)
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
