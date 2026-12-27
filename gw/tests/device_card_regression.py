#!/usr/bin/env python3
"""Device regression: resolved-card matrix, unread counter, tail pill.

Reports P0-8 / §11 (F1-F7) / P0-4 / P0-2. Runs here (gateway is local); the emulator is driven
over ssh by app/tools/emu_ui.py, one process per action.

Node traffic uses **short-lived** connections: a stub that holds one socket open gets closed by
the gateway's ping watchdog after ~90s, and every long run died on that. Each action opens a
socket, says hello, sends its frames (and waits for the tap when it needs one), then closes.

Cells asserted (report §11 regression matrix):
  1. resolve -> back out -> re-enter            (hot re-entry)
  2. resolve -> kill the app -> reopen           (cold start)
  3. resolve while the app is dead -> reopen     (missed broadcast -> meta-check)
Plus the unread counter on the chat row and the "↓ N" pill while reading history.

Precondition: the target app must be paired and linked to a gateway. Unpaired (fresh install / cold
start stuck on the Settings page "未配置") it never dials: the deep-link chat, the approval card, the
unread badge and the tail pill all fail to render, so every cell reads FAIL — a **fixture/environment**
gap, not a product defect (M-471). [main] records that as SKIP(77) instead of a product red (issue
#525). The judged assertions/thresholds are unchanged.
"""

import asyncio
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent          # <repo>/gw/tests
REPO = HERE.parent.parent                        # <repo>
VENV_PY = REPO / ".venv" / "bin" / "python"
# 完整检出只作解释器兜底（同 device_chat_dates / device_contacts_subscribe 口径；不写死 /home/<user>）。
SRC_REPO = Path(os.environ.get("HERMESLINK_SRC_REPO") or (Path.home() / "hermes_space" / "hermeslink"))


def _deps_ok(python: str) -> bool:
    """本解释器能否导入本门禁需要的全部第三方（aiohttp / asyncpg）？缺任一即需自举。"""
    try:
        return subprocess.run(
            [python, "-c", "import aiohttp, asyncpg"], capture_output=True, timeout=90,
        ).returncode == 0
    except Exception:  # noqa: BLE001
        return False


def _bootstrap() -> None:
    """按需 re-exec 到一个能导入 aiohttp/asyncpg 的解释器，无论我们是怎么被拉起来的。

    标准设备壳取**被测树**的 `.venv`，缺了回退 `command -v python3`；lane 工位 / 沙箱没有 `.venv`，
    回退的系统 python3 缺 aiohttp ⇒ 本体 import 期即 `ModuleNotFoundError` 秒败 —— 一道形如产品红、
    实为启动解释器的假红（M-914 实测 lane 工位 run 20261212-192518-1ff5 本道 4.8s 裸 `fails=1`）。
    同类/同修：device_chat_dates（M-812）/ device_contacts_subscribe（M-813）/ device_queue_nav（M-924）/
    device_approval_shade（M-914）。
    """
    if _deps_ok(sys.executable):
        return
    if os.environ.get("HERMESLINK_CARD_REGRESSION_BOOTSTRAPPED") == "1":
        return  # 已经 re-exec 过一次 —— 绝不循环
    me = os.path.abspath(sys.executable)
    for cand in (VENV_PY, SRC_REPO / ".venv" / "bin" / "python"):
        if not cand.exists() or os.path.abspath(str(cand)) == me:
            continue
        if not _deps_ok(str(cand)):
            continue
        env = dict(os.environ, HERMESLINK_CARD_REGRESSION_BOOTSTRAPPED="1")
        env.pop("PYTHONPATH", None)  # 继承来的 PYTHONPATH 会把树解析错
        sys.stderr.write(f"device_card_regression: {sys.executable} lacks aiohttp/asyncpg — "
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
NODE = f"cardreg-node-{RUN}"
PROFILE = f"cardreg-{RUN}"
SESSION_A = f"sk-a-{RUN}"
CARD_B = f"card-b-{RUN}"

results = []


def check(label, ok, detail=""):
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def tokens():
    """App token + DB url, from the gateway env file or the process environment.

    `devhost.env_value` keeps the file first (normal host) but survives a run where the harness
    exported the same `HERMESLINK_*` variables and there is no file — the old direct `read_text`
    died with `FileNotFoundError` there, before any assertion could run.
    """
    return {k: devhost.env_value(k) for k in ("HERMESLINK_APP_TOKEN", "HERMESLINK_DB_URL")}


def dev(*args: str, timeout: int = 90) -> str:
    cmd = " ".join(f'"{a}"' if " " in a else a for a in args)
    proc = devhost.run(f'export PATH=$HOME/android-sdk/platform-tools:$PATH; cd /tmp && python3 emu_ui.py {cmd}', timeout)
    out = (proc.stdout or "").strip()
    if not out and cmd.split()[0] in ("tap", "tap-contains", "desc", "desc-contains"):
        print(f"[dev-empty] cmd={cmd!r} rc={getattr(proc,'returncode',None)} "
              f"stderr={(getattr(proc,'stderr','') or '')[:200]!r}", flush=True)
    return out


def screen() -> list[str]:
    """On-screen text, visual order — `emu_ui dump`, falling back to the shared a11y reader.

    `emu_ui.py dump` uses one transport (`rm` + `uiautomator dump /sdcard/ui.xml` + `cat`); while a
    Compose screen animates uiautomator answers "could not get idle state" and writes nothing, and
    after its own retries the driver returns "". That read inside every assertion as "the screen is
    empty" (measured 2026-11-17, clean window, target alive with `model=sdk_gphone64_x86_64` and
    `adb` reporting `device`: the whole matrix failed on `screen=[]`). So before believing "empty",
    re-read with `device_ui.dump_nodes()` (`ui_dump`: exec-out /dev/tty, file+cat and --compressed,
    deleting the stale file first) and take whichever transport actually parsed a tree — the same
    fix A-302/A-320 gave the other device gates. The `emu_ui` path stays first so the common case
    (and its visual y-order) is unchanged.
    """
    rows = [t for t in dev("dump").splitlines() if t.strip()]
    if rows:
        return rows
    return [t for _, _, t in sorted(
        ((n["box"][1] + n["box"][3]) // 2, (n["box"][0] + n["box"][2]) // 2,
         n["text"] or n["desc"]) for n in device_ui.dump_nodes()) if t]


def has(needle: str) -> bool:
    """Is [needle] on screen (text or content-description)? emu_ui first, then the shared reader.

    The `emu_ui has` answer borrows the same single-transport dump as `screen()`: a momentary empty
    dump reads as "the widget is not there", which sent awaiting cells down the wrong branch
    (2026-11-17: `has('Command approval')` answered no while the card was on screen). Confirm a
    negative with `device_ui.dump_nodes()` before trusting it.
    """
    if dev("has", needle) == "yes":
        return True
    return any(needle in n["text"] or needle in n["desc"] for n in device_ui.dump_nodes())


def row_badge(node: str, profile: str) -> str | None:
    """The unread badge on ITS OWN chat row, or None.

    The row is `displayTitle` then node, time, preview, then a digits-only badge node — so read
    forward from this row's title and take the count. Matching the number anywhere on screen is what
    made the counter cell meaningless (`"3" in rows` hit an unrelated node name).

    `displayTitle` is the profile's **title**, which the gateway defaults to the profile name
    (`store.ensure_profile`; the G-365/#125 fix — the title no longer repeats the node the row already
    renders). A row whose title the app has not fetched yet still falls back to `"node · profile"`
    (`GatewayApi.displayTitle`). Both shapes appear on device (verified: a persistent row renders
    `['default', 'node-1', …]`, the fixture row has also been seen as
    `['cardreg-node-… · cardreg-…', 'cardreg-node-…', …]`), so match either — the old "node · profile"
    query alone returned None and read the cell as a red.
    """
    rows = screen()
    start = None
    for cand in (f"{node} · {profile}", profile):
        try:
            start = rows.index(cand)
            break
        except ValueError:
            continue
    if start is None:
        return None
    # The title line is [displayTitle, node]. Require the node right after it so a profile name that
    # also appears elsewhere on screen cannot borrow a different row's count.
    if start + 1 >= len(rows) or rows[start + 1] != node:
        return None
    # node, time, preview, then the badge — all within this row; the bounded window keeps a row that
    # has no badge from reading the next row's.
    for t in rows[start + 1:start + 6]:
        if t.isdigit():
            return t
    return None


def scroll_to_tail(passes: int = 5) -> None:
    """Drag toward the newest until the list sits at the tail (bounded; a no-op when already there).

    A cold start can restore a mid-history scroll position, so the newest row stays below the fold
    and a cell that asserts on it reads it as missing (reproduced in this lane: `cell 3` saw the
    older card, `pill` read `loaded=False` while showing `history line 9..15`). The app shows a
    `Jump to newest` / `↓ N` affordance exactly while it is parked away from the tail, so its
    absence is the stop signal. Observation channel only — it just moves the list to the state the
    read-back already assumes; no assertion/threshold changes.
    """
    for _ in range(passes):
        rows = screen()
        if not any(t == "Jump to newest" or t.startswith("↓") for t in rows):
            return
        devhost.run("export PATH=$HOME/android-sdk/platform-tools:$PATH; "
                    "adb shell input swipe 540 1500 540 900 500", 90)
        time.sleep(0.4)


def leave_chat() -> None:
    """Back out of a chat, but never press back on the chat list — that exits the app to the
    launcher, and every later tap then lands on the home screen (measured)."""
    if has("Send") or has("Back"):
        dev("back")
        time.sleep(1.2)


def ensure_list() -> bool:
    """Get to the chat list and say whether we are there.

    `am start` on an app that is already running just returns to its existing task — which may be
    a chat left open by the previous run. Backing out (never past the list) is what actually
    reaches the list; pressing back on the list itself exits to the launcher.
    """
    for _ in range(5):
        rows = screen()
        if "Chats" in rows:
            return True
        if has("Send") or has("Back"):
            dev("back")
            time.sleep(1.0)
            continue
        dev("start")
        time.sleep(2.0)
    return "Chats" in screen()


def wait_until(pred, timeout: float = 15.0) -> bool:
    """Poll a UI predicate until it holds (bounded), and never turn "not yet" into a pass.

    Not a longer sleep: it returns the moment `pred` is true and False when the state never
    arrives. `pred` is a fresh dump each call, so the ~0.7s per dump is the natural step.
    """
    deadline = time.time() + timeout
    while True:
        if pred():
            return True
        if time.time() >= deadline:
            return False


def connected_device_ids() -> set:
    """The gateway's currently-connected App device ids (`/api/v1/diagnostics → clients[].device`).

    Not logcat any more: the gate runs a **release** APK (the device shell installs
    `app-release.apk`), and the owner's 2026-12-02 logging policy (M-781) makes the logcat mirror a
    **compile-time** switch — `HlLog`'s `android.util.Log` calls exist only in debug
    (`build.gradle.kts` release branch `HL_LOG=false`, R8 folds them away). So `device authenticated:`
    (`GatewaySocket.kt:112`, via `HlLog.i`) is **never** printed in release (compare `linked
    (hello.ack)`, a bare `android.util.Log` at `Link.kt:1590`, which release still emits — that is why
    `app_linked_probe` passes while this read came back empty). Reading release's
    `device authenticated` from logcat is permanently red. The gateway inventory is a source that
    release also has. Same fix/口径 as `device_approval_shade.py` (M-808 d0cf686) and
    `device_contacts_subscribe.py`.
    """
    token = devhost.env_value("HERMESLINK_APP_TOKEN")
    if not token:
        return set()
    req = urllib.request.Request(f"{BASE}/api/v1/diagnostics",
                                 headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            inv = json.loads(resp.read() or b"{}")
    except (urllib.error.URLError, OSError, ValueError):  # noqa: BLE001 - one poll failed = "not yet"
        return set()
    return {c.get("device") for c in (inv.get("clients") or []) if c.get("device")}


def device_id(baseline: set) -> str:
    """THIS emulator's device id — the `clients[].device` that appears **after** the cold start.

    Subscription is per-device: the owner's other installs subscribe to the same (node, profile)
    pairs, so "some client is subscribed" is not "THIS device is subscribed" (measured 2026-11-02).
    The app is force-stopped before the cold start, so its socket drops out of `clients[]` (it is
    not in `baseline`); the diff after the restart is this device — other online devices are excluded.
    Bounded: a single read is 100% empty during auth, so poll.
    """
    deadline = time.time() + 45
    while time.time() < deadline:
        fresh = connected_device_ids() - baseline
        if fresh:
            return sorted(fresh)[0]
        time.sleep(2.0)
    return ""


def adb(*args: str, timeout: int = 90) -> str:
    """Run one adb command on the device host (`devhost.run` already exports PATH + ANDROID_SERIAL)."""
    return (devhost.run("adb " + " ".join(args), timeout).stdout or "").strip()


def app_linked_probe(deadline_s: float = 15.0) -> str:
    """Cold-start the app and read its own `endpoint …` logcat line; '' means it is not linked.

    Unpaired (fresh install / cold start stuck on the Settings page "未配置") the app never dials:
    no endpoint line, and the deep-link chat, approval card, unread badge and tail pill all fail to
    render, so every cell reads FAIL (issue #525: the recorded reading was the fixture node's leftover
    "offline" row / an empty chat header). That is a **fixture/precondition** gap, not a product defect
    (M-471), and [main] turns it into SKIP(77). The logcat window is cleared first — a stale endpoint
    line from an earlier session would make "unpaired" look "linked" (logcat survives a reinstall;
    same idiom as device_pad_three_column / device_adaptive / device_image_zoom_edges).
    """
    adb("logcat", "-c")
    adb("shell", "am", "force-stop", "cd.hermes.hermeslink")
    time.sleep(1.0)
    adb("shell", "am", "start", "-n", "cd.hermes.hermeslink/.MainActivity")
    deadline = time.time() + deadline_s
    ep = ""
    while time.time() < deadline:
        ep = devhost.app_endpoint()
        if ep:
            break
        time.sleep(1.5)
    return ep


def open_chat(timeout: float = 15.0) -> bool:
    """Open the endpoint chat by debug deep link, and wait until that CHAT is actually on screen.

    Tapping the profile name in the list was flaky here: a dev device accumulates probe conversations,
    and this emulator's cold start re-dials the link before the list settles, so a fixed sleep reported
    "chat did not open" while the contacts list was still the whole screen (measured: the card cells
    then failed for the wrong reason). `hl_open_profile` is the app's own debug-only Intent path.

    The profile name alone is NOT proof the chat is open: the chat LIST shows it as a row too. Require
    the chat header's `Back` as well — otherwise the caller asserts against a list screen while the
    chat (and its per-chat subscription, `Link.ensureSubscribed`) is still opening.
    """
    dev("force-stop")
    time.sleep(1.0)
    devhost.run("export PATH=$HOME/android-sdk/platform-tools:$PATH; "
         f"adb shell am start -n cd.hermes.hermeslink/.MainActivity "
         f"--es hl_open_profile {PROFILE} --es hl_open_node {NODE}", 90)

    def in_chat() -> bool:
        rows = screen()
        return "Back" in rows and any(PROFILE in t for t in rows)

    if not wait_until(in_chat, timeout):
        return False
    # The chat rendering the profile is NOT "the app is linked": a cold start can still be dialing,
    # and the chat header shows `connecting…` (same marker `device_ui.wait_linked` keys on). Rows
    # seeded while the tunnel is down are stored but not fanned out, so a cell then reads the rows
    # as never arriving (reproduced in this lane: run 20261214-123448-a3e3 unread `badge=None` on a
    # screen still saying `connecting`; run 20261214-124131-0571 pill `loaded=False`). Wait for the
    # link (bounded; a no-op when already up) before the caller seeds/asserts.
    device_ui.wait_linked(timeout=40.0)
    # Cold starts can also restore a mid-history position; newest content would then sit below the
    # fold and be read as missing. Settle at the tail (bounded; no-op when already there).
    scroll_to_tail()
    return True


async def wait_subscribed(session: aiohttp.ClientSession, app_tok: str, dev_id: str,
                          timeout: float = 30.0) -> bool:
    """Wait until the gateway reports THIS device subscribed to (NODE, PROFILE).

    The gateway fans out only to subscribed clients. A card sent before the subscription exists is
    stored and replayed later, so a fixed sleep after `open_chat` races the assertion (measured: at
    send time the chat screen still said `connecting…`, and the card showed up one dump after the
    failed check). Poll the subscription table instead of guessing with a sleep.
    """
    pair = f"{NODE}/{PROFILE}"
    end = time.time() + timeout
    while time.time() < end:
        try:
            async with session.get(BASE + "/api/v1/diagnostics",
                                   headers={"Authorization": f"Bearer {app_tok}"}) as resp:
                inv = await resp.json()
        except Exception:  # noqa: BLE001 - one failed poll is "not yet"
            await asyncio.sleep(0.5)
            continue
        for c in inv.get("clients") or []:
            if (not dev_id or c.get("device") == dev_id) and pair in (c.get("profiles") or []):
                return True
        await asyncio.sleep(0.5)
    return False


async def card_then_tap(node_tok: str, app_tok: str, dev_id: str) -> tuple[bool, bool, bool]:
    """Raise an approval card, let the device tap it, answer the tap — one socket for all three.

    The socket has to stay open across the tap: the gateway delivers `approval.resolve` to the
    node that owns the session, and a closed stub would make the app's tap fail as "node offline".
    Device calls run in a thread so the socket keeps being serviced while adb works.
    """
    async with aiohttp.ClientSession() as session:
        ws = await session.ws_connect(
            BASE.replace("http", "ws") + "/node",
            headers={"Authorization": f"Bearer {node_tok}"},
        )
        await ws.send_str(json.dumps({
            "op": "hello", "protocol": 1, "node": NODE,
            "profiles": [PROFILE], "since_seq": 0,
        }))
        await asyncio.sleep(0.4)
        # Deliver only after the app subscribed: otherwise the card is stored and replayed, and the
        # assertion below measures the replay's timing instead of the render.
        await wait_subscribed(session, app_tok, dev_id)
        await ws.send_str(json.dumps({
            "op": "approval", "target": {"profile": PROFILE},
            "session_key": SESSION_A, "subkind": "exec",
            "command": f"echo {PROFILE}", "description": "card regression", "text": "",
            # The buttons come from meta.actions — the plugin builds them from the approval
            # prompt. A stub that omits them renders a card with no way to answer it (which is
            # exactly what the first run showed).
            "actions": [
                {"label": "Approve once", "style": "primary", "choice": "once"},
                {"label": "Deny", "style": "secondary", "choice": "deny"},
            ],
        }))
        rendered = await asyncio.to_thread(
            lambda: wait_until(lambda: has("Command approval") and has(f"echo {PROFILE}"), timeout=10.0)
        )
        tapped = await asyncio.to_thread(lambda: dev("tap", "Approve once") == "tapped")
        answered = False
        deadline = asyncio.get_running_loop().time() + 12.0
        while asyncio.get_running_loop().time() < deadline:
            try:
                msg = await asyncio.wait_for(ws.receive(), 1.0)
            except asyncio.TimeoutError:
                continue
            if msg.type != aiohttp.WSMsgType.TEXT:
                break
            frame = json.loads(msg.data)
            if frame.get("op") == "approval.resolve":
                await ws.send_str(json.dumps({
                    "op": "approval.resolved", "session_key": frame.get("session_key"),
                    "choice": frame.get("choice"), "resolved": 1, "result_text": "exit 0",
                }))
                answered = True
                break
        await ws.close()
        return rendered, tapped, answered


async def node_action(node_tok: str, frames: list[dict], wait_op: str | None = None,
                      reply: dict | None = None, timeout: float = 12.0) -> dict | None:
    """One short-lived node conversation: hello, send frames, optionally wait and reply."""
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
            await asyncio.sleep(0.25)
        got = None
        if wait_op:
            deadline = asyncio.get_running_loop().time() + timeout
            while asyncio.get_running_loop().time() < deadline:
                try:
                    msg = await asyncio.wait_for(ws.receive(), 1.0)
                except asyncio.TimeoutError:
                    continue
                if msg.type != aiohttp.WSMsgType.TEXT:
                    break
                frame = json.loads(msg.data)
                if frame.get("op") == "approval.resolve" and wait_op == "approval.resolve":
                    got = frame
                    if reply:
                        await ws.send_str(json.dumps(reply | {
                            "session_key": frame.get("session_key"),
                            "choice": frame.get("choice"),
                        }))
                    break
                if frame.get("op") == wait_op:
                    got = frame
                    break
        await asyncio.sleep(0.2)
        await ws.close()
        return got


async def main():
    # 靶上 App 没装：环境/夹具类（devhost 的 classify_tool_error 按 "no such file or directory" 归
    # tool:environment），与 device_pad_three_column / device_adaptive / device_load_older 同口径。
    if not devhost.require_app_installed():
        return 1
    # 夹具 env 读不到（app token / DB 缺失）→ SKIP(77)，不判产品红：旧版打一句 "!! tokens missing"
    # 返回 1，账本读成产品红（judged nothing；M-471 禁止；与 device_pad_three_column /
    # device_adaptive / device_load_older 同口径）。
    if not devhost.env_value("HERMESLINK_APP_TOKEN") or not devhost.env_value("HERMESLINK_DB_URL"):
        print("SKIP  the gateway fixture env is available — 环境未配置：HERMESLINK_APP_TOKEN / "
              "HERMESLINK_DB_URL 读不到；夹具/环境未就绪，不判产品红"
              "（见 devhost.require_gateway_env / infra runbook staging.md）", flush=True)
        return 77
    env = tokens()
    app_tok = env.get("HERMESLINK_APP_TOKEN", "")
    # 前置：靶 App 必须已配对并连上网关（夹具/环境未就绪 → SKIP(77)，不判产品红；M-471）。
    # 未配对时屏上是设置页「未配置」，深链打不开聊天，审批卡 / 未读计数 / 回看胶囊一个都量不到，
    # 逐条 FAIL 会把「靶没配好」读成产品红（#525：读数落在靶上夹具节点的 offline 残影 / 空聊天头）。
    # 放在 mint 节点凭据之前：靶没连网关时不必、也不该再去碰网关。
    if not app_linked_probe():
        print(f"SKIP  the target app is linked to a gateway — 靶上 App 未连上网关（未配对 / 未链接）："
              f"设备日志里没有任何 endpoint 行；属夹具/环境未就绪，不判产品红"
              f"（先 prepare_device 重配靶 → {BASE}）", flush=True)
        return 77
    # 共享 node token 在 STRICT=1 下被网关拒绝（401）；给本次一次性节点自己 mint。
    node_tok = devhost.node_credential(NODE)

    # Register the endpoint, then make it visible on the device. Start from a clean process so a
    # chat left open by the previous run cannot be mistaken for this run's chat.
    dev("force-stop")
    time.sleep(1.5)  # let this device's socket drop out of the gateway clients[] before the diff
    ids_before = connected_device_ids()
    dev("start")
    await node_action(node_tok, [])
    check("chat list is reachable", ensure_list(), f"screen={screen()[:6]}")
    dev("desc", "Refresh")
    time.sleep(2.5)
    check("endpoint chat opens on the device", open_chat(), f"screen={screen()[:8]}")
    dev_id = device_id(ids_before)

    # ---- cell 1: card renders, tap, resolution arrives, leave, re-enter --------------
    rendered, tapped, answered = await card_then_tap(node_tok, app_tok, dev_id)
    check("approval card renders with its command", rendered, f"screen={screen()[:12]}")
    check("card offers its action buttons", has("Approve once"), f"screen={screen()[:12]}")
    check("Approve once is tappable", tapped, f"screen={screen()[:12]}")
    check("the tap reaches the node as approval.resolve", answered, "")
    await asyncio.sleep(1.0)
    check("card reports the decision after the tap", has("Decision sent"), f"screen={screen()[:12]}")

    leave_chat()
    time.sleep(1.0)
    # A resolved card legitimately renders "✓ Approve once" — what must be gone is the *other*
    # button, and the decision line must still be there. Re-entering is a cold start: the history
    # (the resolved card is in Room/the gateway) reaches the screen a few seconds later, so wait for
    # the decision marker instead of reading a half-loaded chat as "the card lost its resolution".
    reopened = open_chat()
    resolved = reopened and wait_until(lambda: has("Decision sent"), timeout=15.0)
    check("cell 1 (hot re-entry): still resolved after leaving and re-entering",
          resolved and not has("Deny"), f"reopened={reopened} screen={screen()[:12]}")

    # ---- cell 2: kill the app, reopen -------------------------------------------------
    dev("force-stop")
    time.sleep(1.0)
    ensure_list()
    reopened = open_chat()
    resolved = reopened and wait_until(lambda: has("Decision sent"), timeout=15.0)
    check("cell 2 (cold start): still resolved after a process kill",
          resolved and not has("Deny"), f"reopened={reopened} screen={screen()[:12]}")

    # ---- cell 3: resolution lands while the app is dead -------------------------------
    dev("force-stop")
    time.sleep(0.8)
    await node_action(node_tok, [{
        "op": "card", "target": {"profile": PROFILE}, "card_id": CARD_B,
        "subkind": "choice", "title": "Pick one", "text": "missed-broadcast card",
        "options": [{"value": "x", "label": "X"}, {"value": "y", "label": "Y"}],
    }, {
        "op": "card.resolved", "card_id": CARD_B, "value": "x", "ok": True,
        "result_text": "took X",
    }])
    time.sleep(0.8)
    ensure_list()
    opened = open_chat()
    # A choice card renders its title + the picked row + the result; the body text is not shown,
    # so assert on the outcome, not on the card's text. The outcome arrives with the history, so
    # wait for it rather than reading a still-loading chat.
    shown = opened and wait_until(lambda: "took X" in screen() and "✓ X" in screen(), timeout=15.0)
    rows = screen()
    check("cell 3 (missed broadcast): the card shows its outcome on open",
          shown, f"screen={rows[:14]}")

    # ---- unread counter ---------------------------------------------------------------
    leave_chat()
    ensure_list()
    # The chat header rendering the profile is NOT "the app is linked": the cold start from cell 3
    # can still be dialing (`Tunnel · connecting`). Messages seeded while the App↔gateway tunnel is
    # down are stored by the gateway but NOT fanned out, so the row badge never climbs and the cell
    # reads `badge=None` on a screen that still says `connecting` (reproduced in this lane: run
    # 20261214-123448-a3e3, clean window). Wait for the link before seeding — bounded, and a no-op
    # when it is already up. Observation channel only: the `badge == "3"` assertion is unchanged.
    device_ui.wait_linked(timeout=40.0)
    # The gateway fans out only to SUBSCRIBED clients, and leaving the chat can drop the
    # subscription: a message seeded in that window is stored but never pushed, so the row badge
    # never climbs (reproduced in this lane: run 20261214-125839-7655 `badge=None` on a screen that
    # already said `Tunnel · linked`). Wait for the subscription, not just the link, before seeding.
    async with aiohttp.ClientSession() as _s:
        await wait_subscribed(_s, app_tok, dev_id, timeout=30.0)
    await node_action(node_tok, [
        {"op": "message", "target": {"profile": PROFILE},
         "msg_id": f"unread-{RUN}-{i}", "text": f"unread probe {i}"} for i in range(3)
    ])
    # Readiness must target the state this cell asserts. The three frames are fanned out one at a
    # time, so the badge climbs 1→2→3; waiting only for a badge to *exist* samples the intermediate
    # count under device load (2026-12-12: run 20261212-232351-4d02 read `badge=1`, an earlier run
    # read `4`, while the SAME tree read the asserted `3` in run 20261212-202020-4e4b). Poll for the
    # asserted count, bounded at the same 10s; the assertion below (`badge == "3"`) is byte-identical,
    # so a genuinely stuck (never reaches 3) or over-counting (skips 3) counter still fails. This is
    # an observation-channel fix only — no assertion / threshold / 窗口 change.
    got = wait_until(lambda: row_badge(NODE, PROFILE) == "3", timeout=10.0)
    badge = row_badge(NODE, PROFILE)
    rows = screen()
    # The badge is the counter on THIS row. The old `"3" in rows` matched `doc-node-1793757232`
    # (any text containing a 3), so the cell passed or failed on unrelated rows — it proved nothing.
    check("chat row carries the unread count", got and badge == "3",
          f"badge={badge} screen={rows[:14]}")

    # ---- tail pill --------------------------------------------------------------------
    opened = open_chat()
    # 40 rows and a finger-down drag: on a 1080x2340 screen ~10 bubbles fit, so 15 rows still left the
    # list at the bottom (canScrollForward false → not "scrolled away"), and `swipe-up` scrolls toward
    # the TAIL — the assertion then had nothing to read back through.
    await node_action(node_tok, [
        {"op": "message", "target": {"profile": PROFILE},
         "msg_id": f"pill-{RUN}-{i}", "text": f"history line {i} " + "x" * 40} for i in range(40)
    ])
    # Settle at the tail first (the history must be on screen before there is anything to read back
    # through), then leave it with a SLOW drag. The old 300ms swipe flung past all 40 rows to the very
    # top — the pill then measured the overshoot, not the feature (measured: screen showed
    # `history line 0..4` and a bare `Jump to newest`, i.e. no unseen-below count).
    loaded = opened and wait_until(lambda: any("history line 39" in t for t in screen()), timeout=20.0)
    for _ in range(4):
        devhost.run("export PATH=$HOME/android-sdk/platform-tools:$PATH; "
                    "adb shell input swipe 540 900 540 1500 700", 90)
        time.sleep(0.5)
        if not any("history line 39" in t for t in screen()):
            break
    await node_action(node_tok, [
        {"op": "message", "target": {"profile": PROFILE},
         "msg_id": f"pill-{RUN}-{i}", "text": f"pill probe {i}"} for i in range(3)
    ])
    # The pill is drawn one frame after the new messages land, so poll for it (bounded): "not yet" is
    # not a pass, but a fixed sleep here is what made the cell flaky.
    shown = wait_until(lambda: any(t.startswith("↓") for t in screen()), timeout=10.0)
    rows = screen()
    check("↓ N pill appears while reading history",
          shown, f"loaded={loaded} screen={rows[:18]}")
    dev("tap-contains", "↓")
    # The jump and the pill's disappearance are two frames, not one instant — poll for the pill, and
    # report the pill separately from the screen, because "still there" and "the list never moved" are
    # different defects and the old detail could not tell them apart.
    rows, pill_rows = [], []
    deadline = time.time() + 6
    while time.time() < deadline:
        rows = screen()
        pill_rows = [t for t in rows if t.startswith("↓")]
        if not pill_rows:
            break
        time.sleep(0.5)
    # The assertion is the pill: it exists only while the list sits away from the tail. "The last
    # seeded row is on screen" is reported as detail, not asserted — the tail after the three probe
    # messages is a probe, not `history line 39`, so asserting on it invented a red.
    at_tail = any(t.startswith("pill probe") or "history line 39" in t for t in rows)
    check("pill clears after jumping to the tail", not pill_rows,
          f"pill={pill_rows} at_tail={at_tail} screen={rows[:6]}")

    # ---- cleanup ----------------------------------------------------------------------
    leave_chat()
    # Import the gateway from this checkout (the main-repo path first, for a host that runs a
    # worktree). Before, only the main-repo path was added: from a worktree whose main checkout is
    # not readable (a sandbox), the cleanup import raised ModuleNotFoundError and the traceback
    # aborted main() — losing the summary even when every assertion was green.
    sys.path.insert(0, "/home/user/hermes_space/hermeslink/gw")
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from hermeslink_gateway.store import Store
    store = Store(devhost.db_url())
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
    print("\n", "✅ DEVICE CARD MATRIX OK" if ok else "❌ FAILURES ABOVE")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
