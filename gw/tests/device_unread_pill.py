#!/usr/bin/env python3
"""Device check: unread counter, "↓ N" pill, and no crash when messages arrive.

Split out of device_card_regression.py because those two checks need a chat long enough to scroll
and a message arriving while the list is visible — the same conditions that exposed two crashes
(LazyColumn duplicate keys, then a ConcurrentModificationException in refreshUnreadCounts).

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_unread_pill.py
"""

import asyncio
import json
import os
import subprocess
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
    if os.environ.get("HERMESLINK_UNREAD_PILL_BOOTSTRAPPED") == "1":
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
        env["HERMESLINK_UNREAD_PILL_BOOTSTRAPPED"] = "1"
        sys.stderr.write(f"device_unread_pill: {sys.executable} lacks aiohttp/asyncpg — "
                         f"re-exec under {cand} (PYTHONPATH={VENV_SP or '<none>'})\n")
        sys.stderr.flush()
        os.execve(str(cand), [str(cand), "-u", str(Path(__file__).resolve()), *sys.argv[1:]], env)


_bootstrap()

import aiohttp

import devhost

HOST = devhost.HOST  # "" = 本机 adb；远端由 HERMESLINK_DEV_HOST 指定（见 devhost.py）
BASE = os.environ.get("HERMESLINK_GW_BASE", "http://127.0.0.1:9890")
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
RUN = str(int(time.time()))
NODE = f"unread-node-{RUN}"
PROFILE = f"unread-{RUN}"

results = []


def check(label, ok, detail=""):
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def tokens():
    out = {}
    for line in ENV_FILE.read_text().splitlines():
        if "=" in line and line.startswith("HERMESLINK_"):
            k, v = line.split("=", 1)
            out[k] = v.strip()
    return out


def dev(*args: str, timeout: int = 90) -> str:
    cmd = " ".join(f'"{a}"' if " " in a else a for a in args)
    out = devhost.run(f'export PATH=$HOME/android-sdk/platform-tools:$PATH; cd /tmp && python3 emu_ui.py {cmd}', timeout)
    return (out.stdout or "").strip()


def screen():
    return [t for t in dev("dump").splitlines() if t.strip()]


def has(needle: str) -> bool:
    return dev("has", needle) == "yes"


def wait_linked(timeout: float = 100.0) -> bool:
    """等 App 的链路起来（副标题不再写 connecting/retrying）再推要靠 socket 送达的消息。

    为什么：`node_action` 推的消息只有在 App 的 socket 已 link 时才会下发；在副标题还写着
    `Tunnel · connecting` 时刷新/读盘，消息进了库但 App 没取到，行上的未读徽标是空的，断言红得
    像产品缺陷（实测 20261211-130924-c39e：`['HermesLink', 'Tunnel · connecting', …]` 计不到 3）。
    有界：始终连不上则返回 False，由下面自己的断言决定判决（本函数只给链路时间，不下结论）。
    """
    end = time.time() + timeout
    while True:
        rows = screen()
        if rows and not any(("connecting" in t.lower() or "retrying" in t.lower()) for t in rows):
            return True
        if time.time() >= end:
            return False
        time.sleep(3.0)


def ensure_list() -> bool:
    for _ in range(5):
        if "Chats" in screen():
            return True
        if has("Send") or has("Back"):
            dev("back")
            time.sleep(1.0)
            continue
        dev("start")
        time.sleep(2.0)
    return "Chats" in screen()


def open_chat() -> bool:
    for attempt in range(4):
        if dev("tap", PROFILE) == "tapped":
            time.sleep(1.2)
            return True
        if attempt == 0:
            dev("desc", "Refresh")
            time.sleep(2.5)
            continue
        dev("desc", "New conversation")
        time.sleep(1.2)
        if dev("tap", PROFILE) == "tapped":
            time.sleep(1.5)
            return True
        time.sleep(1.0)
    return False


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
    env = tokens()
    # 共享 node token 在 STRICT=1 下被网关拒绝（401）；给本次一次性节点自己 mint。
    node_tok = devhost.node_credential(NODE)
    if not node_tok:
        print("!! node token missing")
        return 1

    await node_action(node_tok, [])
    dev("force-stop")
    dev("start")
    time.sleep(2.0)
    check("chat list reachable", ensure_list(), f"screen={screen()[:8]}")
    # 推消息之前先等链路：副标题还写着 "Tunnel · connecting" 时推送，App 取不到，后面的未读
    # 徽标断言会红得像产品缺陷（实测 20261211-130924-c39e）。只是给链路时间，断言不变。
    wait_linked()

    # ---- unread counter ---------------------------------------------------------------
    await node_action(node_tok, [
        {"op": "message", "target": {"profile": PROFILE},
         "msg_id": f"u-{RUN}-{i}", "text": f"unread probe {i}"} for i in range(3)
    ])
    # 探针联系人必须在**屏上**才谈得上"它那行显示 3"：联系人一多（实测 126 个），新会话
    # 不一定落在首屏；只读当前屏会把"这一行在下面"读成"没有徽标"。
    # 一轮 refresh 后单读一次会被"链刚起、刷新还没回来"读成没有徽标（实测 12-11 三次红），
    # 所以改成有界的刷新→滚到行→读，直到"3"出现或到期；断言本身一字未改。
    from device_ui import scroll_until
    on_screen = False
    rows: list[str] = []
    end = time.time() + 60.0
    while True:
        dev("desc", "Refresh")
        time.sleep(3.0)
        on_screen = scroll_until(PROFILE, max_swipes=8)
        rows = screen()
        if (on_screen and "3" in rows) or time.time() >= end:
            break
    check("row shows the unread count 3", on_screen and "3" in rows,
          f"on_screen={on_screen} screen={rows[:12]}")

    # ---- open the chat, fill it, scroll back, receive more ----------------------------
    check("chat opens", open_chat(), f"screen={screen()[:8]}")
    await node_action(node_tok, [
        {"op": "message", "target": {"profile": PROFILE},
         "msg_id": f"fill-{RUN}-{i}", "text": f"history line {i} " + "x" * 40} for i in range(40)
    ])
    time.sleep(3.0)
    # The scenario under test is "the USER scrolled into history, then news arrived". Two things made
    # earlier runs prove nothing:
    #   * the chat opens on the first unread row (Telegram rule), so "newest row off screen" was true
    #     before any scroll — 14 rows also fit a 1080x2340 window without scrolling at all;
    #   * the app's own signal is `userScrolledAway`, which only a real gesture sets.
    # So: get to the tail first, then swipe until the app itself reports away=true
    # (`DebugLog` mirrors to logcat as HLDebug), and assert the newest seeded row left the screen.
    def away_flag() -> bool:
        # DebugLog mirrors every line to logcat as HLDebug in debug builds, so the app's own
        # `userScrolledAway` transitions are readable from the harness without a diagnostics screen.
        out = devhost.run("export PATH=$HOME/android-sdk/platform-tools:$PATH; adb logcat -d -s HLDebug", 90)
        return "away=true" in (out.stdout or "")

    def swipe_to_history() -> None:
        """Finger DOWN the screen = scroll toward older messages.

        `emu_ui.py swipe-up` moves the finger up, which scrolls toward the TAIL — the gate was
        scrolling the wrong way, so `canScrollForward` was false at every drag end and the app kept
        reporting away=false (measured: 4 drags, all away=false canForward=false).
        """
        devhost.run("export PATH=$HOME/android-sdk/platform-tools:$PATH; adb shell input swipe 540 700 540 1800 300", 90)
        time.sleep(0.4)

    def newest_visible() -> bool:
        return any("history line 39" in t for t in screen())

    # Anchor first: a chat opens on the FIRST UNREAD row, so "newest row off screen" can be true
    # before any gesture. Without this anchor the precondition proves nothing.
    ok_tail = newest_visible()
    for _ in range(4):
        if ok_tail:
            break
        if any(t.startswith("↓") for t in screen()):
            dev("tap-contains", "↓")
        time.sleep(1.5)
        ok_tail = newest_visible()
    check("chat is anchored at the tail before scrolling (newest seeded row visible)", ok_tail,
          f"screen={screen()[:10]}")

    def in_history() -> bool:
        """UI-observable "the user is in history" — works on a release build too.

        The old assertion required `away=true` from `adb logcat -s HLDebug`, but DebugLog mirrors to
        logcat only under BuildConfig.DEBUG: on the 0.2.0 release APK that cell could never pass
        (measured 16:54: newest row off screen, 8/9 green, only this cell red). Assert the visible
        transition instead: newest row gone AND older rows on screen.
        """
        rows = screen()
        return (not any("history line 39" in t for t in rows)) and sum(
            1 for i in range(6) if any(f"history line {i} " in t for t in rows)) >= 2

    for _ in range(10):
        if in_history():
            break
        swipe_to_history()
    rows = screen()
    dbg = "logcat: away=true" if away_flag() else "no HLDebug signal (release build)"
    check("the user is really in history (newest row left the screen, older rows visible)",
          in_history(), f"screen={rows[:10]} ({dbg})")
    # Re-assert the chat before the pill cells. On 2026-10-25 22:40 the app was back on the chat
    # LIST by this point (something navigated away mid-run), so the two pill assertions described
    # the list and failed with "↓ N pill appears" + "did not yank" — instrument wander, not product.
    def composer_here() -> bool:
        """Inside the fixture chat: the composer, or the chat's own header row.

        The composer is not always in the a11y dump (it scrolls out of the reported tree while the
        list is in history), and the header renders `node · profile` as ONE node — so an exact
        `PROFILE in s` test failed on a chat we were demonstrably inside of.
        """
        s = screen()
        header = any(PROFILE in t for t in s)
        return header and (any(t in ("Send", "Attach image") for t in s) or any("·" in t for t in s))

    for _ in range(6):
        if composer_here():
            break
        if "Chats" in screen():
            open_chat()
        time.sleep(1.0)
    check("still inside the fixture chat before the pill cells", composer_here(),
          f"screen={screen()[:8]}")

    await node_action(node_tok, [
        {"op": "message", "target": {"profile": PROFILE}, "node": NODE,
         "msg_id": f"tail-{RUN}-{i}", "text": f"tail probe {i}"} for i in range(3)
    ])
    # 单读一次会被"链刚起、消息还没下发"读成没有胶囊（实测 12-11 `pill=''`），改成有界轮询直到
    # 胶囊出现或到期；断言（`bool(pill)` / `"3" in pill`）一字未改。
    rows: list[str] = []
    pill = ""
    end = time.time() + 30.0
    while True:
        time.sleep(3.0)
        rows = screen()
        pill = next((t for t in rows if t.startswith("↓")), "")
        if pill or time.time() >= end:
            break
    check("↓ N pill appears while reading history", bool(pill), f"screen={rows[:18]}")
    # 数字必须是真到达的条数（上面发了 3 条），不是 99：owner 2026-11-02 报「↓ 99 条新消息，
    # 实际只有几条」。根因是冷启列表为空时基线记 0，之后整段历史被算成未读。
    # 断言数字比断言"有箭头"有用 —— 旧断言在 99 的情况下也是绿的。
    check("the pill counts only the messages that actually arrived",
          "3" in pill, f"pill={pill!r}")
    check("the arriving messages did not yank the viewport to the tail",
          not any("tail probe 2" in t for t in rows), f"screen={rows[:18]}")
    dev("tap-contains", "↓")
    time.sleep(2.0)
    rows = screen()
    check("pill clears after jumping to the tail",
          not any(t.startswith("↓") for t in rows), f"screen={rows[:12]}")
    check("app survived the message burst (no crash dialog)", not has("keeps stopping"),
          f"screen={rows[:8]}")

    dev("force-stop")
    dev("start")
    time.sleep(2.5)
    check("app relaunches cleanly", ensure_list(), f"screen={screen()[:8]}")

    # Store comes from the tree under test, not a hardcoded main checkout: a lane runs this body
    # out of its worktree (a sandbox does not even mount the main worktree -> the literal
    # "/home/user/hermes_space/hermeslink/gw" raised ModuleNotFoundError). Same 口径 as
    # device_chat_dates / device_notification / device_gw_restart.
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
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
    dev("desc", "Refresh")

    ok = all(results)
    print("\n", "✅ UNREAD/PILL OK" if ok else "❌ FAILURES ABOVE")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
