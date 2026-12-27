#!/usr/bin/env python3
"""共享的设备侧 UI 助手（v0.3 门禁用）。

从 device_pairing 里长出来的一组坑，修在这里而不是每个脚本各修一遍：

* **按标签找输入框**：Compose 的 OutlinedTextField 里，标签（「Pairing code」）是浮在输入框上边框上
  的独立节点，点它不聚焦；点输入框本身的中点才聚焦（实测）。点标签会把后面输入的内容送进上一个
  还聚焦着的框——配对码曾经被输进 Server URL。
* **一条 adb 命令里不要带 `;` 和 `>`**：门禁脚本里的 `ssh host "adb shell uiautomator dump … ; cat …"`
  会被本机 shell 先拆开，`cat` 读的是本机路径，于是每次 dump 都是空。
* **判断「设备组在不在」要看行，不要只看组头**：组头（「已连接 N 台」）会先滚出屏幕，而下面的行
  还在，于是按组头判断会把整组跳过。
* **重新进入设置页要走别的 tab**：已经在设置页时再点一次设置 tab 不会产生新的组合，页面里的
  LaunchedEffect 不会重跑，列表一直是旧的。
"""

from __future__ import annotations

import time
from pathlib import Path

import devhost
import ui_dump
import ui_xml

HOST = devhost.HOST  # "" = 本机 adb；远端由 HERMESLINK_DEV_HOST 指定（见 devhost.py）
PKG = "cd.hermes.hermeslink"


def gw_dir() -> str:
    """The `gw` dir of the tree this gate was loaded from — never a hardcoded main checkout.

    The gate shell runs the body from the **tree under test** (`HL_RUN_ROOT`/`WT`); during a lane
    run that is the worktree, not `~/hermes_space/hermeslink`. A hardcoded main-repo path made the
    body import `hermeslink_gateway` from main while the code under test sat in the worktree, so the
    reading did not describe the tested tree (same class as a hardcoded host/serial/adb path).
    """
    return str(Path(__file__).resolve().parent.parent)


def ssh(cmd: str, timeout: int = 120) -> str:
    """设备侧命令；本机还是远端由 devhost 决定。"""
    return devhost.shell(cmd, timeout)


def adb(*args: str, timeout: int = 90) -> str:
    return ssh("export PATH=$HOME/android-sdk/platform-tools:$PATH; adb " + " ".join(args), timeout)


def ui(*args: str, timeout: int = 120) -> str:
    cmd = " ".join(f'"{a}"' if " " in a else a for a in args)
    return ssh(f'export PATH=$HOME/android-sdk/platform-tools:$PATH; cd /tmp && python3 emu_ui.py {cmd}',
               timeout).strip()


def launch_app(*extra: str, wait: float = 0.0) -> str:
    """启动 MainActivity，并把门禁界面语言固定成英文。

    门禁断言的是英文文案（`Server URL` / `Pair` / `Save & test`），而设备的用户语言可能是中文
    （实测 2026-11-08：中文模拟器上这些断言全部 NOT-FOUND，界面本身是好的）。`hl_locale` 是
    App 侧的门禁专用覆盖（MainActivity.applyGateLocale），不碰用户自己的语言设置；所以凡是
    门禁启动/重启 App 都走这里，不要各自拼裸 `am start`。要人工看中文界面就自己起，别用本函数。
    """
    args = ["shell", "am", "start", "-n", f"{PKG}/.MainActivity",
            "--es", "hl_locale", "en"]
    args.extend(extra)
    out = adb(*args)
    if wait:
        time.sleep(wait)
    return out


def shot(name: str) -> str:
    """截一张屏到设备宿主的 /tmp/gate_shots/，返回路径（真机每步留证据用）。"""
    devhost.run("adb shell 'mkdir -p /tmp/gate_shots'", timeout=30)  # 某些 ROM 的 shell 没有 mkdir，失败不拦
    remote = f"/tmp/gate_shots/{name}.png"
    devhost.run(f"adb exec-out screencap -p > {remote}", 90)
    return remote


def screen() -> str:
    """On-screen text, visual order. Falls back to the multi-strategy reader when emu_ui reads nothing.

    `emu_ui.py dump` uses one transport (write `/sdcard/ui.xml`, `adb shell cat`); on a ROM where that
    is unreadable (ZTE A2023P, story A-293) it answered with nothing, and an empty `screen()` read as
    "the screen is empty" in every assertion. Only when it returns empty do we re-read here, so the
    common path (and its visual y-order) is unchanged.
    """
    text = " | ".join(t for t in ui("dump").splitlines() if t.strip())
    if text:
        return text
    rows = [(n["box"][1], n["box"][0], ui_xml.fold_fullwidth(n["text"]))
            for n in ui_dump.read_nodes() if n["text"]]
    return " | ".join(t for _, _, t in sorted(rows))


def dump_nodes() -> list[dict]:
    """One uiautomator dump, parsed: text, class and bounds for every node.

    Reading is delegated to `ui_dump.read_nodes`, which tries several transports (exec-out
    /dev/tty, file + exec-out cat, --compressed) because a single ROM broke the only old
    transport (ZTE A2023P / Android 13, story A-293: `<no parseable dump>`).

    Retried: while a Compose screen animates (or the IME slides) uiautomator answers "could not get
    idle state" and writes nothing. An empty dump used to read as "this widget is not on screen" and
    sent callers down wrong branches (measured 2026-10-26: a pairing gate pressed a blind BACK and
    closed the app).
    """
    return ui_dump.read_nodes()


def screen_size() -> tuple[int, int]:
    raw = adb("shell", "wm", "size")
    for token in reversed(raw.split()):
        if "x" in token and token.replace("x", "").isdigit():
            w, h = token.split("x")
            return int(w), int(h)
    return 1080, 2400


def swipe(x1: int, y1: int, x2: int, y2: int, ms: int = 300) -> None:
    adb("shell", "input", "swipe", str(x1), str(y1), str(x2), str(y2), str(ms))
    time.sleep(0.5)


def long_press(x: int, y: int, ms: int = 1000) -> None:
    """Long-press at (x, y) — the gesture the bubble menu / link preview actually opens on.

    A zero-distance `input swipe` (start == end) is treated as a **tap** on this emulator
    regardless of the duration (measured independently by device_bubble_menu.py and
    device_links.py: the menu never appeared, the link under the finger opened instead). A 1px
    wiggle makes `input swipe` a real long-press, so every gate that needs one shares this form
    instead of re-measuring it (or re-introducing the broken one).
    """
    adb("shell", "input", "swipe", str(x), str(y), str(x + 1), str(y + 1), str(ms))
    time.sleep(1.1)


def reset_window_override() -> None:
    """Clear any `wm size`/`wm density` override before a phone-layout gate measures.

    `device_adaptive` / `device_decision_panel` / `device_pad_three_column` set a **global**
    window override (700×1400 @160dpi etc.) to exercise the pad tiers and reset it in `finally`.
    A gate killed mid-run (SIGKILL, OOM, a sweep aborted) skips that `finally`, so the override
    survives into the *next* run and every later phone-layout gate then reads a two-pane window:
    measured on gavin@m1 — `device_reply` "chat opens" never opened a chat while
    `wm size` read `Override size: 700x1400` / `Override density: 160`. Resetting is idempotent
    (a no-op when there is no override) and restores the layout those gates document themselves.
    """
    adb("shell", "wm", "size", "reset")
    adb("shell", "wm", "density", "reset")


def scroll_down(times: int = 1) -> None:
    """Scroll the page down. Starts ABOVE the IME when it is up.

    A swipe that begins at 78% starts on the soft keyboard, which consumes it — measured: the page
    did not move at all while the keyboard was up, so every "scroll until the field appears" loop
    timed out with the field sitting just below the keyboard.
    """
    w, h = screen_size()
    top = 0.42 if ime_shown() else 0.78
    for _ in range(times):
        swipe(w // 2, int(h * top), w // 2, int(h * (top - 0.25 if top < 0.5 else 0.46)), 260)


def scroll_top() -> None:
    w, h = screen_size()
    for _ in range(8):
        swipe(w // 2, int(h * 0.32), w // 2, int(h * 0.80), 200)


def type_slowly(text: str, chunk: int = 10) -> None:
    for i in range(0, len(text), chunk):
        adb("shell", "input", "text", text[i:i + chunk])
        time.sleep(0.35)


def tap_field_below(label: str) -> str:
    """Tap the input field a label belongs to (see the module docstring)."""
    nodes = dump_nodes()
    labels = [n for n in nodes if n["text"] == label or label.lower() in n["text"].lower()]
    edits = [n for n in nodes if "EditText" in n["class"]]
    if not labels or not edits:
        return "NOT-FOUND"
    label_y = (labels[0]["box"][1] + labels[0]["box"][3]) // 2
    owner = [n for n in edits if n["box"][1] <= label_y <= n["box"][3]]
    if not owner:
        return "NOT-FOUND"
    x1, y1, x2, y2 = owner[0]["box"]
    adb("shell", "input", "tap", str((x1 + x2) // 2), str((y1 + y2) // 2))
    time.sleep(0.8)
    return "tapped"


def focus_field(label: str, wait_ime: float = 3.0) -> str:
    """Tap a field AND wait for the IME before typing.

    Measured 2026-10-26: the first `input text` chunk after a tap is dropped while the IME is still
    attaching — the server URL ended up as "tt.example.com" (the leading "https:" eaten), and the
    form then saved an address the app could not dial.
    """
    if tap_field_below(label) != "tapped":
        return "NOT-FOUND"
    deadline = time.time() + wait_ime
    while time.time() < deadline and not ime_shown():
        time.sleep(0.2)
    time.sleep(0.4)
    return "tapped"


def clear_field(label: str) -> str:
    """Empty a field before typing into it.

    `input text` appends at the caret, so a value left over from an earlier run silently becomes a
    prefix of the new one ("ttp.example.comhttps://gateway.example.com", measured 2026-10-26) and the
    form saves an address nobody typed.
    """
    if focus_field(label) != "tapped":
        return "NOT-FOUND"
    nodes = dump_nodes()
    labels = [n for n in nodes if label.lower() in n["text"].lower()]
    edits = [n for n in nodes if "EditText" in n["class"]]
    owner = []
    if labels and edits:
        ly = (labels[0]["box"][1] + labels[0]["box"][3]) // 2
        owner = [n for n in edits if n["box"][1] <= ly <= n["box"][3]]
    current = owner[0]["text"] if owner else ""
    adb("shell", "input", "keyevent", "123")  # caret to end
    for _ in range(len(current) + 4):
        adb("shell", "input", "keyevent", "67")  # DEL
    return "cleared"


def ime_shown() -> bool:
    """Is the soft keyboard up? A bare BACK with it down closes the app."""
    return "mInputShown=true" in adb("shell", "dumpsys input_method")


def scroll_until(label: str, max_swipes: int = 6) -> bool:
    """Bring [label] into the dump (the page is taller than the screen).

    No BACK is sent here any more. `dumpsys input_method` keeps reporting mInputShown=true on this
    emulator even after BACK dismissed the IME, so "hide the keyboard first" turned into repeated
    BACKs and repeated BACKs close the app (measured: the gate drove the launcher). Scrolling above
    the IME is what actually works.
    """
    for _ in range(max_swipes + 1):
        if any(label.lower() in n["text"].lower() for n in dump_nodes()):
            return True
        scroll_down(1)
    return False


def open_pairing_form(attempts: int = 2, interval: float = 2.0) -> bool:
    """Settings list → pairing form, through the `Connection` row (text, not hardcoded bounds).

    After a `pm clear` the app lands on the settings list; the pairing form (`Server URL` /
    `Direct address (optional)` / `Pair` / `Save & test`) is one hop away behind `Connection`
    (measured 2026-11-08: the a11y tree is `Settings / Connection / 未配置 / Appearance / …`, and
    the `Connection` row measured `[88,445][799,493]` on this emulator — a reading, not a contract,
    so the node is found by its a11y text and tapped by its centre, never by those bounds).

    A single tap can be swallowed by a cold start (the window may not have focus yet, or the
    notification-permission dialog appears late and eats the click). So: if `Server URL` is not on
    screen, tap `Connection`, wait `interval`, and re-check — at most `attempts` taps.
    """
    def has_server_url() -> bool:
        return any("server url" in n["text"].lower() for n in dump_nodes())

    # 行文本随界面语言变化（实测：英文 `Connection`、中文 `连接` —— 同一次 sweep 里两种都出现过）。
    # 只认一种会表现成「点了没反应」，其实是根本没找到那个节点。
    labels = ("Connection", "连接")
    for _ in range(attempts):
        if has_server_url():
            return True
        tapped = False
        for label in labels:
            if ui("tap", label) == "tapped":
                tapped = True
                break
        if not tapped:
            for label in labels:
                if ui("tap-contains", label) == "tapped":
                    break
        time.sleep(interval)
    return has_server_url()


def unlock_engineering() -> bool:
    """Reveal the hidden engineering section: 7 taps within 3 s on the version line.

    The diagnostics rows live inside it, and the flag is per-install (`store.engMode`), so any gate
    that runs after a `pm clear` has to unlock it itself — otherwise "Send diagnostics" simply is not
    in the tree and the gate blames the button (measured 2026-10-26: cold-start 2/7 and
    diagnostics_snapshot 3/14 right after device_first_run wiped the app).

    判据是"能不能看到 Send diagnostics"而不是"有没有 engineering mode 那行字"（2026-11-02）：
      * 那行字在列表里靠下，没滚到就看不见 → 门禁以为没开 → 又点 7 下 → 把**已经开着的**关掉；
      * About 行的版本文字现在只有 "0.7.x"（不再是 "HermesLink … build N"），旧匹配找不到目标。
    所以：先滚到底找一遍（可能本来就开着）→ 找不到再点版本行 → 再滚一遍找。
    """
    def find_send_diagnostics() -> bool:
        for _ in range(6):
            if any("send diagnostics" in n["text"].lower() for n in dump_nodes()):
                return True
            if any("engineering mode" in n["text"].lower() for n in dump_nodes()):
                # 工程区可见也只说明开关开着；继续滚，行可能还在更下面。
                pass
            scroll_down(1)
        return False

    if find_send_diagnostics():
        return True
    # 回到顶部再点版本行：解锁手势要求 3 秒内 7 下。
    scroll_top()
    nodes = dump_nodes()
    versions = [n for n in nodes if n["text"].startswith("HermesLink ") and "build" in n["text"]]
    if not versions:
        versions = [n for n in nodes
                    if n["text"] and n["text"][0].isdigit() and n["text"].count(".") == 2
                    and len(n["text"]) <= 16]
    if not versions:
        return False
    x1, y1, x2, y2 = versions[0]["box"]
    cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
    for _ in range(7):
        adb("shell", "input", "tap", str(cx), str(cy))
        time.sleep(0.15)
    time.sleep(1.0)
    return find_send_diagnostics()


def dismiss_system_dialogs() -> None:
    for _ in range(3):
        text = screen()
        if "Allow" in text and ("notifications" in text or "通知" in text):
            ui("tap-contains", "Allow")
            time.sleep(1.5)
            continue
        break


def ensure_contact_known(profile: str, timeout: float = 40.0) -> bool:
    """等 App 真的"认识"这个探针联系人（出现在会话列表里），再发下一步。

    为什么需要：通知类门禁造完节点就立刻给 App 发消息，而 App 的联系人列表要等一轮刷新
    （约 15s）。联系人还没进列表时消息照样入库、但**不会弹通知** —— 门禁于是判"通知没发"
    （实测 2026-11-02：`device_notification_quiet` / `device_remote_input` 连红两次，
    而手工验证"先让 App 认识它，再发"时 dumpsys 里 title/text 都在）。
    """
    end = time.time() + timeout
    while time.time() < end:
        if profile in screen():
            return True
        ui("desc", "Refresh")
        time.sleep(2.5)
    return profile in screen()


def open_chat(profile: str, refresh: bool = True, wait: float = 3.0) -> bool:
    """从会话列表进入某个会话。返回是否点中了那一行。

    为什么不能用 `tap(profile)` 精确匹配：列表标题是 **"node · profile"** 拼出来的
    （"hs-node-123 · hs-123"），精确匹配永远 NOT-FOUND；门禁随后一路"没看到横幅/label"
    把产品判红（实测 2026-11-02：device_handoff_stop_first、device_image_failed、device_links
    都是这么红的，产品其实没问题）。所以：先滚到那一行真的在屏幕上，再按 contains 点。
    """
    if profile not in screen():
        if refresh:
            ui("desc", "Refresh")
            time.sleep(3.0)
        if profile not in screen():
            scroll_until(profile, max_swipes=6)
    if profile not in screen():
        return False
    hit = ui("tap-contains", profile)
    if hit != "tapped":
        hit = ui("tap", profile)
    time.sleep(wait)
    return hit == "tapped"


def open_tab(label_en: str, label_zh: str = "") -> None:
    """Tap a bottom-tab, always entering through another tab (see the module docstring)."""
    text = screen()
    if (label_en in text) or (label_zh and label_zh in text):
        # already on this tab: leave and come back, so the page re-composes
        if "Chats" in text or "会话" in text:
            ui("tap-contains", "Chats" if "Chats" in text else "会话")
            time.sleep(1.2)
        else:
            ui("tap-contains", "Terminal" if "Terminal" in text else "终端")
            time.sleep(1.2)
    # Exact tap: a contains-tap can land on a sentence that merely mentions the tab name.
    tapped = ui("tap", label_en)
    if tapped != "tapped":
        ui("tap", label_zh or label_en)
    time.sleep(2.2)


def wait_notification(marker: str, timeout: float = 30.0, poll: float = 1.5) -> bool:
    """等通知服务真的列出含 [marker] 的记录。

    为什么要等而不是 `sleep(4)`：全量扫描时模拟器是热的，通知从帧到达、到 App 组装、到
    NotificationService 接受，实测会超过 4 秒（2026-11-02 全量扫描里 `device_remote_input`
    0/4、`device_notification_quiet` 5/6，单跑却全绿 —— 同一份代码，差别只在机器忙不忙）。
    读的是 `dumpsys notification`，不是通知栏：栏是渲染面，动作按钮要行展开才存在。
    """
    end = time.time() + timeout
    while time.time() < end:
        if marker in adb("shell", "dumpsys", "notification", "--noredact"):
            return True
        time.sleep(poll)
    return False


def focus_rows() -> list[str]:
    """`dumpsys window` 里**所有** `mCurrentFocus=` / `mFocusedApp=` 行（原样，已 strip）。

    `dumpsys window` 按 root task 各打一行，块顺序不是 z 序，且**前几行可以是别的 task 的
    null** —— 只取第一行会把「App 正持有焦点」永远读成 null（2026-11-11 m1 实测：
    ResumedActivity 是本 App、step 8–12 全绿，而 `dumpsys window` 的前两行是
    `mCurrentFocus=null` / `mFocusedApp=null`，App 那行在第三行）。判焦点必须看全这些行。
    """
    out = adb("shell", "dumpsys", "window")
    return [ln.strip() for ln in out.splitlines()
            if "mCurrentFocus=" in ln or "mFocusedApp=" in ln]


def focused_window() -> str:
    """当前真正拿到焦点的窗口（显示级）。

    从**所有** `mCurrentFocus=` / `mFocusedApp=` 行里返回第一个**非 null** 的行：null 行是
    别的 root task 的占位，真正持焦的窗口只可能出现在非 null 行里。全为 null（或读不到）
    返回空串。

    历史两次假红都出自「取第一行」：2026-11-03 块顺序不是 z 序，让 device_links 前两格假红
    （浏览器其实已打开）；2026-11-11 前几行是别的 task 的 null，让 device_pairing step 7
    假红（App 其实正持有焦点）。
    """
    for row in focus_rows():
        rhs = row.split("=", 1)[-1].strip()
        if not rhs.lower().startswith("null"):
            return row
    return ""


def wait_no_notification(marker: str, timeout: float = 15.0, poll: float = 1.5) -> bool:
    """等通知真的消失（回复后自动撤销、或静音期间本就没发）。

    撤销是异步的：ReplyReceiver 收完广播、写库、再 cancel，机器忙时能拖到十几秒。
    断言"该没了"的时候必须给同样的耐心，否则红的是时序不是产品。
    """
    end = time.time() + timeout
    while time.time() < end:
        if marker not in adb("shell", "dumpsys", "notification", "--noredact"):
            return True
        time.sleep(poll)
    return False


# App 链路副标题「connecting/retrying」这两个词只要有一个在场，就说明还没连上被测网关。
# 与 device_gw_restart 的 NOT_LINKED_MARKERS 同口径（同一件事不要两套词表）。
LINK_DOWN_MARKERS = ("connecting", "retrying", "正在连接", "重试")


def screen_ready(timeout: float = 20.0, poll: float = 1.5) -> str:
    """读屏，空 dump 先重试再返回。

    机器忙（软件渲染 + 同宿主并发设备门禁）时 uiautomator 会答 "could not get idle state"、或被
    OOM 收掉，`screen()` 返回空串；旧写法把这次空读当成「屏幕上什么都没有」去断言
    （实测 20261211-130924-c39e：`device_withdraw_image` 读数 `screen=[]`）。先重试，只有**持续**
    为空才算真的空。
    """
    end = time.time() + timeout
    while True:
        text = screen()
        if text.strip() or time.time() >= end:
            return text
        time.sleep(poll)


def app_linked(timeout: float = 60.0, poll: float = 2.0) -> str:
    """等 App 与网关**真正握手成功**（前置，不是断言）；命中返回证明行，超时返回 ''。

    只认设备日志里的握手完成行 `linked (hello.ack)`：拨号阶段也会打 `dialing …` / `endpoint …`
    （网关不可达时照样打），拿它们当“已连上”会把**环境**（未配对 / staging 链接抖动）读成产品红。
    与 device_notification 的同名前置同一口径 —— 它长期用一份私有实现，设备夹具层这里补上共享版，
    让后来者不必各写一份、也不会漏掉这道守卫。
    """
    deadline = time.time() + timeout
    while True:
        logs = adb("logcat", "-d", "-s", "HermesLink:V", timeout=45)
        if "linked (hello.ack)" in (logs or ""):
            return "linked (hello.ack)"
        if time.time() >= deadline:
            return ""
        time.sleep(poll)


def wait_linked(timeout: float = 100.0, poll: float = 3.0) -> bool:
    """等 App 的链路起来，再做「消息必须真的到达」的断言。

    为什么：夹具通过网关推的消息（`/node` 的 message/stream）只有在 App 的 socket 已 link 时才会
    下发；在副标题还写着 `Tunnel · connecting` 的时候读会话/推送，消息进了库但 App 没取到，断言就
    红得像产品缺陷（实测 20261211-130924-c39e：`device_unread_pill` 读到
    `['HermesLink', 'Tunnel · connecting', …]` 计不到未读）。有界：始终连不上则返回 False，由调用点
    自己的断言决定判决（本函数只是**给链路时间**，不替调用点下结论）。
    """
    end = time.time() + timeout
    while True:
        text = screen_ready(timeout=10.0)
        if text.strip() and not any(m in text for m in LINK_DOWN_MARKERS):
            return True
        if time.time() >= end:
            return False
        time.sleep(poll)
