#!/usr/bin/env python3
"""Device check (§15 A2): the stop button exists while the agent is working, and it reports back.

The button only appears while the chat is actually busy, so the gate makes it busy the same way the
node does — a `typing` frame — then taps the button and checks what the user is told.

Cells:
  * with a typing frame on the chat, the top bar shows a Stop control;
  * tapping it reaches the gateway (`POST /api/v1/stop`) and the node answers;
  * with no turn running the user is told so ("nothing is running") instead of a fake success;
  * once the typing frame says inactive, the control disappears — a stop button that is always
    there reads as "the agent is always busy".

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_stop_button.py
"""

import asyncio
import os
import subprocess
import sys
import time
from pathlib import Path

HERMES = "/home/user/.hermes/hermes-agent"
# The `plugin` dir of the tree this gate was loaded from — never a hardcoded main checkout: a lane
# runs this body out of its worktree (a sandbox does not even mount the main worktree, so the old
# literal `/home/user/hermes_space/hermeslink/plugin` was a dead path and the fake node imported
# its adapter from the wrong tree). Same 口径 as device_chat_dates / device_gw_restart / device_catchup_poll.
PLUGIN_DIR = str(Path(__file__).resolve().parents[2] / "plugin")
sys.path.insert(0, HERMES)
sys.path.insert(0, PLUGIN_DIR)
# 本脚本自己的目录（`gw/tests`）也要显式进 sys.path：正常 `python <script>` 时 CPython 会把它放在
# `sys.path[0]`，但 shebang 解释器是 hermes 的 tool python（被测树 `.venv/bin/python` → 共享 tool
# python）时，它在启动钩子里用 runpy 重放脚本、**丢掉** `sys.path[0]` —— 于是 `import devhost`（就在
# `gw/tests` 里）变 `ModuleNotFoundError`，门禁 4.x 秒即崩（无断言行），账本读成产品红。
# 本地实测 run 20261214-014605-25f3（root=工位 + `.venv` 指向被测树的 venv）：`sys.path` 里没有
# `.../gw/tests`，err=`No module named 'devhost'`。显式补上即可，与其它 gw/tests 兄弟模块同源。
_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

REPO = Path(__file__).resolve().parents[2]          # <repo>
VENV_PY = REPO / ".venv" / "bin" / "python"
# 完整检出只作解释器兜底（同 device_chat_dates / device_composer_typing / device_contacts_subscribe
# 口径；不写死 /home/<user>）。
SRC_REPO = Path(os.environ.get("HERMESLINK_SRC_REPO") or (Path.home() / "hermes_space" / "hermeslink"))


def _venv_site_packages(repo: Path) -> str:
    """该检出 `.venv` 的 site-packages（aiohttp/asyncpg 的真身）。

    本机检出的 `.venv` 是**符号链接 venv**：其解释器就是共享的 tool python，只有把这份 site-packages
    放到 `PYTHONPATH` 上，那个 tool python 才 import 得到门禁的第三方（与 `gw/tests/run_device_gates.sh`
    的 `PYTHONPATH=$AGENT_DIR:$VENV_SP` 同口径）。
    """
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
    """re-exec / 探测子进程的环境：关掉 hermes-agent 的 lazy-install（AGENTS.md §6.0）。

    不开 `HERMES_DISABLE_LAZY_INSTALLS=1` 时，tool python 的 `prepare_launch` 会**换掉解释器**并把
    venv 的 site-packages 丢掉（crash trace 的 `sys._hermes_relaunched = True; runpy.run_path(...)`），
    最终报成 `ModuleNotFoundError: No module named 'aiohttp'`（本单实测 run 20261211-114451-d8df）。
    """
    env = dict(os.environ, HERMES_DISABLE_LAZY_INSTALLS="1")
    if VENV_SP:
        env["PYTHONPATH"] = VENV_SP + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    return env


def _deps_ok(python: str) -> bool:
    """这个解释器（配合 `_exec_env` 的 PYTHONPATH）能否导入门禁需要的第三方？缺任一即需自举。"""
    try:
        return subprocess.run(
            [python, "-c", "import aiohttp, asyncpg"], capture_output=True, timeout=90,
            env=_exec_env(),
        ).returncode == 0
    except Exception:
        return False


def _deps_ok_inproc() -> bool:
    """**当前进程**能否 import 门禁第三方（不另起解释器）。

    与 `_deps_ok`（另起子进程、且**带** PYTHONPATH）分工不同：后者用来挑 re-exec 目标；这里判的是
    "我这个正在跑的父进程本身行不行"。只有它 True 才允许跳过 re-exec —— 否则会掉进
    "子进程判 OK、父进程随后 `import aiohttp` 却炸" 的坑（见 `_bootstrap` 注释）。
    """
    for mod in ("aiohttp", "asyncpg"):
        try:
            __import__(mod)
        except Exception:
            return False
    return True


def _bootstrap() -> None:
    """按需 re-exec 到一个能导入 aiohttp/asyncpg 的解释器，无论我们是怎么被拉起来的。

    设备壳（ops/checks/device_stop_button.sh）取**被测树** `.venv`，缺了回退 `command -v python3`；
    lane 工位 / 沙箱没有 `.venv`，回退的系统 python3(3.10) 缺 aiohttp —— 本体以 `ModuleNotFoundError`
    秒败（一道形如产品红、实为启动解释器的假红，本单实测 run 20261211-101332-eae6 `fails=1` 0.2s /
    run 20261211-114451-d8df）。候选一律配 `_exec_env()`：`PYTHONPATH` 指向检出 venv 的 site-packages
    （第三方真身）、并关掉 lazy-install（否则 `prepare_launch` 把解释器换掉、仍报
    `No module named 'aiohttp'`）。同类/同修：device_composer_typing（M-813）、device_chat_dates（M-812）、
    device_contacts_subscribe（M-813）、device_catchup_poll（M-811）、device_bubble_menu（M-810）。

    另一处**"绿在工位、红在主仓"**的假红（#1050 复发真因，2026-12-11 实测：主仓态 run
    20261211-160016-b4ca `fails=1` 4.1s，而工位态同 blob run 20261211-140420-7b73 `green` 58.6s）：
    判据本体的 `_deps_ok(sys.executable)` 走**子进程**并给子进程设了 PYTHONPATH，所以它判 True；
    但本机检出的 `.venv` 是**符号链接 venv**（解释器是共享 tool python），其 site-packages **不自动**
    进父进程的 `sys.path`。当跑器以**主仓**为被测树（`--root` 空，正是 story 的 verify_cmd 口径）时，
    设备壳的 `PY="$WT/.venv/bin/python"` 恰好是它 ⇒ 提前 return、紧接着顶层 `import aiohttp` 在父进程
    必炸 ⇒ 4s 假红。工位态因壳落回系统 python3（<3.14）反而走 re-exec 分支、带上 PYTHONPATH，故"看起来绿"。
    修法：把检出 venv 的 site-packages 先插进 `sys.path`，让**当前进程**自己 import 得上。
    """
    if _deps_ok_inproc():
        return
    if VENV_SP and VENV_SP not in sys.path:
        # append（不是 insert(0)）：本仓自己的 `devhost` / `hermeslink` 等必须继续优先于 venv，
        # 免得 venv 里同名包把被测树里的实现顶掉。venv 只用来补第三方（aiohttp/asyncpg）。
        sys.path.append(VENV_SP)
        if _deps_ok_inproc():
            return
    if os.environ.get("HERMESLINK_STOP_BUTTON_BOOTSTRAPPED") == "1":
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
        env["HERMESLINK_STOP_BUTTON_BOOTSTRAPPED"] = "1"
        sys.stderr.write(f"device_stop_button: {sys.executable} lacks aiohttp/asyncpg — "
                         f"re-exec under {cand} (PYTHONPATH={VENV_SP or '<none>'})\n")
        sys.stderr.flush()
        os.execve(str(cand), [str(cand), "-u", str(Path(__file__).resolve()), *sys.argv[1:]], env)


_bootstrap()

import aiohttp  # noqa: E402

from hermeslink import adapter as adapter_module  # noqa: E402

import devhost

HOST = devhost.HOST  # "" = 本机 adb；远端由 HERMESLINK_DEV_HOST 指定（见 devhost.py）
BASE = os.environ.get("HERMESLINK_GW_BASE", "http://127.0.0.1:9890")
RUN = str(int(time.time()))
NODE = f"sb-node-{RUN}"
PROFILE = f"sb-{RUN}"
SEED = "stop probe " + RUN

results = []

DBG = Path(os.environ.get("HL_STOP_DBG") or "/tmp/device_stop_button.dbg")


def dbg(msg: str) -> None:
    try:
        with open(DBG, "a") as f:
            f.write(f"[{time.strftime('%H:%M:%S')}] {msg}\n")
    except Exception:
        pass


def check(label, ok, detail=""):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)
    dbg(f"{'PASS' if ok else 'FAIL'} {label} :: {detail[:400]}")


async def ssh(cmd: str, timeout: int = 120) -> str:
    """设备侧命令；本机还是远端由 devhost 决定。

    async + `to_thread`：本门禁的假节点就是本进程里的 adapter，它靠同一个 asyncio 事件循环收
    `stop` 帧并回 `stop.ack`。同步 `subprocess`（devhost.shell）会**卡住整个事件循环**，于是
    App 点停止 → 网关 `handle_stop_turn` 把 `stop` 转给本节点 → 本节点的事件循环正卡在一次
    uiautomator dump 里、读不到帧 ⇒ 网关等 3s `stop.ack` 超时回 504 ⇒ App 弹的是 "Could not
    stop…"（英文，cell 3 的判定集里没有这条），cell 3 判红。放到线程里跑，事件循环始终可调度
    读循环，节点按真实节奏回 ack。断言 / 阈值 / 观察窗一字未动。
    """
    return await asyncio.to_thread(devhost.shell, cmd, timeout)


async def adb(*args: str, timeout: int = 90) -> str:
    return await ssh("export PATH=$HOME/android-sdk/platform-tools:$PATH; adb " + " ".join(args), timeout)


async def xml(must_contain: str = "", any_of: list[str] | None = None) -> str:
    """A fresh dump. uiautomator refuses to dump while another dump is settling and then the old
    file is still on disk, so a dump that does not even contain the chat we are looking at is
    retried rather than parsed (that stale file is what made the stop tap "missing").

    `any_of` additionally requires the dump to already carry one of the labels we are about to tap.
    The Stop control repaints a beat AFTER the `typing` frame that turns it on, so the FIRST dump
    taken ~0.8s later still shows the top bar WITHOUT it — accepting any dump that merely contains
    the chat (PROFILE) therefore read as "missing" (measured run `20261211-162845-6369`:
    `hasStop=False nchars=16848`, while the very next `screen_text` read showed `Stop | Stop`).
    Retrying until the label is present is the same bounded wait cell 1 already does; the assertion
    is unchanged (a control that never appears still fails, after 4 dumps)."""
    raw = ""
    for _ in range(4):
        # Delete on the DEVICE (`adb shell rm`), not on the device host: a HOST `rm` cannot reach
        # the device's file, so a failed `uiautomator dump` leaves the PREVIOUS screen in place and
        # `cat` hands it back as if it were current — `tap_desc` then reads an old tree (Stop
        # absent) as "the control is missing" (measured run 20261214-003843-68ab: `hasStop=False`
        # while the very next read showed "Stop | Stop"). Deleting device-side makes a failed dump
        # read as empty, which the retry below already rejects as "could not read" instead of
        # accepting stale content. No assertion/threshold changes.
        raw = await ssh("export PATH=$HOME/android-sdk/platform-tools:$PATH; "
                        "adb shell rm -f /sdcard/s.xml; "
                        "adb shell uiautomator dump /sdcard/s.xml >/dev/null 2>&1; "
                        "adb shell cat /sdcard/s.xml", 120)
        ok = "ERROR" not in raw[:200]
        if ok and must_contain and must_contain not in raw:
            ok = False
        if ok and any_of and not any(a in raw for a in any_of):
            ok = False
        if ok:
            return raw
        await asyncio.sleep(1.0)
    return raw


async def tap_desc(labels: list[str]) -> str:
    """Tap the node carrying any of `labels` — ONE dump, because a second dump costs seconds and the
    typing state this button depends on expires in the meantime.

    The label is matched on **either** `content-desc` or `text`: the Stop control is a clickable
    `Surface` whose label arrives through `Modifier.semantics { contentDescription = … }`, and the
    merged accessibility node exposes it as `content-desc` on some frames and only as the inner
    `Text` (`text`) on others (measured: the same screen dump and the next one disagree — cell 1 saw
    "Stop" while this tap reported "missing", run 20261211-135126-e544 `tapped=missing`). Locating
    the same control by a second spelling is not a widened assertion: an absent control still fails.
    """
    import re

    # Wait for the control itself (not just the chat) to be in the tree — see `xml(must_contain,
    # any_of)`: the bar paints the Stop a beat after the frame, so the first dump missed it.
    raw = await xml(must_contain=PROFILE, any_of=labels)
    for el in re.finditer(r'<node[^>]*>', raw):
        node = el.group(0)
        label = (re.search(r'content-desc="([^"]*)"', node) or [None, ""])[1] \
            or (re.search(r'\btext="([^"]*)"', node) or [None, ""])[1]
        if label not in labels:
            continue
        b = re.search(r'bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', node)
        if not b:
            continue
        x1, y1, x2, y2 = (int(b.group(i)) for i in range(1, 5))
        await adb("shell", "input", "tap", str((x1 + x2) // 2), str((y1 + y2) // 2))
        return "tapped"
    descs = set(re.findall(r'content-desc="([^"]+)"', raw))
    texts = set(re.findall(r'\btext="([^"]+)"', raw))
    print(f"   (dump {len(raw)} chars; descs={descs})")
    return (f"missing nchars={len(raw)} hasStop={'Stop' in raw} "
            f"descs={sorted(descs)[:8]} texts={sorted(texts)[:8]}")


async def stop_center(labels: list[str]) -> tuple[int, int] | None:
    """The on-screen centre of the node labelled with any of `labels` (None if not in the tree).

    Same node the tap targets, but returns the coordinates instead of tapping once, so the caller
    can re-tap on a fixed cadence without paying for a fresh dump each time (`adb shell input tap`
    on the known centre is ~0.3s, a dump is seconds under load). An absent control still returns
    None — this is a locator, not a widened assertion.
    """
    import re

    raw = await xml(must_contain=PROFILE, any_of=labels)
    for el in re.finditer(r'<node[^>]*>', raw):
        node = el.group(0)
        label = (re.search(r'content-desc="([^"]*)"', node) or [None, ""])[1] \
            or (re.search(r'\btext="([^"]*)"', node) or [None, ""])[1]
        if label not in labels:
            continue
        b = re.search(r'bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', node)
        if not b:
            continue
        x1, y1, x2, y2 = (int(b.group(i)) for i in range(1, 5))
        return ((x1 + x2) // 2, (y1 + y2) // 2)
    return None


async def screen_text() -> str:
    return " | ".join(t for t in (await ssh(
        "export PATH=$HOME/android-sdk/platform-tools:$PATH; cd /tmp && python3 emu_ui.py dump", 120
    )).splitlines() if t.strip())


async def fast_text() -> str:
    """On-screen text via ONE uiautomator dump (device-side delete first) — the fast path for a
    short-lived state.

    `screen_text()` retries up to five times and can outlive a `SnackbarDuration.Short` toast, so a
    tip the App DID show read as "never shown" (measured run 20261214-004406-c206: the tap-to-read
    gap in cell 3 exceeded 5s and `tip` stayed `-`, while the same build caught it in 2s on run
    20261214-004219-47b7). Returns "" when the dump yields no XML (same "could not read" contract as
    `emu_ui.dump_xml`); the caller re-taps and reads again within its bound. Assertion unchanged.
    """
    import re as _re
    raw = await ssh("export PATH=$HOME/android-sdk/platform-tools:$PATH; "
                    "adb shell rm -f /sdcard/t.xml; "
                    "adb shell uiautomator dump /sdcard/t.xml >/dev/null 2>&1; "
                    "adb shell cat /sdcard/t.xml", 120)
    if not raw.strip().startswith("<?xml"):
        return ""
    return " | ".join(_re.findall(r'(?:text|content-desc)="([^"]+)"', raw))


class FakeConfig:
    def __init__(self, extra):
        self.extra = extra


# The fake node runs no real turn, so "the agent is working" is a `typing` frame the gate has to
# seed (and keep seeded). On the App side that state is a TTL hint (Link.kt TYPING_TTL_MS = 5s),
# and the real node re-pushes `typing` every ~2s while a turn runs — so in production the Stop
# control is on screen CONTINUOUSLY. This gate used to re-push the frame only once per loop
# iteration, but one uiautomator dump already costs seconds (worse under scan load), and the
# bounded 4-dump retry inside `xml()` routinely outlives the 5s TTL: the control that was on
# screen a moment ago then reads as "missing" (measured run 20261213-184117-f479 —
# `tapped=missing hasStop=False`; dbg run 20261213-185055-f1d6 — `has_stop=False` on every
# iteration even after the link read "online"). Refreshing the same frame on the node's own
# cadence for the whole busy window closes that gap the same way cell 1 already tried to, but
# without ever letting the TTL lapse across a slow dump.
#
# Assertions are unchanged: a control that never renders still fails, after a bounded wait.
BUSY_INTERVAL_S = 1.5

# ── Bounded waits ─────────────────────────────────────────────────────────────
# The target is a single resource shared with every other device gate, and when it is contended the
# App's OWN socket can sit at "connecting…" (chat_state_connecting) for minutes while one
# uiautomator dump takes ~a minute — or comes back EMPTY. Measured run 20261213-190041-239d: cell 1's
# first three dumps were empty and ~60s apart, the status still read "connecting…", and the old
# fixed six-dump budget was spent before the App could receive a single frame — that read a healthy
# control as "never appeared". The real node re-pushes `typing` for the whole turn (see `_keep_busy`);
# the gate just has to be patient about when it STARTS looking. These bounds cap the WAIT only — the
# assertions below are untouched, and a control that never renders still fails after the bound.
READY_WAIT_S = 240      # until the node presence resolves (status leaves connecting…/unknown)
STOP_WAIT_S = 180       # until cell 1 sees the Stop control
TAP_WAIT_S = 120        # until cell 2 lands a tap on the Stop control
TIP_WAIT_S = 30         # until cell 3 reads the "Nothing is running" tip


async def _keep_busy(adapter, stop: "asyncio.Event") -> None:
    """Re-assert the `typing` frame at the node's real cadence until `stop` is set.

    Runs on the same event loop as `ssh()`, which is off-loaded with `to_thread`, so the read
    loop stays schedulable and the fake node keeps answering `stop` acks while we pump.
    """
    while not stop.is_set():
        try:
            await adapter._send_frame({"op": "typing", "target": {"profile": PROFILE}, "active": True})
        except Exception:
            dbg("busy pump ended: link down")
            return
        try:
            await asyncio.wait_for(stop.wait(), timeout=BUSY_INTERVAL_S)
        except asyncio.TimeoutError:
            pass


async def main() -> int:
    dbg(f"START host={HOST!r} base={BASE} node={NODE} profile={PROFILE} dbg={DBG}")
    adapter = adapter_module.HermesLinkAdapter(FakeConfig({
        "server": BASE.replace("http://", "ws://"),
        "token": devhost.node_credential(NODE),
        "node": NODE,
        "profiles": [PROFILE],
        "reconnect_backoff": "0.5",
    }))
    assert await adapter.connect(), "adapter failed to connect"
    await asyncio.sleep(1.0)

    # A message so the contact row exists, then the app opens the chat.
    await adapter.send(PROFILE, SEED)
    await asyncio.sleep(1.0)
    await adb("shell", "am", "force-stop", "cd.hermes.hermeslink")
    await asyncio.sleep(1.0)
    await adb("shell", "am", "start", "-n", "cd.hermes.hermeslink/.MainActivity",
              "--es", "hl_open_profile", PROFILE, "--es", "hl_open_node", NODE)
    await asyncio.sleep(7.0)

    # Keep the emulated turn alive at the node's own cadence across the slow reads below (see
    # `_keep_busy`): the App's busy state is a 5s TTL hint and a single uiautomator dump can outlive
    # it under load, which read a live control as "missing".
    busy_stop = asyncio.Event()
    busy_task = asyncio.create_task(_keep_busy(adapter, busy_stop))

    # Readiness: a chat whose status line still says "connecting…" (chat_state_connecting) — or
    # "unknown" — cannot receive the `typing` frame yet, so nothing about the Stop control is
    # observable. Wait (bounded) for the node presence to resolve before opening the busy window;
    # an App that never links leaves the status as-is and cell 1 fails exactly as before.
    screen = ""
    ready_deadline = time.time() + READY_WAIT_S
    while time.time() < ready_deadline:
        screen = await screen_text()
        if PROFILE in screen and ("online" in screen or "typing" in screen):
            break
        await asyncio.sleep(0.5)
    dbg(f"ready: screen={screen[:200]!r}")

    # Busy: exactly the frame the node sends while a turn runs. Poll instead of reading one dump:
    # the top bar repaints on the frame and a dump can take a minute under load, so a fixed
    # iteration count can be spent before the control has painted. Time-bound the wait instead.
    screen = ""
    stop_seen = False
    stop_deadline = time.time() + STOP_WAIT_S
    while time.time() < stop_deadline:
        screen = await screen_text()
        if "Stop" in screen or "停止" in screen:
            stop_seen = True
            break
        await asyncio.sleep(0.5)
    check("the stop control appears while the agent is working", stop_seen, screen[:160])

    # The tap reads the same slow tree, so it may need more than one attempt; the busy pump keeps the
    # control on screen the whole time (TTL never lapses). The assertion is unchanged: if the control
    # never appears, it still fails.
    # Both spellings: the label follows the device locale, the assertion must not.
    tapped = "missing"
    tap_deadline = time.time() + TAP_WAIT_S
    while time.time() < tap_deadline:
        tapped = await tap_desc(["Stop", "停止"])
        dbg(f"c2 tapped={tapped[:160]}")
        if tapped == "tapped":
            break
    check("the stop control is tappable", tapped == "tapped", tapped)
    # The tip is a `SnackbarDuration.Short` toast (~4s) and, on this busy screen, ONE uiautomator dump
    # can take longer than that: the typing ellipsis animates continuously (ChatScreen.kt:1128), so
    # the window never reports idle and every dump waits its idle timeout — measured reads ~9s apart
    # in run 20261214-005537-e596, where a tap-then-read loop therefore missed the tip even though the
    # taps landed (`t='tapped'`). Reading a moving 4s window through a 9s lens cannot be made reliable
    # by trying harder. So: locate the control once, tap it, then read on a TIGHT cadence inside the
    # bound; re-emit the tip only on a SLOW cadence so the stop round trip is not hammered — a tap
    # every 1.5s (run 20261214-005842-e59f) outran the node's `stop.ack` and the App answered
    # "Could not stop", a real failure, not a miss. No `stop` is issued while a turn could run, so
    # the re-tap is idempotent. Assertion unchanged: a tip that never appears still fails after the bound.
    center = None
    loc_deadline = time.time() + TIP_WAIT_S
    while center is None and time.time() < loc_deadline:
        center = await stop_center(["Stop", "停止"])
        if center is None:
            await asyncio.sleep(1.0)
    seen = ""
    tip = "-"
    if center is not None:
        cx, cy = center
        next_tap = 0.0
        tip_deadline = time.time() + TIP_WAIT_S
        while time.time() < tip_deadline:
            if time.time() >= next_tap:
                await adb("shell", "input", "tap", str(cx), str(cy))
                next_tap = time.time() + 6.0
                tapped = "tapped"
            seen = await fast_text()
            for marker in ("Nothing is running", "没有在跑的任务", "Could not stop",
                           "停止失败", "Stop failed"):
                if marker in seen:
                    tip = marker
            dbg(f"c3 tip={tip} seen={seen[:140]!r}")
            if "Nothing is running" in seen or "没有在跑的任务" in seen:
                break
            await asyncio.sleep(0.2)
    check("tapping stop tells the user what happened",
          ("Nothing is running" in seen) or ("没有在跑的任务" in seen),
          f"tapped={tapped} tip={tip} | {seen[:160]}")

    # The turn ends: stop pumping the busy frame BEFORE sending active=false, so the pump cannot
    # re-arm the state the next cell asserts has gone away.
    busy_stop.set()
    busy_task.cancel()
    await asyncio.gather(busy_task, return_exceptions=True)

    await adapter._send_frame({"op": "typing", "target": {"profile": PROFILE}, "active": False})
    await asyncio.sleep(2.5)
    screen = await screen_text()
    check("the control goes away when the turn ends",
          "Stop" not in screen and "停止" not in screen, screen[:160])

    await adapter.disconnect()
    subprocess.run(
        ["docker", "exec", "hermeslink-pg", "psql", "-U", "hermeslink", "-d", devhost.db_name(), "-qc",
         f"DELETE FROM messages WHERE node_id = '{NODE}';"
         f"DELETE FROM profiles WHERE node_id = '{NODE}';"
         f"DELETE FROM manifest WHERE node_id = '{NODE}';"
         f"DELETE FROM nodes WHERE node_id = '{NODE}';"],
        check=False, capture_output=True,
    )
    print("cleanup: probe rows removed")

    bad = results.count(False)
    print(f"\n{len(results) - bad}/{len(results)} passed")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    try:
        sys.exit(asyncio.run(main()))
    except SystemExit:
        raise
    except BaseException:
        import traceback
        _tb = traceback.format_exc()
        dbg("CRASH:\n" + _tb)
        print("FAIL crashed — " + _tb.replace("\n", " ")[:800], flush=True)
        print("fails=1")
        sys.exit(1)
