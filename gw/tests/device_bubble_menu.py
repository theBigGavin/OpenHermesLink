#!/usr/bin/env python3
"""Device gate (M-439): the bubble long-press menu opens at the press point, stays on screen, and a
text selection is visible over an inline-code span.

Two cells against a probe profile, seeded over the node websocket:

  * **menu at the finger** — long-press near the top of a bubble: the menu's top-left must land near
    the press point (the old code anchored it to the bubble's corner, so it opened over the bubble)
    and must sit fully inside the screen. A press lower down must still yield an on-screen menu
    (clamped).
  * **selection over inline code** — enter select-text mode, long-press an inline-code span: the
    span's pixels must change markedly (the opaque code chip used to paint over the selection
    highlight, so the selection was invisible there). The chip turning off plus the selection tint
    both move the pixels; an unchanged region means the selection is still hidden.

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_bubble_menu.py [--self-check]

Readings are window-manager/a11y facts (node bounds, pixel deltas), never "looks right".
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
from collections import Counter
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
            [python, "-c", "import aiohttp, asyncpg, PIL"], capture_output=True, timeout=90,
        ).returncode == 0
    except Exception:
        return False


def _bootstrap() -> None:
    """按需 re-exec 到一个能导入 aiohttp/PIL/asyncpg 的解释器，无论我们是怎么被拉起来的。

    设备壳取**被测树**的 `.venv`，缺了回退 `command -v python3`；lane 工位 / 沙箱没有 `.venv`，
    回退的系统 python3 缺 aiohttp，于是本体以 `ModuleNotFoundError` 秒败 —— 一道形如产品红、
    实为启动解释器的假红（2026-12-09 实测：本机 `/usr/bin/python3` 与 `~/.hermes/tools/python-3.*`
    均无 aiohttp；工位树无 `.venv`）。同类/同修：device_catchup_poll（M-811）、device_chat_dates（M-812）。
    """
    if _deps_ok(sys.executable):
        return
    if os.environ.get("HERMESLINK_BUBBLE_MENU_BOOTSTRAPPED") == "1":
        return  # 已经 re-exec 过一次 —— 绝不循环
    me = os.path.abspath(sys.executable)
    for cand in (VENV_PY, SRC_REPO / ".venv" / "bin" / "python"):
        if not cand.exists() or os.path.abspath(str(cand)) == me:
            continue
        if not _deps_ok(str(cand)):
            continue
        env = dict(os.environ, HERMESLINK_BUBBLE_MENU_BOOTSTRAPPED="1")
        env.pop("PYTHONPATH", None)  # 继承来的 PYTHONPATH 会把树解析错
        sys.stderr.write(f"device_bubble_menu: {sys.executable} lacks aiohttp/PIL/asyncpg — "
                         f"re-exec under {cand}\n")
        sys.stderr.flush()
        os.execve(str(cand), [str(cand), "-u", str(Path(__file__).resolve()), *sys.argv[1:]], env)


_bootstrap()

try:
    import aiohttp  # noqa: E402
    from PIL import Image  # noqa: E402
except Exception as exc:  # noqa: BLE001 — 缺依赖 = 夹具/工具未就绪，不判产品红
    # 标准壳（device_gate_shell.sh）认「带理由的 SKIP（runner 约定 exit 77）」为 skip、不当红：
    # 打 SKIP 行 + exit 77 即绿（**不**打 `fails=`，否则壳会按 rc=77 兜底成 FAIL）。
    print(f"SKIP  device_bubble_menu: 缺运行依赖（aiohttp/PIL：{exc}）—— 夹具/工具未就绪，"
          "不判产品红（先给被测树接上 .venv）", flush=True)
    sys.exit(77)

import devhost
import device_ui as ui

PKG = "cd.hermes.hermeslink"
RUN = str(int(time.time()))
NODE = f"bmenu-node-{RUN}"
PROFILE = f"bmenu-{RUN}"
BODY = f"M439 bubble menu probe {RUN}"
# The probe paragraph must be TALL: the old menu anchored to the bubble's bottom, so a press near the
# top of a tall bubble landed hundreds of px from where the menu opened. Filler makes it wrap.
BODY_TEXT = BODY + " " + ("filler words to make this a tall bubble " * 6)
# Single backticks => inline code (a paragraph, not a code block). No spaces so a long-press selects
# the whole span, and the message is code-only so the whole a11y node IS the code span.
CODE = f"code407{RUN[-5:]}"
CODE_MSG = f"`{CODE}`"

# English labels — the gate launches the app with hl_locale en.
MENU_LABELS = {"Reply", "Forward", "Copy text", "Select message", "Select text", "Delete message"}
SELECT_TEXT = ("Select text", "选择文字")

# How far the menu's top-left may sit from the press point (px). The menu has ~8dp of its own padding
# above the first item and Material3 nudges by a hair (~63px measured at 2.75 density); on a tall
# bubble the old anchored menu was ~385px away, so this is loose enough to be robust and tight enough
# to distinguish old from new.
TOL_PX = 120
# Per-channel delta above which a pixel counts as "changed" (noise floor of the same screenshot).
PIXEL_DELTA = 14
# Fraction of the code span that must change for the selection to count as visible.
CHANGED_FRACTION = 0.10

results: list[bool] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f" — {detail}" if detail else ""), flush=True)


def adb(*args: str, timeout: int = 90) -> str:
    return devhost.shell("export PATH=$HOME/android-sdk/platform-tools:$PATH; adb " + " ".join(args),
                         timeout)


def shot(name: str) -> str:
    remote = f"/tmp/bmenu-{name}.png"
    adb("shell", "screencap", "-p", f"/sdcard/bmenu-{name}.png", timeout=60)
    adb("pull", f"/sdcard/bmenu-{name}.png", remote, timeout=60)
    local = f"/tmp/bmenu-{name}_local.png"
    devhost.pull(remote, local)
    return local


def screen() -> str:
    return " | ".join(t for t in ui.ui("dump").splitlines() if t.strip())


def nodes() -> list[dict]:
    return ui.dump_nodes()


def find(needle: str) -> dict | None:
    return next((n for n in nodes() if needle in n["text"]), None)


def long_press(x: int, y: int) -> None:
    # Delegate to the shared helper: a zero-distance `input swipe` counts as a tap on this
    # emulator; `device_ui.long_press` owns the measured 1px-wiggle form so the gates that need a
    # long-press cannot drift apart or re-introduce the broken one.
    ui.long_press(x, y)


def menu_items() -> list[dict]:
    return [n for n in nodes() if n["text"].strip() in MENU_LABELS]


def menu_box() -> tuple[int, int, int, int] | None:
    """Union of the boxes of the visible dropdown items, or None if no menu is on screen."""
    items = menu_items()
    if not items:
        return None
    x1 = min(n["box"][0] for n in items)
    y1 = min(n["box"][1] for n in items)
    x2 = max(n["box"][2] for n in items)
    y2 = max(n["box"][3] for n in items)
    return x1, y1, x2, y2


def screen_size() -> tuple[int, int]:
    return ui.screen_size()


def region_mode(path: str, box: tuple[int, int, int, int]) -> tuple[int, int, int]:
    im = Image.open(path).convert("RGB")
    x1, y1, x2, y2 = box
    counter: Counter[tuple[int, int, int]] = Counter()
    for y in range(y1, y2, 2):
        for x in range(x1, x2, 2):
            if 0 <= x < im.width and 0 <= y < im.height:
                counter[im.getpixel((x, y))] += 1
    return counter.most_common(1)[0][0]


def region_changed_fraction(path_a: str, path_b: str, box: tuple[int, int, int, int]) -> float:
    a = Image.open(path_a).convert("RGB")
    b = Image.open(path_b).convert("RGB")
    x1, y1, x2, y2 = box
    changed = total = 0
    for y in range(y1, y2, 2):
        for x in range(x1, x2, 2):
            if not (0 <= x < a.width and 0 <= y < a.height):
                continue
            total += 1
            pa, pb = a.getpixel((x, y)), b.getpixel((x, y))
            if max(abs(pa[i] - pb[i]) for i in range(3)) >= PIXEL_DELTA:
                changed += 1
    return changed / total if total else 0.0


async def seed(node_tok: str) -> None:
    async with aiohttp.ClientSession() as session:
        ws = await session.ws_connect(
            devhost.gw_base().replace("http", "ws") + "/node",
            headers={"Authorization": f"Bearer {node_tok}"},
        )
        await ws.send_str(json.dumps({
            "op": "hello", "protocol": 1, "node": NODE,
            "profiles": [PROFILE], "since_seq": 0,
        }))
        await asyncio.sleep(0.3)
        # Two messages: the probe paragraph (menu-position cell) and the code-only span (selection
        # cell). Seeded in this order so the code message is the last, hence the stamped, bubble.
        for msg_id, text in ((f"bm-body-{RUN}", BODY_TEXT), (f"bm-code-{RUN}", CODE_MSG)):
            await ws.send_str(json.dumps({
                "op": "message", "target": {"profile": PROFILE}, "msg_id": msg_id, "text": text,
            }))
            await asyncio.sleep(0.4)
        await ws.close()


def open_chat() -> bool:
    adb("shell", "am", "force-stop", PKG)
    time.sleep(1.0)
    adb("shell", "am", "start", "-n", f"{PKG}/.MainActivity",
        "--es", "hl_locale", "en",
        "--es", "hl_open_profile", PROFILE, "--es", "hl_open_node", NODE)
    # 冷启首帧会盖一层通知权限弹窗（`Allow HermesLink to send you notifications?`），它会吞掉读屏：
    # `uiautomator dump` 只返回顶层窗口，探针段落「不在屏上」被读成产品红（实测 2026-12-09：
    # mini1-avd 靶 0.7.102 冷启即弹，run 20261209-095856-8d8c 读数就是这层弹窗）。
    # 共享助手先点掉（同 device_first_run / device_pairing；无弹窗时立即返回，不改任何断言）。
    ui.dismiss_system_dialogs()
    deadline = time.time() + 25
    while time.time() < deadline:
        if BODY in screen():
            return True
        ui.dismiss_system_dialogs()
        time.sleep(1.0)
    return False


def app_linked(timeout: float = 45.0) -> bool:
    """前置（M-471，**不是断言**）：靶上 App 与网关**真正握手成功**（日志 `linked (hello.ack)`）。

    本道要发消息、再按 profile 打开会话读屏；只有 App **已配对并握手成功**这条会话才同步得进来。
    未配对（冷启停在设置页）/ 网关不可达时，旧版把这种**夹具/环境未就绪**读成看起来像产品缺陷的
    FAIL（"the seeded chat opens"），方向指错。只认握手完成的 `linked (hello.ack)`：拨号期的
    `endpoint …` 行不算连上（网关不可达时照样打）。SKIP(77) 交回（同 device_catchup_poll /
    device_chat_dates / device_image_only_bubble）。
    """
    deadline = time.time() + timeout
    while True:
        logs = adb("shell", "logcat", "-d", "-s", "HermesLink:V")
        if "linked (hello.ack)" in (logs or ""):
            return True
        if time.time() >= deadline:
            return False
        time.sleep(2.0)


def within(actual: float, expected: float, tol: float) -> bool:
    return abs(actual - expected) <= tol


def on_screen(box: tuple[int, int, int, int], w: int, h: int) -> bool:
    return box[0] >= 0 and box[1] >= 0 and box[2] <= w and box[3] <= h


def wait_menu(timeout: float = 6.0) -> tuple[int, int, int, int] | None:
    """Poll for the dropdown. `uiautomator dump` flakes ("already registered") and the menu animates
    in, so a single read right after the press is not a reading — poll, with a bounded window."""
    end = time.time() + timeout
    while time.time() < end:
        mb = menu_box()
        if mb is not None:
            return mb
        time.sleep(0.5)
    return None


def dismiss() -> None:
    """BACK closes an open dropdown; only ever sent when a menu was actually seen (a blind BACK on a
    closed menu pops the chat)."""
    adb("shell", "input", "keyevent", "4")
    time.sleep(0.8)


def press_for_menu(point_of, attempts: int = 3) -> tuple[tuple[int, int, int, int] | None, tuple[int, int] | None]:
    """Long-press at `point_of()` and wait for the dropdown, retrying on a miss.

    Both the long-press recognition and `uiautomator dump` are intermittent on this emulator (the
    dump crashes with "UiAutomationService already registered"), so a single miss is not a reading.
    Between attempts the chat is re-opened to reset the layout.
    """
    for i in range(attempts):
        point = point_of()
        if point is None:
            open_chat()
            continue
        long_press(*point)
        mb = wait_menu(4.0)
        if mb is not None:
            return mb, point
        open_chat()
    return None, None


async def main() -> int:
    # 前置（M-471 同族，**不是断言**）：`--kind check` 的设备 run 从设备壳直达本体、**绕过** guarded
    # 入口的装包/env_repair。靶上（本机/远端 adb）没有在线设备时旧版直接往 adb 动作撞 `devhost.ToolError`
    # 冒成 traceback，被折成 `fails=1`（假红）。`device_present()` 只问「宿主上有没有设备」
    # （<0.1s，`check_serial=False`，不抛）—— 没有就 SKIP(77)（同 device_catchup_poll / device_chat_dates）。
    if not devhost.device_present():
        print("SKIP  device_bubble_menu: 靶上（或本机 adb）没有在线设备 —— 未配置设备靶，本道判不了，"
              "属夹具/环境未就绪，不判产品红（先 `ops/dev.sh probe` 确认靶在线 + prepare_device 重配）",
              flush=True)
        return 77
    if not devhost.require_app_installed():
        return 1
    if not devhost.require_gateway_env():
        return 1
    # 干净日志窗口 + 冷启，等握手完成的 `linked (hello.ack)`（只认它，拨号期 `endpoint …` 行不算连上）。
    # 只有 App 已配对并握手成功，节点 WS 打的 seed 才同步得进来；否则读数是「空会话」，把它读成产品
    # 缺陷会指错方向（M-471：夹具/环境未就绪 ≠ 产品红；同 device_catchup_poll / device_chat_dates）。
    adb("shell", "logcat", "-c")
    adb("shell", "am", "force-stop", PKG)
    time.sleep(1.0)
    adb("shell", "am", "start", "-n", f"{PKG}/.MainActivity", "--es", "hl_locale", "en")
    if not app_linked():
        print("SKIP  靶上 App 未连上网关（未配对/未链接）：冷启后 45s 内日志里没有 `linked (hello.ack)`"
              " —— 种子会话同步不进来，本道判不了，属夹具/环境未就绪，不判产品红（先 prepare_device 重配靶）",
              flush=True)
        return 77
    node_tok = devhost.node_credential(NODE, devhost._app_token())
    await seed(node_tok)
    check("the seeded chat opens", open_chat(), f"profile={PROFILE}")

    w, h = screen_size()

    # ---- cell 1: the menu opens at the press point, on screen --------------------------------
    body = find(BODY)
    if body is None:
        check("the probe paragraph is on screen", False, f"screen={screen()[:160]!r}")
        await _db_cleanup(NODE)
        return _finish()
    bubble_bottom = body["box"][3]

    def body_point() -> tuple[int, int] | None:
        n = find(BODY)
        return None if n is None else ((n["box"][0] + n["box"][2]) // 2, n["box"][1] + 8)

    mb, press = press_for_menu(body_point)
    if mb is None or press is None:
        check("long-press opens the menu", False, f"screen={screen()[:160]!r}")
    else:
        check("long-press opens the menu", True, f"menu={mb} press={press}")
        # The anchor's top-left is the press point; the menu adds its own ~8dp top padding.
        check("the menu's top is at the press point (not the bubble's corner)",
              within(mb[1], press[1], TOL_PX),
              f"menu.top={mb[1]} press.y={press[1]} tol={TOL_PX} (bubble bottom={bubble_bottom})")
        check("the menu's left is at the press point",
              within(mb[0], press[0], TOL_PX),
              f"menu.left={mb[0]} press.x={press[0]} tol={TOL_PX}")
        check("the menu is fully on screen", on_screen(mb, w, h), f"menu={mb} screen=({w},{h})")
        dismiss()

    # (Viewport clamping near an edge is covered by the unit test bubbleMenu math:
    #  BubbleMenuMathTest.nearBottomEdgeIsClampedInsideTheViewport et al. — a device press near an
    #  edge here would measure Material3's own clamp, not ours, and adds a flaky gesture.)

    # ---- cell 2: selection is visible over the inline-code span --------------------------------
    # Fresh chat so the menu is closed and the code bubble sits at a known place.
    open_chat()
    code_node = find(CODE)
    if code_node is None:
        check("the code span can be located for selection", False, f"screen={screen()[:160]!r}")
        await _db_cleanup(NODE)
        return _finish()
    code_box = code_node["box"]
    before = shot("code-before")

    # Enter select-text mode through THIS bubble's own menu: the flag is per message bubble, so
    # opening it from the other message would leave this span unselectable.
    def code_top_point() -> tuple[int, int] | None:
        n = find(CODE)
        return None if n is None else ((n["box"][0] + n["box"][2]) // 2, n["box"][1] + 8)

    mb_sel, _ = press_for_menu(code_top_point)
    # Tap the item through the emu_ui locator (retries its own dump) rather than trusting one flaky
    # `menu_items()` read: the menu is on screen, the dump that lists it is not guaranteed.
    label = "not-found"
    if mb_sel is not None:
        for _ in range(4):
            for candidate in SELECT_TEXT:
                if ui.ui("tap", candidate) == "tapped":
                    label = candidate
                    break
            if label != "not-found":
                break
            time.sleep(0.5)
    check("the code bubble's menu offers Select text", label != "not-found",
          f"menu={mb_sel} items={[n['text'] for n in menu_items()]}")

    after = shot("code-selected")
    frac = region_changed_fraction(before, after, code_box)
    if label != "not-found":
        # Selecting the span is a *second* long-press, and this emulator drops long-presses
        # intermittently — the very fact `press_for_menu` retries for the menu. A dropped press
        # leaves the region byte-identical (no menu, no highlight), which the assertion below used
        # to read as "the selection is still hidden" (the M-439 product defect) even though nothing
        # was ever selected: measured 2026-12-11 on the same target+box, runs 20261211-022500-6f6c
        # … green changed≈0.90, then 20261211-025514-bddc / 20261211-033839-b320 red changed=0.00
        # with the region mode UNCHANGED (221,227,219)->(221,227,219). The press is retried (and the
        # region re-read while the highlight renders) exactly like the menu press; the assertion
        # (frac >= CHANGED_FRACTION) and every threshold/observation window are unchanged.
        for _attempt in range(3):
            time.sleep(1.2)
            node = find(CODE)
            cx1, cy1, cx2, cy2 = node["box"] if node is not None else code_box
            long_press((cx1 + cx2) // 2, (cy1 + cy2) // 2)
            for _poll in range(3):
                time.sleep(0.6)
                after = shot("code-selected")
                frac = region_changed_fraction(before, after, code_box)
                if frac >= CHANGED_FRACTION:
                    break
            if frac >= CHANGED_FRACTION:
                break
    mode_before = region_mode(before, code_box)
    mode_after = region_mode(after, code_box)
    check("selecting an inline-code span changes its pixels (selection no longer hidden)",
          frac >= CHANGED_FRACTION,
          f"changed={frac:.2f} (>= {CHANGED_FRACTION}) mode {mode_before} -> {mode_after} box={code_box}")

    await _db_cleanup(NODE)
    return _finish()


def _finish() -> int:
    ok = all(results)
    print("\n" + ("✅ BUBBLE MENU OK" if ok else "❌ FAILURES ABOVE"))
    return 0 if ok else 1


async def _db_cleanup(node: str) -> None:
    try:
        import asyncpg
        conn = await asyncpg.connect(devhost.db_url())
        try:
            await conn.execute("DELETE FROM messages WHERE node_id = $1", node)
            await conn.execute("DELETE FROM profiles WHERE node_id = $1", node)
            await conn.execute("DELETE FROM nodes WHERE node_id = $1", node)
        finally:
            await conn.close()
        print("cleanup: rows removed")
    except Exception as exc:  # cleanup must not turn a green gate red
        print(f"!! cleanup: {exc}")


def selftest() -> int:
    """Gate-internal math (no device): the two rules the cells assert, with red samples.

    `python3 gw/tests/device_bubble_menu.py --self-check`
    """
    global results
    results = []
    # 1) menu at the press point: the old anchored menu (top = bubble bottom) is red.
    press_y, bubble_bottom = 300, 900
    check("press point within tolerance -> PASS", within(press_y + 20, press_y, TOL_PX))
    check("old anchored menu (bubble corner) -> FAIL", not within(bubble_bottom, press_y, TOL_PX))
    # 2) clamping: a menu poking off the bottom is not on screen.
    check("menu inside screen -> PASS", on_screen((100, 300, 400, 700), 1080, 2400))
    check("menu past the bottom -> FAIL", not on_screen((100, 2300, 400, 2500), 1080, 2400))
    # 3) selection visibility threshold: unchanged span -> FAIL, a third changed -> PASS.
    check("unchanged code span -> FAIL", not (0.0 >= CHANGED_FRACTION))
    check("one third changed -> PASS", (1 / 3) >= CHANGED_FRACTION)
    return _finish()


if __name__ == "__main__":
    if "--self-check" in sys.argv:
        sys.exit(selftest())
    sys.exit(asyncio.run(main()))
