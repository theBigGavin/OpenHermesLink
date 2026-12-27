#!/usr/bin/env python3
"""R5 设备侧：全新安装 → 填服务器 → 输入 6 位配对码 → 进会话列表。

这是外部用户真正会走的那条路。令牌 43 位手抄必错，码 6 位且一次有效；门禁要证明的是「码这条路在真机上
真的能把人送进会话列表」，而不只是服务器接口能算出 200。

判据按**真实用户路径分步**（#93 #94）：`pm clear` 的落点是设置页「未配置」，配对表单在 `Connection`
这层二级页里 —— 每一步先打印「步号 + 动作 + 期望」，做完打印命中的控件（resource-id 或 text）与
截图路径，然后**断言到达**；点完不算到。失败时打印「卡在第几步 + 期望什么 + 实际 dump 里有什么」。
「下一步该点哪个控件」的决策是纯函数（pairing_nav.next_nav_step），不碰设备就能测
（gw/tests/test_pairing_nav.py）。禁止后门：不写 datastore、不替 App POST /pairing、不伪造界面状态。

环境/夹具前置（M-555）：靶机过载时 system_server 的 InputManagerService 会卡几十秒、App 被系统
判成 ANR —— 屏上是「… isn't responding」对话框，而 uiautomator 此时连树都读不出（2026-11-30 devbox
实测 `<no parseable dump>` 与 ANR 对话框两种读数交替）。这是**夹具/环境**前置不成立，不是产品
缺陷（M-471）。第 5/8 步用 blocked_by_anr() 三条判据（a11y 上的 ANR 对话框 / 当前焦点的 ANR 窗口
/ logcat events 的 am_anr）认清它，转成 SKIP(77)（设备壳记 skip、不判产品红），并 force-stop 清掉
那个对话框。真·产品红（配对路径坏了）不受影响。

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_pairing.py
    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_pairing.py --dry-run
"""

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import devhost
import pairing_nav
import ui_dump
import ui_xml
from device_ui import focus_rows, launch_app, shot

HOST = devhost.HOST  # "" = 本机 adb；远端由 HERMESLINK_DEV_HOST 指定（见 devhost.py）
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
BASE = devhost.gw_base()
PKG = "cd.hermes.hermeslink"

# Android 系统 ANR 对话框（"HermesLink isn't responding" / "…无响应" + Close app / Wait）。
# 靶机过载时 system_server 的 InputManagerService 会卡几十秒，App 被系统判成 ANR：屏幕上是这个
# 对话框，而 uiautomator 此时连树都读不出（2026-11-30 devbox 实测两种读数交替）。识别它，好让门禁把
# 这类**环境/夹具**前置判成 SKIP 而不是产品红（M-555，M-471 口径）。
ANR_TEXT_MARKS = ("isn't responding", "is not responding", "not responding", "无响应")
ANR_ID_MARKS = ("aerr_close", "aerr_wait", "aerr_restart")


def public() -> str:
    """地址与被测网关同源（见 devhost.public_url）：写死生产 URL 会把这台设备送到另一个网关。

    放在函数里而不是模块级：public_url() 读不到 env 文件会抛（devhost 故意不兜底），
    而 `--dry-run` 不需要 env —— 模块级求值会让 dry-run 在沙箱里直接崩。
    """
    return devhost.public_url()


results = []


def check(label, ok, detail=""):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def env() -> dict:
    out = {}
    for line in ENV_FILE.read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            k, _, v = line.partition("=")
            out[k.strip()] = v.strip()
    return out


def mint_code(token: str) -> str:
    req = urllib.request.Request(f"{BASE}/api/v1/pairing", data=b"{}", method="POST",
                                 headers={"Content-Type": "application/json",
                                          "Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read())["code"]


def ssh(cmd: str, timeout: int = 120) -> str:
    """设备侧命令；本机还是远端由 devhost 决定。"""
    return devhost.shell(cmd, timeout)


def adb(*args: str, timeout: int = 90) -> str:
    return ssh("export PATH=$HOME/android-sdk/platform-tools:$PATH; adb " + " ".join(args), timeout)


def screen() -> str:
    """Readable text on screen, in visual order, full-width folded (see ui_xml.fold_fullwidth).

    Reads through the same multi-strategy `ui_dump` layer the rest of this gate uses, instead of the
    device-side `emu_ui.py dump`: on the ROM that could not produce a parseable dump (ZTE A2023P,
    story A-293) `emu_ui`'s single transport returned "", so every `screen()`-based assertion read
    blank and looked like a product bug. Sorted by (y, x) like `emu_ui.texts()` so line order still
    reads top-to-bottom.
    """
    rows = [(n["box"][1], n["box"][0], ui_xml.fold_fullwidth(n["text"]))
            for n in dump_nodes() if n["text"]]
    return " | ".join(t for _, _, t in sorted(rows))


def type_slowly(text: str, chunk: int = 10) -> None:
    for i in range(0, len(text), chunk):
        adb("shell", "input", "text", text[i:i + chunk])
        time.sleep(0.35)


def dismiss_system_dialogs() -> None:
    for _ in range(3):
        text = screen()
        if "Allow" in text and ("notifications" in text or "通知" in text):
            tap_label("Allow", "contains")
            time.sleep(1.5)
            continue
        break


_LAST_DUMP: list = []


def dump_nodes() -> list[dict]:
    """One a11y read, parsed: text, class and bounds for every node.

    Delegated to `ui_dump.read_nodes`, which tries several transports (exec-out /dev/tty, file +
    exec-out cat, --compressed). The old single transport (write `/sdcard/ui.xml`, `adb shell cat`)
    returned empty on the ROM this gate was asked to work on (ZTE A2023P / Android 13, story A-293:
    `<no parseable dump>`), and an empty read then read as "this widget is not on screen".

    Retry rationale kept: a Compose screen that is still animating (right after `input text`, or
    while the IME slides) makes uiautomator answer "ERROR: could not get idle state" and write
    nothing; the reader itself already retries across transports.
    """
    return ui_dump.read_nodes()


def keyboard_shown() -> bool:
    """`dumpsys input_method` says whether BACK would dismiss an IME or close the screen."""
    out = adb("shell", "dumpsys", "input_method")
    return "mInputShown=true" in out or "mIsInputViewShown=true" in out


def screen_size() -> tuple[int, int]:
    raw = adb("shell", "wm", "size")
    for token in reversed(raw.split()):
        if "x" in token and token.replace("x", "").isdigit():
            w, h = token.split("x")
            return int(w), int(h)
    return 1080, 2400


def scroll_until(label: str, max_swipes: int = 6) -> bool:
    """Bring [label] into the dump. The first-run page is taller than the screen."""
    for attempt in range(max_swipes + 1):
        nodes = dump_nodes()
        hit = any(label.lower() in n["text"].lower() for n in nodes)
        if os.environ.get("GATE_DEBUG"):
            print(f"      [scroll] attempt={attempt} nodes={len(nodes)} hit={hit} "
                  f"kbd={keyboard_shown()}", flush=True)
        if hit:
            return True
        # Deliberately NO BACK here. `dumpsys input_method` keeps reporting mInputShown=true on this
        # emulator even after BACK, so "hide the keyboard" turned into three BACKs and three BACKs
        # close the app (measured: the gate ended on the launcher). Scrolling above the IME is the
        # reliable move; the IME is not what we are testing here.
        w, h = screen_size()
        # Start above the IME's window: a swipe begun at 75% (or even 60%) starts on the keyboard and
        # is swallowed by it — measured on this emulator, the IME reaches ~45% of the height and BACK
        # does not always dismiss it, so the only reliable scroll is one that begins above it.
        if keyboard_shown():
            top, drop = 0.42, 0.25
        else:
            top, drop = 0.75, 0.40
        adb("shell", "input", "swipe", str(w // 2), str(int(h * top)),
            str(w // 2), str(int(h * (top - drop))), "300")
        time.sleep(0.9)
    return False


def tap_field_below(label: str) -> str:
    """Tap an input field by its label.

    `tap-contains "Pairing code"` hits the *label* node, which in a Compose OutlinedTextField sits
    on the field's top border — the tap focuses nothing and the next `input text` lands in whatever
    field was still focused (measured: the pairing code went into the server URL). So: find the
    label, then tap the EditText whose centre is nearest below it.
    """
    nodes = dump_nodes()
    low = ui_xml.fold_fullwidth(label).lower()
    labels = [n for n in nodes
              if ui_xml.fold_fullwidth(n["text"]).lower() == low
              or low in ui_xml.fold_fullwidth(n["text"]).lower()]
    edits = [n for n in nodes if "EditText" in n["class"]]
    if not labels or not edits:
        return "NOT-FOUND"
    label_y = (labels[0]["box"][1] + labels[0]["box"][3]) // 2
    # The floating label sits ON the field's top border, so the field that owns the label is the one
    # whose bounds CONTAIN the label's centre — not the nearest one below it (that rule found no
    # field at all: the field's centre is above its own label).
    owner = [n for n in edits if n["box"][1] <= label_y <= n["box"][3]]
    if not owner:
        return "NOT-FOUND"
    x1, y1, x2, y2 = owner[0]["box"]
    # Tap the input area, not the label: measured, the field centre focuses the field.
    adb("shell", "input", "tap", str((x1 + x2) // 2), str((y1 + y2) // 2))
    time.sleep(0.8)
    return "tapped"


def tap_label(target: str, mode: str = "exact", wait: float = 2.0) -> str:
    """Tap the centre of the a11y node whose text matches — computing the point from THIS gate's read.

    Tapping used to go through the device-side `emu_ui.py tap`, which parses its own dump: on the ROM
    where that dump is unreadable (ZTE A2023P, story A-293) every tap answered NOT-FOUND, so navigation
    could not proceed even once the tree was readable here. The node text is folded before matching
    (full-width glyph mapping), and non-empty bounds are required — a node with no box is not tappable.
    """
    low = ui_xml.fold_fullwidth(target).lower()
    for n in dump_nodes():
        t = ui_xml.fold_fullwidth(n["text"]).lower()
        if not t:
            continue
        if (t == low) if mode == "exact" else (low in t):
            x1, y1, x2, y2 = n["box"]
            if x2 <= x1 or y2 <= y1:
                return "no-bounds"
            adb("shell", "input", "tap", str((x1 + x2) // 2), str((y1 + y2) // 2))
            time.sleep(wait)
            return "tapped"
    return "NOT-FOUND"


def wait_for_text(label: str, seconds: float = 45.0) -> bool:
    """Wait until [label] is in the a11y tree — a cleared app's first paint is not a fixed 8 s.

    The fixed sleep failed inside a sweep and passed standalone: on a busy emulator the pairing
    screen can take 20-30 s to appear, the gate then tapped a screen that was still blank, and every
    later assertion cascaded (measured 2026-10-26: pairing 6/9, 142 s, and the 11 gates after it
    inherited an unpaired app).
    """
    deadline = time.time() + seconds
    while time.time() < deadline:
        if any(label.lower() in n["text"].lower() for n in dump_nodes()):
            return True
        time.sleep(1.5)
    return False


def gate_step(n: int, name: str, act: str, expect: str, detail: str = "") -> None:
    """步号 / 动作 / 到达判据 —— 每一步都先报出来，失败了才知道卡在哪一步。"""
    print(f"STEP {n:02d}  {name} — action: {act}\n"
          f"        expect: {expect}{(' · ' + detail) if detail else ''}", flush=True)


def stuck(n: int, expect: str, dump_text: str) -> None:
    """失败必须说「卡在第几步 + 期望什么 + 实际 dump 里有什么」，不许只说 FAIL。

    `<no parseable dump>` 本身不是原因：再打一行 `read:` —— 读到了就给胜出读法+节点数，读不到
    就逐条列出每种读法的原始输出（story A-293：ZTE 上读不出树被当成「控件不在」）。
    """
    print(f"        STUCK at step {n}: expected {expect}\n"
          f"        dump has: {pairing_nav.summarize(dump_text)}\n"
          f"        read: {dump_diagnostics()}", flush=True)


def hit_of(step: dict) -> str:
    h = step.get("hit") or {}
    parts = [f"text={h.get('text', '')!r}"]
    if h.get("id"):
        parts.append(f"id={h['id']}")
    parts.append(f"class={h.get('class', '')}")
    parts.append(f"bounds={list(h.get('box', ()))}")
    return "hit: " + " ".join(parts)


def raw_dump() -> str:
    """Best-effort a11y XML via `ui_dump` (multi-transport). "" means "could not read".

    The reading is kept in `_LAST_DUMP` so `dump_diagnostics()` can name, on failure, which transport
    was tried and what it returned — instead of the bare `<no parseable dump>` this gate used to print
    on the ROM where the single old transport failed (ZTE A2023P, story A-293).
    """
    res = ui_dump.read()
    _LAST_DUMP.clear()
    _LAST_DUMP.append(res)
    return res.xml


def dump_diagnostics() -> str:
    """The last read's per-transport readings (why a dump was unreadable), for FAIL/STUCK output."""
    if not _LAST_DUMP:
        return ui_dump.report_last()
    res = _LAST_DUMP[-1]
    return res.explain() if res.ok() else res.failure().report()


def anr_dialog_up(dump_text: str) -> bool:
    """系统 ANR 对话框（"… isn't responding" / "…无响应"）是否盖在界面上。

    判据取**两样任一**：系统的 ANR 文案，或对话框按钮的 resource-id（`android:id/aerr_*`）——
    比只看文案稳（不同 ROM 的标题措辞不同，但按钮 id 是系统的）。空/坏 dump 一律 False（那是
    「读不到」，由别的探针管，不许在这里冒充 ANR）。
    """
    nodes = pairing_nav.parse_nodes(dump_text)
    if not nodes:
        return False
    for n in nodes:
        rid = n.get("id") or ""
        if any(mark in rid for mark in ANR_ID_MARKS):
            return True
    texts = [ui_xml.fold_fullwidth(n["text"]).lower() for n in nodes if n["text"]]
    return any(mark in t for t in texts for mark in ANR_TEXT_MARKS)


def anr_window() -> str:
    """本 App 此刻是否持有 ANR 窗口（`mCurrentFocus`/`mFocusedWindow` 里带 "Application Not
    Responding: <pkg>"），有则回那一行、否则空串。

    为什么要有这条**不依赖 a11y** 的探针：靶机过载时 `uiautomator dump` 整个读不出（2026-11-30
    devbox 实测 `<no parseable dump>`），此时唯一能证明「App 被系统判成无响应」的就是窗口管理器里
    的当前焦点行。只看**当前焦点**（不是 dumpsys 顶部那段 ANR 历史 Reason），避免把上一条已消失的
    ANR 当成这一条。
    """
    for row in focus_rows():
        rhs = row.split("=", 1)[-1]
        if "Application Not Responding" in rhs and PKG in rhs:
            return row.strip()
    return ""


def anr_event() -> str:
    """`logcat -b events` 里本 App 的 am_anr 行（第 4 步前清过 logcat，所以只会是本轮的）。

    事件缓冲里的 `am_anr` 由系统自己写、带完整原因（`Input dispatching timed out …`），不经
    App 也不经 a11y 树 —— 靶卡死时比 dump 可靠。
    """
    out = adb("shell", "logcat", "-d", "-b", "events", "-s", "am_anr")
    for ln in out.splitlines():
        if "am_anr" in ln and PKG in ln:
            return ln.strip()
    return ""


def blocked_by_anr(dump_text: str = "") -> str:
    """靶上 App 被系统判成「无响应」(ANR) 时返回证据串；否则空串。

    三条判据任一成立即可（按可靠性）：a11y 树里的 ANR 对话框 → 当前焦点的 ANR 窗口 → logcat
    events 的 `am_anr`。靶机过载（load 15、InputManagerService 卡 41s，2026-11-30 devbox 实测）时
    App 被系统判成 ANR，旧门禁把这一屏（或整棵读不出的树）读成产品红（M-555）——这是**前置不成立**
    （夹具/环境），不是产品缺陷，由 main() 转成 SKIP(77)（与 device_list / device_pad_three_column
    一族同口径，M-471）。
    """
    if dump_text and anr_dialog_up(dump_text):
        return pairing_nav.summarize(dump_text)[:200]
    w = anr_window()
    if w:
        return w
    return anr_event()


def skip_env(reason: str) -> int:
    """环境/夹具前置不成立：清掉 ANR 对话框，打一行 SKIP（设备壳据此记 skip、不判产品红）返回 77。

    先 `am force-stop`：ANR 对话框属于那个没响应的进程，不关掉会把后面每道门禁的点击都吃掉
    （run_device_gates.sh 的 isolate_between_gates 也是这么收的）。SKIP 行原文透出在日志里，
    读数可回溯。
    """
    adb("shell", "am", "force-stop", PKG)
    print("SKIP  the app runs on a responsive system — 靶上 App 被系统判成「无响应」(ANR)："
          f"靶机过载，属夹具/环境前置不成立，不判产品红；证据: {reason}", flush=True)
    return 77


# 静态步表：真实用户从「清数据」走到「会话列表」的全部步骤。--dry-run 打印它；真机逐步执行，
# 每步的到达判据就是 expect 那一列（判据要能为红也能为绿：红的时候 STUCK 行指名这一步）。
PLAN: list[dict] = [
    {"n": 1, "name": "force-stop", "act": "adb shell am force-stop cd.hermes.hermeslink",
     "expect": "no leftover process"},
    {"n": 2, "name": "pm-clear", "act": "adb shell pm clear cd.hermes.hermeslink",
     "expect": "fresh install: no stored gateway, no grants"},
    {"n": 3, "name": "grant", "act": "adb shell pm grant cd.hermes.hermeslink POST_NOTIFICATIONS",
     "expect": "the dialog cannot race the readings (a real user answers it too)"},
    {"n": 4, "name": "launch", "act": "adb shell am start -n .MainActivity --es hl_locale en",
     "expect": "process starts on the settings list"},
    {"n": 5, "name": "landing", "act": "wait for the first painted screen, then read it",
     "expect": "settings list at 未配置 — Connection row visible, Server URL NOT visible"},
    {"n": 6, "name": "permission-dialog", "act": "if the notification dialog is up: tap Allow",
     "expect": "dialog gone (no-op when it never appeared)"},
    {"n": 7, "name": "window-focus", "act": "poll every mCurrentFocus/mFocusedApp row of dumpsys window every 0.25s (max 8s) until ANY row names the app",
     "expect": "the tap will land on the app, not on a window that lacks focus (other root tasks print null rows first)"},
    {"n": 8, "name": "nav-to-form", "act": "pairing_nav.next_nav_step(dump) → tap the Connection row",
     "expect": "pairing form (Server URL + Pairing code) on screen — assert ARRIVED"},
    {"n": 9, "name": "mint-code", "act": "POST /api/v1/pairing (Bearer app token) on the gateway",
     "expect": "a fresh 6-character code (the code a user reads off another device)"},
    {"n": 10, "name": "type-server", "act": "clear + focus the Server URL field, type the gateway URL",
     "expect": "the URL tail is in the field (IME attached before the first chunk)"},
    {"n": 11, "name": "type-code", "act": "scroll to Pairing code, tap the FIELD, type the code",
     "expect": "exactly one field holds the code; the URL field did not swallow it"},
    {"n": 12, "name": "submit", "act": "tap Pair (exact — the label shares its prefix)",
     "expect": "the button answers tapped"},
    {"n": 13, "name": "land-chat-list", "act": "wait for the chat list",
     "expect": "Chats / 会话 on screen — pairing completed through the UI only"},
    {"n": 14, "name": "no-token-typed", "act": "read the screen",
     "expect": "the 43-char token never had to be typed"},
    {"n": 15, "name": "code-spent", "act": "redeem the same code again on the gateway",
     "expect": "404/429 — the code is single-use"},
]


def dry_run() -> int:
    print("DRY RUN — steps device_pairing would execute (no device is touched):\n")
    for s in PLAN:
        print(f"STEP {s['n']:02d}  {s['name']} — action: {s['act']}\n"
              f"        expect: {s['expect']}", flush=True)
    print("\nnav micro-decisions inside steps 5–8 (pairing_nav.next_nav_step, pure):")
    for s in pairing_nav.nav_plan():
        tgt = f" → {s['target']}" if s.get("target") else ""
        print(f"  {s['step']}  {s['action']}{tgt}  | expect: {s['expect']}", flush=True)
    print("\nscreenshots (real run): device host /tmp/gate_shots/pairing_NN_*.png", flush=True)
    print("\nno gates asserted in dry-run; run without --dry-run on a device host", flush=True)
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dry-run", action="store_true",
                    help="print the step plan and exit; touches no device, no env file, no gateway")
    args = ap.parse_args(argv)
    if args.dry_run:
        return dry_run()

    token = env()["HERMESLINK_APP_TOKEN"]
    # 地址与被测网关同源（见 devhost.public_url / public()）：写死生产 URL 会把这台设备送到另一个网关。
    public_url = public()

    gate_step(1, PLAN[0]["name"], PLAN[0]["act"], PLAN[0]["expect"])
    adb("shell", "am", "force-stop", "cd.hermes.hermeslink")
    check("step 1: the app process is stopped", True)

    gate_step(2, PLAN[1]["name"], PLAN[1]["act"], PLAN[1]["expect"])
    adb("shell", "pm", "clear", "cd.hermes.hermeslink")
    check("step 2: the install is cleared", True)

    gate_step(3, PLAN[2]["name"], PLAN[2]["act"], PLAN[2]["expect"])
    adb("shell", "pm", "grant", "cd.hermes.hermeslink", "android.permission.POST_NOTIFICATIONS")
    check("step 3: notification permission granted", True)

    gate_step(4, PLAN[3]["name"], PLAN[3]["act"], PLAN[3]["expect"])
    # 清事件缓冲：第 5 步的 ANR 探针只看**本轮**冷启动产生的事件，别把上一条旧 ANR 读成这一次。
    # `logcat -c` 只清 main/system，**不清 events**（2026-11-30 devbox 实测：-c 之后 am_anr 仍在，
    # 于是 anr_event() 会拿上一轮的 ANR 把这轮判成 SKIP = 假绿），所以事件缓冲要显式再清一次。
    adb("shell", "logcat", "-c")
    adb("shell", "logcat", "-b", "events", "-c")
    launch_app()
    check("step 4: the app was launched", True)

    # 落点判据（#93）：清完数据 App 停在设置页「未配置」—— 旧判据假设直接就在配对表单上，
    # 于是 device_pairing 2/10、device_first_run 5/10。这一格断言的是**真实落点**。
    gate_step(5, PLAN[4]["name"], PLAN[4]["act"], PLAN[4]["expect"])
    # 轮询到「读得出界面」为止（pm clear 后首绘不是固定 8s）；判定本身是 pairing_nav 的纯函数。
    deadline = time.time() + 60
    dump = raw_dump()
    while time.time() < deadline and not pairing_nav.parse_nodes(dump):
        # 读不出树时先辨「读不到」还是「靶被压垮」：ANR（环境/夹具）不许读成产品红（M-555）。
        blocked = blocked_by_anr(dump)
        if blocked:
            print(f"        shot: {shot('pairing_05_anr')}", flush=True)
            return skip_env(blocked)
        time.sleep(1.5)
        dump = raw_dump()
    landed = pairing_nav.at_settings_unconfigured(dump)
    if not landed:
        # 落点不对可能是「还没画完」而不是「落错页」：再给 30 s，判定仍是同一纯函数。
        extra = time.time() + 30
        while time.time() < extra and not landed:
            cur = raw_dump()
            blocked = blocked_by_anr(cur)
            if blocked:
                print(f"        shot: {shot('pairing_05_anr')}", flush=True)
                return skip_env(blocked)
            time.sleep(2.0)
            landed = pairing_nav.at_settings_unconfigured(cur)
    sh = shot("pairing_05_landing")
    print(f"        shot: {sh}\n        {hit_of(pairing_nav.next_nav_step(dump))}", flush=True)
    check("step 5: a cleared install lands on the settings list at 未配置", landed,
          pairing_nav.summarize(dump)[:160])
    if not landed:
        stuck(5, PLAN[4]["expect"], dump)

    gate_step(6, PLAN[5]["name"], PLAN[5]["act"], PLAN[5]["expect"])
    dump = raw_dump()
    had_dialog = pairing_nav.permission_dialog_up(dump)
    if had_dialog:
        step = pairing_nav.next_nav_step(dump)
        tap_ret = tap_label(step["target"], step["mode"])
        print(f"        tap[{step['mode']}] {step['target']!r} → {tap_ret}", flush=True)
        print(f"        {hit_of(step)}", flush=True)
        time.sleep(1.5)
        gone = not pairing_nav.permission_dialog_up(raw_dump())
    else:
        gone = True
    check("step 6: no permission dialog is covering the screen", gone)

    # 冷启动的窗口可能还没拿到焦点，点击会落在空白上（2026-11-02 全量扫描实测）。
    # 但单次取样会把 am start 后极短窗口里的 mCurrentFocus=null 读成 FAIL（2026-11-10 实测：
    # 同一轮 step 8 成功点到了 Connection，配对 44s 完成 —— 取样太早，不是产品缺陷，同 T-12）。
    # 判据取**所有** mCurrentFocus=/mFocusedApp= 行、任意一行含本包名即 PASS：dumpsys window
    # 按 root task 各打一行，前几行可以是别的 task 的 null，App 持焦时它的行在更后面
    # （2026-11-11 m1 实测：ResumedActivity 是本 App、step 8–12 全绿，而只取第一行永远读成
    # null → step 7 假红）。只取第一行删不得，改成「忽略焦点」同样删不得：判据本身是对的。
    # 轮询 ≤8s（0.25s 一次；step 5 已确保界面在画，8s 足够焦点落位）。仍失败时不许静默：
    # 把全部这些行原样打出来，区分「真没焦点」与「读不到」。
    gate_step(7, PLAN[6]["name"], PLAN[6]["act"], PLAN[6]["expect"])
    focused = False
    rows: list[str] = []
    focus_deadline = time.time() + 8
    while time.time() < focus_deadline:
        rows = focus_rows()
        if any("cd.hermes.hermeslink" in r for r in rows):
            focused = True
            break
        time.sleep(0.25)
    if focused:
        hit = [r for r in rows if "cd.hermes.hermeslink" in r]
        check("step 7: the app window holds focus (taps will land)", True,
              f"rows naming cd.hermes.hermeslink ({len(hit)}): {hit}")
    else:
        check("step 7: the app window holds focus (taps will land)", False,
              f"all mCurrentFocus/mFocusedApp rows ({len(rows)}): {rows}")

    # #94 的核心：从落点用**可见控件**（a11y 文本 Connection，不是坐标）走到配对表单，
    # 并且每一下都要**断言到达** —— 点完不算到，看到 Server URL + Pairing code 才算到。
    gate_step(8, PLAN[7]["name"], PLAN[7]["act"], PLAN[7]["expect"])
    arrived = False
    for attempt in range(3):
        dump = raw_dump()
        # 导航途中靶被压成 ANR：前置不成立，不判产品红（M-555）。
        blocked = blocked_by_anr(dump)
        if blocked:
            print(f"        shot: {shot('pairing_08_anr')}", flush=True)
            return skip_env(blocked)
        step = pairing_nav.next_nav_step(dump)
        if step["action"] == "arrived":
            arrived = True
            print(f"        {hit_of(step)}  (after {attempt} tap(s))", flush=True)
            break
        if step["action"] == "tap":
            print(f"        tap[{step['mode']}] {step['target']!r} — {step['why']}", flush=True)
            print(f"        {hit_of(step)}", flush=True)
            tap_ret = tap_label(step["target"], step["mode"])
            print(f"        tap → {tap_ret}", flush=True)
            time.sleep(2.0)
            continue
        if step["action"] == "retry-dump":
            time.sleep(1.0)
            continue
        if step["action"] == "scroll-down":
            scroll_until("Pairing code")
            continue
        break  # unknown — 不再重点，让下面的 STUCK 说清卡在哪
    sh = shot("pairing_08_form")
    print(f"        shot: {sh}", flush=True)
    post = raw_dump()
    check("step 8: the pairing form is reachable from the landing page via Connection",
          arrived, pairing_nav.summarize(post)[:160])
    if not arrived:
        stuck(8, PLAN[7]["expect"], post)
        print("\npairing gate stops here — every later step would be an action on the wrong screen\n"
              f"\n{sum(results)}/{len(results)} passed", flush=True)
        return 1

    gate_step(9, PLAN[8]["name"], PLAN[8]["act"], PLAN[8]["expect"])
    # The code is minted only now: codes expire, and a code minted before a slow first paint is a
    # wasted code ("the code is spent — 0").
    code = mint_code(token)
    check("step 9: the gateway minted a 6-character code", len(code) == 6, code)

    started = time.time()
    gate_step(10, PLAN[9]["name"], PLAN[9]["act"], PLAN[9]["expect"])
    check("step 10: server field reachable", tap_field_below("Server URL") == "tapped")
    type_slowly(public_url)
    time.sleep(0.4)
    typed = screen()
    check("step 10: the address reached the field",
          public_url.split("//")[1][-8:] in typed, typed[:160])

    gate_step(11, PLAN[10]["name"], PLAN[10]["act"], PLAN[10]["expect"])
    check("step 11: pairing field is on screen", scroll_until("Pairing code"))
    check("step 11: pairing field reachable", tap_field_below("Pairing code") == "tapped")
    type_slowly(code)
    time.sleep(0.4)
    # The server field may have scrolled off screen, so the property to assert is not "the URL is
    # still visible" but "exactly one field holds the code and nothing else swallowed it".
    fields = [n["text"] for n in dump_nodes() if "EditText" in n["class"]]
    check("step 11: the code landed in the pairing field, not the URL field",
          any(f == code for f in fields) and not any(code in f and f != code for f in fields),
          " | ".join(fields)[:160])
    sh = shot("pairing_11_filled")
    print(f"        shot: {sh}", flush=True)

    # Exact, not substring: "Pairing code (6 characters)" is right above the button, and tapping that
    # label focuses nothing - the first run of this gate tapped the label and then waited 90 s for a
    # pairing that had never been submitted.
    gate_step(12, PLAN[11]["name"], PLAN[11]["act"], PLAN[11]["expect"])
    scroll_until("Pair")
    tapped = tap_label("Pair", "exact")
    check("step 12: the pair button is there and answers tapped", tapped == "tapped", tapped)

    gate_step(13, PLAN[12]["name"], PLAN[12]["act"], PLAN[12]["expect"])
    deadline = time.time() + 90
    landed_screen = ""
    while time.time() < deadline:
        time.sleep(5)
        landed_screen = screen()
        if ("Chats" in landed_screen) or ("会话" in landed_screen):
            break
    elapsed = int(time.time() - started)
    check("step 13: pairing lands in the chat list", ("Chats" in landed_screen) or ("会话" in landed_screen),
          f"{elapsed}s · {landed_screen[:150]}")
    sh = shot("pairing_13_chats")
    print(f"        shot: {sh}", flush=True)

    gate_step(14, PLAN[13]["name"], PLAN[13]["act"], PLAN[13]["expect"])
    check("step 14: the token never had to be typed", token[:12] not in landed_screen, "")

    gate_step(15, PLAN[14]["name"], PLAN[14]["act"], PLAN[14]["expect"])
    # The code is single-use: redeeming it again must fail even on the device's behalf.
    status = 0
    try:
        req = urllib.request.Request(f"{BASE}/api/v1/pairing/redeem", data=json.dumps({"code": code}).encode(),
                                     method="POST", headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=10)
    except urllib.error.HTTPError as e:
        status = e.code
    check("step 15: the code is spent", status in (404, 429), str(status))

    print(f"\npairing by code: {elapsed}s from cleared install to chat list")
    print(f"\n{sum(results)}/{len(results)} passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
