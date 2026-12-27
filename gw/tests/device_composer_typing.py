#!/usr/bin/env python3
"""Device check (§12.2): text typed into the composer lands intact.

`adb shell input text` is not a config channel — on a long string it drops and interleaves
characters (measured once on a 43-char token: `…-abc123Pycld…`), and a raw space splits the shell
argument. Every device test that typed a caption was therefore testing a corrupted string, and the
resulting failures were indistinguishable from product bugs.

This gate proves the harness fix (`emu_ui.py type`: %s-escaped spaces, chunks of 8, read-back and
retry) against the real composer:

  * a 60-char string with several spaces arrives exactly as asked;
  * the field can be emptied again without residue (so the next test starts clean).

前置（M-471，**不是断言**）：靶上 App 必须与网关握手成功（日志 `linked (hello.ack)`），否则种子到不了
屏、探针会话开不起来 —— 未配对/未链接时按 runner 约定 SKIP(77) 交回（同 device_catchup_poll /
device_chat_dates），不把夹具/环境未就绪读成产品红（"seed not visible"）。

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_composer_typing.py
"""

import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent          # <repo>/gw/tests
REPO = HERE.parent.parent                        # <repo>
VENV_PY = REPO / ".venv" / "bin" / "python"
# 完整检出只作解释器兜底（同 device_catchup_poll / device_chat_dates 口径；不写死 /home/<user>）。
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

    手写壳（ops/checks/device_composer_typing.sh）取**被测树**的 `.venv`，缺了回退
    `command -v python3`；lane 工位 / 沙箱没有 `.venv`，回退的系统 python3 缺 aiohttp，于是本体
    以 `ModuleNotFoundError` 秒败 —— 一道形如产品红、实为启动解释器的假红（M-813 实测：工位
    run 20261211-005227-b95b，本体 0.2s `fails=1`）。同类/同修：device_chat_dates（M-812）、
    device_catchup_poll（M-811）、device_bubble_menu（M-810）。
    """
    if _deps_ok(sys.executable):
        return
    if os.environ.get("HERMESLINK_COMPOSER_TYPING_BOOTSTRAPPED") == "1":
        return  # 已经 re-exec 过一次 —— 绝不循环
    me = os.path.abspath(sys.executable)
    for cand in (VENV_PY, SRC_REPO / ".venv" / "bin" / "python"):
        if not cand.exists() or os.path.abspath(str(cand)) == me:
            continue
        if not _deps_ok(str(cand)):
            continue
        env = dict(os.environ, HERMESLINK_COMPOSER_TYPING_BOOTSTRAPPED="1")
        env.pop("PYTHONPATH", None)  # 继承来的 PYTHONPATH 会把树解析错
        sys.stderr.write(f"device_composer_typing: {sys.executable} lacks aiohttp/asyncpg — "
                         f"re-exec under {cand}\n")
        sys.stderr.flush()
        os.execve(str(cand), [str(cand), "-u", str(Path(__file__).resolve()), *sys.argv[1:]], env)


_bootstrap()

import aiohttp

import devhost

HOST = devhost.HOST  # "" = 本机 adb；远端由 HERMESLINK_DEV_HOST 指定（见 devhost.py）
BASE = os.environ.get("HERMESLINK_GW_BASE", "http://127.0.0.1:9890")
RUN = str(int(time.time()))
NODE = f"ct-node-{RUN}"
PROFILE = f"ct-{RUN}"
SEED = "typing seed " + RUN
# Spaces, digits and punctuation: the three things that used to break the injection.
LONG = f"chunked typing {RUN} with spaces, digits 0123456789 and punctuation!?"

results = []


def check(label, ok, detail=""):
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def summary() -> int:
    """打收尾 `fails=N` 行 —— 手写壳（ops/checks/device_composer_typing.sh）按它判红/绿。

    为什么 SKIP 也要打（M-812/M-811/M-810 同族）：本壳**不 source device_gate_shell.sh**，
    不吃 runner 的 `exit 77 = SKIP` 约定，本体一 `return 77` 就会被兜底成 `fails=1`（假红）。
    这里补一行与标准壳同口径的收尾，使 `--kind check` 不再把「设备靶/夹具未就绪」读成产品红。
    **exit 77 原样保留**：受保护扫 run_device_gates.sh 仍按 77 记 SKIP，不把跳过洗成 pass。
    判据断言/阈值一字未改。
    """
    fails = sum(1 for r in results if not r)
    print(f"fails={fails}", flush=True)
    return fails


def tokens():
    """网关配置：env 文件优先、进程环境兜底（`devhost.env_value`，与 device_attachment_save /
    device_contacts_subscribe 同口径）。

    旧版直读 `/home/user/.hermes/hermeslink-gw-staging.env`：宿主/沙箱上该文件不可读时在
    `read_text` 里 `FileNotFoundError` —— 跑在任何断言之前，既非产品失败也非断言失败，只是
    「夹具建不起来」，hlopd 只能兜底记 `fails=1`，读起来像产品红（同 device_attachment_save
    的 A-503/M-521 族修复）。
    """
    return {k: devhost.env_value(k)
            for k in ("HERMESLINK_APP_TOKEN", "HERMESLINK_DB_URL")}


def ssh(cmd: str, timeout: int = 90) -> str:
    """设备侧命令；本机还是远端由 devhost 决定。"""
    return devhost.shell(cmd, timeout)


def adb(*args: str, timeout: int = 60) -> str:
    return ssh("export PATH=$HOME/android-sdk/platform-tools:$PATH; adb " + " ".join(args), timeout)


def dev(*args: str, timeout: int = 120) -> str:
    cmd = " ".join(f'"{a}"' if (" " in a or "?" in a or "!" in a) else a for a in args)
    return ssh(f'export PATH=$HOME/android-sdk/platform-tools:$PATH; cd /tmp && python3 emu_ui.py {cmd}',
               timeout).strip()


def screen():
    return [t for t in dev("dump").splitlines() if t.strip()]


async def app_linked(timeout: float = 45.0) -> bool:
    """前置（M-471，**不是断言**）：靶上 App 与网关**真正握手成功**（日志 `linked (hello.ack)`）。

    本道要用种子消息确认探针会话同步进来了、再在 composer 上打字；只有 App **已配对并握手成功**
    种子才到得了屏。未配对（冷启停在设置页）/ 网关不可达时，旧版把这种**夹具/环境未就绪**读成
    看起来像产品缺陷的 FAIL（"seed not visible"）。只认握手完成的 `linked (hello.ack)`：拨号期的
    `endpoint …` 行不算连上（网关不可达时照样打）。SKIP(77) 交回（同 device_catchup_poll /
    device_chat_dates / device_choice_card）。
    """
    end = time.time() + timeout
    while True:
        log = adb("logcat", "-d", "-s", "HermesLink:V", timeout=60)
        if "linked (hello.ack)" in (log or ""):
            return True
        if time.time() >= end:
            return False
        await asyncio.sleep(2.0)


def composer_center():
    """Centre of the message field (the only EditText on the chat screen), or None."""
    raw = ssh("export PATH=$HOME/android-sdk/platform-tools:$PATH; adb shell uiautomator dump "
              "/sdcard/ct.xml >/dev/null 2>&1; adb shell cat /sdcard/ct.xml", 120)
    import re

    boxes = [
        (int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4)))
        for m in re.finditer(r'class="android.widget.EditText"[^>]*bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', raw)
    ]
    if not boxes:
        return None
    x1, y1, x2, y2 = boxes[-1]
    return (x1 + x2) // 2, (y1 + y2) // 2


async def main():
    # 前置（M-471 同族，**不是断言**）：`--kind check` 的设备 run 从手写壳直达本体、**绕过**
    # guarded 入口的装包/env_repair。靶上（本机/远端 adb）没有在线设备时，旧版直接往 adb 动作撞
    # `devhost.ToolError` 冒成 traceback，被手写壳折成 `fails=1`（假红）。`device_present()` 只问
    # 「宿主上有没有设备」（<0.1s，`check_serial=False`，不抛）—— 没有就 SKIP（同 device_chat_dates /
    # device_catchup_poll）。
    if not devhost.device_present():
        print("SKIP  device_composer_typing: 靶上（或本机 adb）没有在线设备 —— 未配置设备靶，"
              "本道判不了，属夹具/环境未就绪，不判产品红（先 `ops/dev.sh probe` 确认靶在线 + "
              "prepare_device 重配）", flush=True)
        summary()
        return 77
    # 环境类 FAIL（缺包 / 缺网关 env）：**不打** `fails=` 收尾 —— 让 rc=1 被手写壳折成 `fails=1`，
    # hlopd 据 FAIL 行里的「环境 / no such file or directory」归到 `tool:environment`（P2），
    # 不把「夹具/环境未就绪」洗成 pass（同 device_chat_dates）。
    if not devhost.require_app_installed():
        return 1
    if not devhost.require_gateway_env():
        return 1

    env = tokens()
    # 共享 node token 在 STRICT=1 下被网关拒绝（401）；给本次一次性节点自己 mint。
    node_tok = devhost.node_credential(NODE)
    # 被测树（门禁壳用 HL_RUN_ROOT/WT 指过来），不是写死的主仓 ~/hermes_space/hermeslink/gw：
    # 写死会在非主仓树（lane 工位 / 沙箱）里 import 到主仓代码，读数描述的不是被测树
    # （与硬编码主机/串号/adb 路径同族）。口径同 device_gw_restart / device_catchup_poll /
    # device_ui.gw_dir()。
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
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
                "text": SEED, "msg_id": f"ct-seed-{RUN}",
            }))
            await asyncio.sleep(1.0)

            adb("shell", "am", "force-stop", "cd.hermes.hermeslink")
            adb("logcat", "-c")  # 干净日志窗口：只认本次冷启后握手完成的 `linked (hello.ack)`
            await asyncio.sleep(1.2)
            adb("shell", "am", "start", "-n", "cd.hermes.hermeslink/.MainActivity",
                "--es", "hl_open_profile", PROFILE, "--es", "hl_open_node", NODE)
            # 前置（M-471，**不是断言**）：探针会话同步进来之前先在 App 上打字没有意义 —— 未配对
            # （冷启停在设置页）/ 未链接时种子到不了屏，旧版把这种夹具/环境未就绪读成产品红
            # （"seed not visible"）。同 device_catchup_poll / device_chat_dates / device_choice_card：
            # SKIP(77) 交回，不判产品红。
            if not await app_linked():
                print("SKIP  靶上 App 未连上网关（未配对/未链接）：冷启后 45s 内日志里没有 "
                      "`linked (hello.ack)` —— 探针会话同步不进来，本道判不了，属夹具/环境未就绪，"
                      "不判产品红（先 prepare_device 重配靶）", flush=True)
                summary()
                return 77
            # Poll: a single read after a fixed sleep reported "seed not visible" whenever the cold
            # start was slower than the sleep (this emulator dumps in ~2s and dials the link first).
            opened = False
            for _ in range(10):
                await asyncio.sleep(1.5)
                if SEED in " ".join(screen()):
                    opened = True
                    break
            if not opened:
                check("probe chat opened", False, "seed not visible")
                summary()
                return 1

            # Locate the composer by its widget class, not by its hint text: the hint is localized
            # ("Message <profile>" vs "发消息给 <profile>"), so a text-based tap silently misses on a
            # device whose UI language is not English — which is exactly how this gate went red.
            spot = composer_center()
            if not spot:
                check("the composer is on screen", False, "no EditText in the dump")
                summary()
                return 1
            adb("shell", "input", "tap", str(spot[0]), str(spot[1]))
            await asyncio.sleep(0.8)
            await asyncio.sleep(0.8)
            typed = dev("type", LONG)
            await asyncio.sleep(0.6)
            body = " ".join(screen())
            check("a 60-char string with spaces lands exactly", typed == "typed" and LONG in body,
                  f"type={typed} in_composer={LONG in body}")

            # Empty it: select-all + delete leaves no residue for the next test.
            adb("shell", "input", "keyevent", "KEYCODE_MOVE_END")
            for _ in range(len(LONG) + 6):
                adb("shell", "input", "keyevent", "67")
            await asyncio.sleep(0.6)
            body = " ".join(screen())
            check("the composer can be emptied again", LONG not in body,
                  "residue left behind" if LONG in body else "clean")

            await node.close()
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
