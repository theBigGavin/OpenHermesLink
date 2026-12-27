#!/usr/bin/env python3
"""v0.4 UI-1.1 / UI-1.2 门禁：跨天日期头与组末时间戳（真机读数，不看截图）。

规则（2026-10-27 拍板，原型方案 A）：
  1. 日期变化处画日期头：今天 / 昨天 / "星期三 · 10月26日"；
  2. 时间戳只在**一组之末**出现（发送者或日期变化，或后面没有消息）；
  3. 日期头下方那条只显示时钟，不再拼"昨天 23:09"。

夹具：用节点 WS 发三条消息，再把最早那条的 `messages.created_at` 回拨一天——
不经 API 造"昨天的消息"是做不到的（服务端时间就是现在），所以这一格必须动库，
并且只动自己 NODE 的行。

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_chat_dates.py
"""

import asyncio
import json
import os
import re
import subprocess
import sys
import time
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
    if os.environ.get("HERMESLINK_CHAT_DATES_BOOTSTRAPPED") == "1":
        return  # 已经 re-exec 过一次 —— 绝不循环
    me = os.path.abspath(sys.executable)
    for cand in (VENV_PY, SRC_REPO / ".venv" / "bin" / "python"):
        if not cand.exists() or os.path.abspath(str(cand)) == me:
            continue
        if not _deps_ok(str(cand)):
            continue
        env = dict(os.environ, HERMESLINK_CHAT_DATES_BOOTSTRAPPED="1")
        env.pop("PYTHONPATH", None)  # 继承来的 PYTHONPATH 会把树解析错
        sys.stderr.write(f"device_chat_dates: {sys.executable} lacks aiohttp/asyncpg — "
                         f"re-exec under {cand}\n")
        sys.stderr.flush()
        os.execve(str(cand), [str(cand), "-u", str(Path(__file__).resolve()), *sys.argv[1:]], env)


_bootstrap()

import aiohttp

import devhost

# The `gw` dir of the tree this gate was loaded from — never a hardcoded main checkout: a lane runs
# this body out of its worktree (a sandbox does not even mount the main worktree, so the old literal
# `/home/user/hermes_space/hermeslink/gw` was a dead path and `hermeslink_gateway` failed to
# import). Same 口径 as device_ui.gw_dir() / device_gw_restart / device_catchup_poll (M-800/M-811).
GW_DIR = str(Path(__file__).resolve().parent.parent)

BASE = os.environ.get("HERMESLINK_GW_BASE", "http://127.0.0.1:9890")
RUN = str(int(time.time()))
NODE = f"cd-node-{RUN}"
PROFILE = f"cd-{RUN}"
YESTERDAY_WORDS = ("Yesterday", "昨天")
TODAY_WORDS = ("Today", "今天")
CLOCK = re.compile(r"^\d{2}:\d{2}$")

results = []


def check(label, ok, detail=""):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def summary() -> int:
    """打收尾 `fails=N` 行 —— 门禁壳（ops/checks/device_chat_dates.sh）按它判红/绿。

    为什么 SKIP 也要打（M-901/M-889 同族）：本壳是**手写壳**（不 source device_gate_shell.sh），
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
    hlopd 只能兜底记 `fails=1`，读起来像产品红（同 device_keyboard_scroll / device_gw_restart 的修复）。
    """
    return {k: devhost.env_value(k)
            for k in ("HERMESLINK_APP_TOKEN", "HERMESLINK_DB_URL")}


def adb(*args: str, timeout: int = 60) -> str:
    return devhost.shell("adb " + " ".join(args), timeout).strip()


def dev(*args: str, timeout: int = 90) -> str:
    cmd = " ".join(f'"{a}"' if " " in a else a for a in args)
    return devhost.run(
        f'export PATH=$HOME/android-sdk/platform-tools:$PATH; cd /tmp && python3 emu_ui.py {cmd}', timeout
    ).stdout.strip()


def app_linked(timeout: float = 45.0) -> bool:
    """前置（M-471，**不是断言**）：靶上 App 与网关**真正握手成功**（日志 `linked (hello.ack)`）。

    本道要发消息、再按 profile 打开会话读屏；只有 App **已配对并握手成功**这条会话才同步得进来。
    未配对（冷启停在设置页）/ 网关不可达时，旧版把这种**夹具/环境未就绪**读成看起来像产品缺陷的
    FAIL（"the probe chat opens"）。只认握手完成的 `linked (hello.ack)`：拨号期的 `endpoint …` 行
    不算连上（网关不可达时照样打）。SKIP(77) 交回（同 device_keyboard_scroll / device_image_only_bubble）。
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
    """屏幕上的文字，**按 y 坐标从上到下**。

    不能用 dump 的原始行序：列表是反序布局（reverseLayout），XML 里 index 0（最新一条）
    排在前面，原始行序是自下而上的 —— 日期分隔的先后会被读反（实测 days=['Today','Yesterday']）。
    """
    try:
        import device_ui
        rows = [(n["box"][1], n["text"]) for n in device_ui.dump_nodes() if n["text"].strip()]
        if rows:
            rows.sort()
            return [t for _, t in rows]
    except Exception:
        pass
    return [t for t in dev("dump").splitlines() if t.strip()]


async def node_say(node_tok: str, texts: list[str]) -> None:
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
        for i, text in enumerate(texts):
            await ws.send_str(json.dumps({
                "op": "message", "target": {"profile": PROFILE},
                "msg_id": f"cd-{RUN}-{i}", "text": text,
            }))
            await asyncio.sleep(0.2)
        await asyncio.sleep(0.4)
        await ws.close()


async def backdate(env: dict, msg_id: str, days: int) -> bool:
    """把一条消息的回拨到 N 天前。只动本 gate 的 NODE。"""
    sys.path.insert(0, GW_DIR)
    from hermeslink_gateway.store import Store

    store = Store(env.get("HERMESLINK_DB_URL", ""))
    await store.connect()
    try:
        async with store.pool.acquire() as conn:
            n = await conn.execute(
                "UPDATE messages SET created_at = created_at - ($1 || ' days')::interval "
                "WHERE node_id = $2 AND msg_id = $3",
                str(days), NODE, msg_id,
            )
        return n.endswith("1")
    finally:
        await store.close()


async def cleanup(env: dict) -> None:
    sys.path.insert(0, GW_DIR)
    from hermeslink_gateway.store import Store

    store = Store(env.get("HERMESLINK_DB_URL", ""))
    await store.connect()
    try:
        async with store.pool.acquire() as conn:
            await conn.execute("DELETE FROM messages WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM profiles WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM nodes WHERE node_id = $1", NODE)
        print(f"cleanup: rows for {NODE} deleted", flush=True)
    finally:
        await store.close()


def open_chat() -> bool:
    adb("shell", "am", "force-stop", "cd.hermes.hermeslink")
    adb("shell", "am", "start", "-n", "cd.hermes.hermeslink/.MainActivity",
        "--es", "hl_open_profile", PROFILE, "--es", "hl_open_node", NODE)
    for _ in range(10):
        time.sleep(1.5)
        if any("yesterday line" in t or "today line" in t for t in screen()):
            return True
    return False


def scroll_to_top(max_swipes: int = 14) -> None:
    """指下走 = 更早的消息（emu_ui 的 swipe-up 是把内容往下拉）。"""
    previous = None
    for _ in range(max_swipes):
        rows = screen()
        if previous is not None and rows == previous:
            return
        previous = rows
        adb("shell", "input", "swipe", "540", "800", "540", "1900", "250")
        time.sleep(0.35)


async def main() -> int:
    # 前置（M-471 同族，**不是断言**）：`--kind check` 的设备 run 从设备壳直达本体、**绕过** guarded
    # 入口的装包/env_repair。靶上（本机 adb）没有在线设备时，旧版走本机/远端 adb → `devhost.ToolError`
    # 冒成 traceback，被**手写壳**折成 `fails=1`（假红）。`device_present()` 只问「宿主上有没有设备」
    # （<0.1s，`check_serial=False`，不抛）—— 没有就 SKIP（同 device_keyboard_scroll / device_app_not_prod）。
    if not devhost.device_present():
        print("SKIP  device_chat_dates: 靶上（或本机 adb）没有在线设备 —— 未配置设备靶，本道判不了，"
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
    dev("force-stop")
    dev("start")
    if not app_linked():
        print("SKIP  靶上 App 未连上网关（未配对/未链接）：冷启后 45s 内日志里没有 `linked (hello.ack)`"
              " —— 探针会话同步不进来，本道判不了，属夹具/环境未就绪，不判产品红（先 prepare_device 重配靶）",
              flush=True)
        summary()
        return 77

    env = tokens()
    # 共享 node token 在 HERMESLINK_NODE_TOKEN_STRICT=1 下已被网关拒绝（2026-10-31 实测 401），
    # 夹具必须给这次的一次性节点自己 mint 一个凭据。
    node_tok = devhost.node_credential(NODE, env.get("HERMESLINK_APP_TOKEN", ""))

    # 昨天的一条 + 今天的三条（同一发送者，所以今天是一组）
    await node_say(node_tok, ["yesterday line"])
    if not await backdate(env, f"cd-{RUN}-0", 1):
        check("the fixture could backdate one message", False, "UPDATE affected 0 rows")
        await cleanup(env)
        summary()
        return 1
    check("the fixture could backdate one message", True, "created_at -= 1 day")
    await node_say(node_tok, ["today line A", "today line B", "today line C"])

    if not open_chat():
        check("the probe chat opens", False, f"screen={screen()[:8]}")
        await cleanup(env)
        print("\n ❌ FAILURES ABOVE")
        summary()
        return 1
    check("the probe chat opens", True)
    scroll_to_top()
    # 前置（**不是断言**）：等探针的两条行都渲染出来再读屏。open_chat() 只等**任一**探针行出现就返回，
    # 冷启/同步仍在进行时读屏可能只看到最早那条（今天的日期头还没渲染）⇒ 末两条断言判红。
    # 实测同树同码 26 档里 2 档红（run 20261211-045254-cc4f / 20261211-071057-a887，
    # reading=after_divider=None），其余 24 档绿 ⇒ 是采样窗没跟上交付，不是断言口径错。
    # 只把「等数据到齐」改成有界轮询（同 device_choice_card:245-250 / device_client_at_order 的
    # seed 前置、M-801 同族）；**下面的断言 / 阈值 / 文案一字未改**。
    deadline = time.time() + 20.0
    rows = screen()
    while not (any("yesterday line" in t for t in rows)
               and any("today line" in t for t in rows)) and time.time() < deadline:
        time.sleep(1.0)
        rows = screen()

    days = [t for t in rows if t in YESTERDAY_WORDS or t in TODAY_WORDS]
    check("both day dividers are on screen after scrolling to the top",
          len(days) >= 2 and days[0] in YESTERDAY_WORDS and days[-1] in TODAY_WORDS,
          f"days={days}")

    clocks = [t for t in rows if CLOCK.match(t)]
    # 昨天只有一条（自成一组）+ 今天三条（一组）→ 恰好两个时钟。
    check("one clock per run of messages", len(clocks) == 2, f"clocks={clocks}")

    legacy = [t for t in rows if any(t.startswith(w + " ") for w in YESTERDAY_WORDS) and CLOCK.search(t[10:])]
    check("a row under a day divider shows the clock only", not legacy, f"legacy={legacy[:3]}")

    idx_y = next((i for i, t in enumerate(rows) if t in YESTERDAY_WORDS), None)
    idx_t = next((i for i, t in enumerate(rows) if t in TODAY_WORDS), None)
    check("the backdated line sits under the yesterday divider",
          idx_y is not None and any("yesterday line" in t for t in rows[idx_y:idx_y + 4]),
          f"after_divider={rows[idx_y:idx_y + 3] if idx_y is not None else None}")
    check("today's lines sit under the today divider",
          idx_t is not None and any("today line" in t for t in rows[idx_t:idx_t + 8]),
          f"after_divider={rows[idx_t:idx_t + 3] if idx_t is not None else None}")

    await cleanup(env)
    ok = all(results)
    print("\n", "✅ CHAT DATES OK" if ok else "❌ FAILURES ABOVE")
    summary()
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
