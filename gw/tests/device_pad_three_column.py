#!/usr/bin/env python3
"""Device gate (A-419): Pad 默认态就是三栏，且判据覆盖**真实宽度**（不只最宽那一档）。

owner 2026-11-25 报 0.7.97「Pad 三栏没过」：他在设备上看到的仍是两栏，而旧判据一直绿。根因（读代码）：
  * `ChatScreen.kt` 里 `decisionsOpen` **默认 false** —— 面板列只在用户先拉出把手后才存在，所以默认
    态永远两栏；`DevicePadThreeColumn` 旧判据又把窗口强制成 1400×1000 并**在同一次里点开面板**，
    只覆盖了「最宽 + 已展开」，覆盖不到默认态，也覆盖不到真机宽度。
修法（A-419）：pad 上满足三栏条件进会话时面板默认 docked 成第三列；用户主动折叠按会话持久化
（`DecisionPanelPrefs`）。不足三栏时保留覆盖式 + 可见的右缘把手（降级可见）。

本门禁按 story 完成定义在**三档真实宽度**下断言**默认态**（不点任何把手）：
  ① 1280×800 @160   → screenWidthDp 1280，pane 840 ≥ 680 → 默认三栏；
  ② 1080×2340 @440  → screenWidthDp 392（竖屏手机，compact，一栏）→ 面板只做覆盖，把手可见；
  ③ 800×1280 @160   → screenWidthDp 800，pane 400 < 680 → 两栏 + 驱动覆盖式，把手可见。
每档打印 screenWidthDp / pane 宽 / 三列宽 / 判定，读数能区分「读不到树」与「真缺栏」。
判据不改宽：三栏档要求面板宽≈320dp 且 list|chat|panel 水平不相交；不足档要求**没有**第三列
且**有**可见入口。反向：把默认改回 collapsed，三栏档读出 list|chat 两列 → 红。

前置：靶上 App 必须已配对并连上网关。未配对时（重装 / 冷启动后屏上是设置页「未配置」）会话列表、
聊天列、面板把手一个都画不出来，逐档断言必然全红 —— 这是**夹具/环境未就绪**，记 SKIP(77) 不判产品红
（M-471；与 device_notification / device_load_older / device_handoff_* 同口径）。判据本身的断言
（默认态列数、列宽、相交、把手）一字未改。

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_pad_three_column.py
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
import time

import aiohttp

import devhost
import ui_dump

BASE = devhost.gw_base()
PKG = "cd.hermes.hermeslink"
RUN = str(int(time.time()))
NODE = f"pc-node-{RUN}"
PROFILE = f"pc-{RUN}"
SEEDS = 16
PANEL_WIDTH_DP = 320
PANEL_TOL = 40
DOCK_MIN_CHAT_DP = 360
DOCK_THRESHOLD_DP = PANEL_WIDTH_DP + DOCK_MIN_CHAT_DP  # 680
PAD_MIN_DP = 600
RAIL_DP = 80  # NavigationRail width in the two-pane host

# (label, width_px, height_px, density_dpi). Density 160 → px == dp, so bounds read as dp.
TIERS = [
    ("pad-1280x800@160", 1280, 800, 160),
    ("phone-1080x2340@440", 1080, 2340, 440),
    ("pad-800x1280@160", 800, 1280, 160),
]

results: list[bool] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f" — {detail}" if detail else ""), flush=True)


def adb(*args: str, timeout: int = 90) -> str:
    return devhost.shell("export PATH=$HOME/android-sdk/platform-tools:$PATH; adb " + " ".join(args), timeout)


def ui(*args: str, timeout: int = 120) -> str:
    cmd = " ".join(f'"{a}"' if " " in a else a for a in args)
    return devhost.shell(
        f'export PATH=$HOME/android-sdk/platform-tools:$PATH; cd /tmp && python3 emu_ui.py {cmd}', timeout
    ).strip()


class _Node:
    __slots__ = ("cls", "text", "desc", "x1", "y1", "x2", "y2", "clickable", "scrollable")

    def __init__(self, a: dict) -> None:
        self.cls = a.get("class", "")
        self.text = a.get("text", "")
        self.desc = a.get("content-desc", "")
        self.clickable = a.get("clickable") == "true"
        self.scrollable = a.get("scrollable") == "true"
        m = re.match(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]", a.get("bounds", ""))
        self.x1, self.y1, self.x2, self.y2 = (int(v) for v in m.groups()) if m else (0, 0, 0, 0)

    @property
    def w(self) -> int:
        return self.x2 - self.x1


# The last a11y read (strategy + node count), so a zero measurement can name WHY it was zero
# ("could not read the tree" vs "the tree was read and the columns really are 0").
_LAST_DUMP: list = []


def dump_xml() -> str:
    """Raw a11y XML of the current window, via the shared multi-strategy reader.

    A-390 second pass: this used to be `adb("shell", "rm …; uiautomator dump …; cat …")`. As
    `adb(*args)` arguments the `;`/`>` are handed to the HOST shell, which splits them — `cat` ran on
    the host and every dump came back empty (device_ui.py's first bullet documents exactly this trap,
    and ui_dump exists for it). `device_nodes()` was therefore always [] and the gate reported
    `list=0 chat=0 panel=0` no matter what the product rendered. Read through ui_dump (exec-out-tty /
    file+cat / --compressed) instead.
    """
    res = ui_dump.read()
    _LAST_DUMP.clear()
    _LAST_DUMP.append(res)
    return res.xml


def dump_note() -> str:
    """One-line reading of the last a11y read: which strategy won, or every strategy that failed."""
    return _LAST_DUMP[-1].explain() if _LAST_DUMP else "no dump read yet"


def device_nodes() -> list[_Node]:
    """Every node belonging to this app, with a BOUNDED retry on a transient unreadable tree.

    `ui_dump.read()` (its own 2-attempt, 3-strategy loop) intermittently hands back no XML at all —
    the `exec-out-tty`/`file-cat`/`--compressed` uiautomator dumps all fail at once, then succeed
    moments later (measured on mini2-avd 2026-12-14: a tier read `no-xml` on all six strategies and
    the very next read of the same screen returned 274 nodes). That window is longer than ui_dump's
    own budget, so a single read here reported `nodes=0` and turned every downstream tier cell red
    ("no composer on screen") — a reading flake, not a product result. Re-read while the tree has no
    app nodes (a genuinely empty/absent screen still ends at [] and stays red). Assertions are
    unchanged; only the read is repeated.
    """
    out: list[_Node] = []
    for attempt in range(4):
        xml = dump_xml()
        out = []
        for tag in re.findall(r"<node\b[^>]*>", xml):
            attrs = dict(re.findall(r'([\w-]+)="([^"]*)"', tag))
            if attrs.get("package") != PKG:
                continue
            out.append(_Node(attrs))
        if out or attempt == 3:
            return out
        time.sleep(1.0)
    return out


def composer(ns: list[_Node]) -> _Node | None:
    return next((n for n in ns if n.cls.endswith("EditText")), None)


def chat_column(ns: list[_Node], edit: _Node) -> _Node | None:
    """The chat column directly above the composer (scrollable preferred, container as fallback)."""
    best_scroll = best_any = None
    for n in ns:
        if n.y2 > edit.y1 or n.x1 > edit.x2 or n.x2 < edit.x1:
            continue
        if n.scrollable and (best_scroll is None or n.y2 > best_scroll.y2):
            best_scroll = n
        if (n.x1 <= edit.x1 and n.x2 >= edit.x2 and (best_any is None or n.y2 > best_any.y2)):
            best_any = n
    return best_scroll or best_any


def left_list_column(ns: list[_Node], chat: _Node) -> _Node | None:
    """The contacts list: the widest scrollable entirely left of the chat column."""
    cands = [n for n in ns if n.scrollable and n.w > 0 and n.x2 <= chat.x1]
    return max(cands, key=lambda n: n.w) if cands else None


def panel_header(ns: list[_Node]) -> bool:
    """The panel's own title (or its close button) is on screen — i.e. the panel is OPEN.

    Deliberately independent of the composer: a cover panel that fills the chat pane occludes the
    message field, so the a11y tree drops the `EditText`; tying "is the panel open" to "is there a
    composer" then read a genuinely open cover as "panel closed" (measured on mini2-avd
    2026-12-14: pad-800x1280@160 cover → `header=False` while `决策面板` was a node).
    """
    return any(n.text == "决策面板" or n.text == "Decisions" or n.desc == "关闭决策面板"
               or n.desc == "Close decision panel" for n in ns)


def panel_column(ns: list[_Node], chat: _Node) -> tuple[int, int, bool]:
    """(panel width px, panel x1 px, header present) — the node group right of the chat column.

    Only a panel that gives up room beside the chat (x1 ≥ chat.x2) is a third column; the cover form
    is handled by [three_column] (the chat column is then hidden/occluded, so no side-by-side column
    exists). `header` is the panel's own title, computed INDEPENDENTLY of `right` (see [panel_header]).
    """
    header = panel_header(ns)
    right = [n for n in ns if n.w > 0 and n.x1 >= chat.x2]
    if not right:
        return 0, 0, header
    x1 = min(n.x1 for n in right)
    x2 = max(n.x2 for n in right)
    return x2 - x1, x1, header


def handle_present(ns: list[_Node]) -> bool:
    """The collapsed-panel edge handle — the visible entry when the pane cannot hold three columns."""
    return any(n.desc == "打开决策面板" for n in ns)


def current_window() -> tuple[int, int] | None:
    hits = re.findall(r"(\d+)x(\d+)", adb("shell", "wm", "size"))
    return (int(hits[-1][0]), int(hits[-1][1])) if hits else None


def current_density() -> int | None:
    raw = adb("shell", "wm", "density")
    hits = re.findall(r"Override density: (\d+)", raw) or re.findall(r"(\d+)", raw)
    return int(hits[-1]) if hits else None


def set_window(w: int, h: int, density: int) -> None:
    adb("shell", "wm", "size", f"{w}x{h}")
    adb("shell", "wm", "density", str(density))
    time.sleep(1.5)


def reset_window() -> None:
    adb("shell", "wm", "size", "reset")
    adb("shell", "wm", "density", "reset")
    time.sleep(1.5)


def ensure_window(w: int, h: int, density: int) -> tuple[int, int] | None:
    """Apply the tier override and return the settled size, re-reading until BOTH read back.

    `wm size` / `wm density` overrides do not always land by the time the setter returns (measured
    on mini2-avd 2026-12-14, M-1002 round 2: a tier set density 160 but `wm density` kept reading
    440, so the tier ran at the phone density and its cells went red — a fixture-readback flake, not
    a product result). The old body set once and returned `current_window()` (size only), so an
    unsettled density sailed past the size-only precondition. Re-read both and re-issue while either
    is unsettled — the same bounded-retry idiom as [device_nodes]. Assertions/thresholds unchanged.
    """
    for _ in range(5):
        if current_window() == (w, h) and current_density() == density:
            break
        set_window(w, h, density)
    return current_window()


# --- the product rule the gate asserts, restated from Layout.kt + DecisionPanelMath.kt -----------
def expected_list_dp(screen_dp: int) -> int:
    if screen_dp < PAD_MIN_DP:
        return 0
    return min(max(screen_dp * 38 // 100, 320), 360)


def expected_pane_dp(screen_dp: int) -> int:
    return screen_dp - (RAIL_DP if screen_dp >= PAD_MIN_DP else 0) - expected_list_dp(screen_dp)


def expected_three_column(screen_dp: int) -> bool:
    return screen_dp >= PAD_MIN_DP and expected_pane_dp(screen_dp) >= DOCK_THRESHOLD_DP


async def seed(node_tok: str) -> None:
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
        for i in range(SEEDS):
            await ws.send_str(json.dumps({
                "op": "message", "target": {"profile": PROFILE},
                "msg_id": f"pc-{RUN}-{i}", "text": f"pad column seed {RUN} #{i}",
            }))
            await asyncio.sleep(0.15)
        await ws.close()


def tap_list_row() -> bool:
    """Tap the seeded contact row in the left list (leftmost match so a pane header cannot win)."""
    hits = [n for n in device_nodes() if PROFILE in n.text or PROFILE in n.desc]
    if not hits:
        return False
    n = min(hits, key=lambda x: x.x1)
    adb("shell", "input", "tap", str((n.x1 + n.x2) // 2), str((n.y1 + n.y2) // 2))
    return True


def seeded_pane_open(ns: list[_Node]) -> bool:
    """Is the seeded conversation itself the pane on screen — composer + one of its seed messages?

    The success signal is unchanged (composer on screen AND a `pad column seed {RUN}` message),
    only now it is read directly off the tree as well as after a tap (see [open_seeded_pane]).
    """
    return composer(ns) is not None and any(n.text.startswith(f"pad column seed {RUN}") for n in ns)


def open_seeded_pane() -> bool:
    """Restart the app and open the seeded conversation (two-pane row on pad, route on phone).

    A cold start is NOT guaranteed to land on the conversation list: Android may restore the
    previous route / instance state, so the app can come up already INSIDE the last-opened chat —
    which, mid-gate, is the seeded one. `tap_list_row()` finds no list row then, and the old body
    only accepted an open reached THROUGH a tap, so the tier failed even though the right chat was
    on screen (measured mini2-avd 2026-12-14: ~2/10 cold starts restore the chat; run
    20261214-201443-ad00 red = `profile=pc-…` on this tier). Recognise the restored seeded chat
    before tapping; the assertion downstream is the same (composer + seed message), it just no
    longer requires a tap for a state that is already true. Assertions/thresholds unchanged.
    """
    adb("shell", "am", "force-stop", PKG)
    time.sleep(1.0)
    adb("shell", "am", "start", "-n", f"{PKG}/.MainActivity", "--es", "hl_locale", "en")
    time.sleep(7.0)
    for attempt in range(10):
        if attempt:
            ui("desc", "Refresh")
            time.sleep(4.0)
        if seeded_pane_open(device_nodes()):
            return True
        if tap_list_row():
            deadline = time.time() + 6.0
            while time.time() < deadline:
                if seeded_pane_open(device_nodes()):
                    return True
                time.sleep(1.0)
    return False


def panel_title(ns: list[_Node]) -> bool:
    """The decision panel's own title is on screen — i.e. the panel is OPEN (see [panel_header])."""
    return any(n.text in ("决策面板", "Decisions") for n in ns)


def wait_panel(open_: bool, deadline_s: float = 6.0) -> bool:
    """Poll the panel title until it matches `open_` (bounded), then return; False on timeout.

    The cover-form helpers used to read the title ONCE right after a tap (open_panel: at 1.8 s,
    close_panel: at 1.5 s) and give up otherwise. On this target the panel render lands at
    ~2.4–3.7 s (measured mini2-avd 2026-12-14: `title after 2.4–3.7s` on 8/10 taps), so a single
    read missed it — and then the loop could never re-tap (the cover handle is gone once the panel
    is open), so the tier read "the panel can still be opened … did not open the panel" while the
    panel was in fact open (runs 20261214-203717-6b52 / 20261214-204149-8e08 / 20261214-205651-6f9f).
    Poll instead — the success condition is unchanged (title present / absent).
    """
    deadline = time.time() + deadline_s
    while True:
        if panel_title(device_nodes()) == open_:
            return True
        if time.time() >= deadline:
            return False
        time.sleep(1.0)


def open_panel() -> bool:
    for _ in range(6):
        if ui("desc", "打开决策面板") == "tapped" or ui("desc", "Open decision panel") == "tapped":
            if wait_panel(True):
                return True
        time.sleep(1.0)
    return False


def close_panel() -> bool:
    for _ in range(6):
        if ui("desc", "关闭决策面板") == "tapped" or ui("desc", "Close decision panel") == "tapped":
            if wait_panel(False):
                return True
        time.sleep(1.0)
    return False


def measure(ns: list[_Node]) -> dict:
    """One default-state reading of the current screen."""
    edit = composer(ns)
    chat = chat_column(ns, edit) if edit else None
    lst = left_list_column(ns, chat) if chat else None
    if chat:
        pwidth, px1, _ = panel_column(ns, chat)
    else:
        # No chat column to sit beside (cover panel occludes the composer / the pane is a route): the
        # panel, if open, is an OVERLAY, so it has no "beside the chat" width. Keep `header`
        # independent of this so an open cover is still detected (see [panel_header]).
        pwidth, px1 = 0, 0
    return {
        "edit": edit, "chat": chat, "lst": lst,
        "panel_w": pwidth, "panel_x1": px1, "header": panel_header(ns),
        "handle": handle_present(ns), "nodes": len(ns),
    }


def three_column(m: dict) -> bool:
    """Is the measured screen a genuine list | chat | panel THREE-column layout?

    The one definition of "three columns" the gate uses everywhere (default-state check, wide tier,
    and the cover-form negation): the conversation list is a visible column to the left of a visible
    chat column, and the panel is a further column beside the chat that is NOT covering it. A cover
    panel fails this: it overlays the chat, so either the list (phone) or the composer (narrow pad)
    is gone — the panel is not a side-by-side column. This is measured, not assumed from the pane
    rule, so a product that docks where it should cover still reads `three_column` and goes red.
    """
    return (
        m["lst"] is not None and m["chat"] is not None and m["panel_w"] > 0 and m["header"]
        and m["lst"].x2 <= m["chat"].x1 and m["chat"].x2 <= m["panel_x1"] + PANEL_TOL
    )


def reading_line(label: str, screen_dp: int, m: dict, three_col: bool) -> str:
    lst_w = m["lst"].w if m["lst"] else 0
    chat_w = m["chat"].w if m["chat"] else 0
    rail = RAIL_DP if (m["lst"] is not None and screen_dp >= PAD_MIN_DP) else 0
    pane = screen_dp - rail - lst_w
    return (f"tier={label} screenWidthDp={screen_dp} pane={pane}dp "
            f"list={lst_w} chat={chat_w} panel={m['panel_w']} "
            f"three_column={'yes' if three_col else 'no'} header={m['header']} "
            f"handle={m['handle']} nodes={m['nodes']} read={dump_note()}")


async def run_tier(label: str, w: int, h: int, density: int) -> None:
    want = ensure_window(w, h, density)
    screen_dp = w * 160 // density
    check(f"{label}: the window override is the tier target (precondition)", want == (w, h),
          f"window={want} density={current_density()}")
    check(f"{label}: the seeded chat opens with the panel at its DEFAULT state",
          open_seeded_pane(), "profile=" + PROFILE)

    ns = device_nodes()
    m = measure(ns)
    three_col = three_column(m)
    print("    READING " + reading_line(label, screen_dp, m, three_col), flush=True)

    expect = expected_three_column(screen_dp)
    check(f"{label}: default state column count matches the pane rule "
          f"(pane {expected_pane_dp(screen_dp)}dp → {'three' if expect else 'not three'})",
          three_col == expect,
          reading_line(label, screen_dp, m, three_col))
    check(f"{label}: the composer is on screen (chat column is measurable)",
          m["edit"] is not None, f"nodes={m['nodes']} read={dump_note()}")

    if expect:
        # Three columns, reached WITHOUT touching the handle (that is the whole A-419 point).
        check(f"{label}: the chat window is a visible column (width > 0)",
              m["chat"] is not None and m["chat"].w > 0, f"chat={m['chat'].w if m['chat'] else None}px")
        check(f"{label}: the conversation list is a visible column (width > 0)",
              m["lst"] is not None and m["lst"].w > 0, f"list={m['lst'].w if m['lst'] else None}px")
        check(f"{label}: the decision panel is the visible third column (width ≈ {PANEL_WIDTH_DP}dp)",
              m["panel_w"] > 0 and abs(m["panel_w"] - PANEL_WIDTH_DP) <= PANEL_TOL,
              f"panel={m['panel_w']}px")
        check(f"{label}: the three columns sit side by side (list | chat | panel, not covering)",
              m["lst"] is not None and m["chat"] is not None
              and m["lst"].x2 <= m["chat"].x1 and m["chat"].x2 <= m["panel_x1"] + PANEL_TOL,
              f"list.x2={m['lst'].x2 if m['lst'] else None} "
              f"chat=[{m['chat'].x1},{m['chat'].x2}] panel.x1={m['panel_x1']}" if m["chat"] else "")
        # The user's fold must survive leaving and re-entering the conversation.
        folded = close_panel()
        reopened = open_seeded_pane()
        m2 = measure(device_nodes()) if reopened else {}
        check(f"{label}: the docked panel can be folded", folded, "handle desc=关闭决策面板")
        check(f"{label}: re-entering keeps the fold (panel stays collapsed)",
              reopened and not m2.get("header") and m2.get("handle", False),
              reading_line(label, screen_dp, m2, False) if m2 else "the chat did not reopen")
    else:
        # Below the three-column threshold the degradation must be VISIBLE, not a silent two-column.
        check(f"{label}: the pane is NOT three columns (no third column beside the chat)",
              not three_col, reading_line(label, screen_dp, m, three_col))
        check(f"{label}: the cover-form entry (right-edge handle) is visible", m["handle"],
              "desc=打开决策面板")
        if m["lst"] is not None and m["chat"] is not None:
            check(f"{label}: two columns stay side by side (list | chat), panel did not squeeze the chat",
                  m["lst"].x2 <= m["chat"].x1 and m["chat"].w > 0,
                  f"list.x2={m['lst'].x2} chat=[{m['chat'].x1},{m['chat'].x2}]")
        if open_panel():
            ns_o = device_nodes()
            mo = measure(ns_o)
            # A cover is the NEGATION of a third column, measured the same way as the default-state
            # check ([three_column]) — not a `panel_w == 0` proxy. The proxy was wrong on both cover
            # tiers (mini2-avd 2026-12-14): on the phone the overlaying panel's left edge coincides
            # with the chat column's a11y right edge (the timeline is occluded to the 12% strip), so
            # `panel_w` read 949; on the narrow pad the cover occludes the composer, so `measure`
            # forced `header` (and the panel width) to 0. Same intent, now measured without the
            # occlusion confound.
            cover = mo["header"] and not three_column(mo)
            check(f"{label}: the panel opens as a COVER (no third column beside the chat)",
                  cover, reading_line(label, screen_dp, mo, three_column(mo)))
            close_panel()
        else:
            check(f"{label}: the panel can still be opened (cover form)", False,
                  "handle desc=打开决策面板 did not open the panel")


def app_linked_probe(deadline_s: float = 15.0) -> str:
    """Cold-start the app and read its own `endpoint …` logcat line; '' means it is not linked.

    Unpaired (fresh install / cold start stuck on the Settings page "未配置") the app never dials:
    no endpoint line, and the conversation list, chat column and edge handle all fail to render, so
    every tier assertion reads FAIL. That is a **fixture/precondition** gap, not a product defect
    (M-471), and [main] turns it into SKIP(77). The logcat window is cleared first — a stale endpoint
    line from an earlier session would make "unpaired" look "linked" (logcat survives a reinstall;
    same idiom as device_notification).
    """
    adb("shell", "logcat", "-c")
    adb("shell", "am", "force-stop", PKG)
    time.sleep(1.0)
    adb("shell", "am", "start", "-n", f"{PKG}/.MainActivity", "--es", "hl_locale", "en")
    deadline = time.time() + deadline_s
    ep = ""
    while time.time() < deadline:
        ep = devhost.app_endpoint()
        if ep:
            break
        time.sleep(1.5)
    return ep


async def main() -> int:
    if not devhost.require_app_installed():
        return 1
    # 夹具 env 读不到（app token / DB 缺失）→ SKIP(77)，不判产品红：旧版调 `require_gateway_env()`
    # 打一条 FAIL 返回 1，账本读成产品红（judged nothing；M-471 禁止；与 device_load_older /
    # device_notification 同口径）。
    if not devhost.env_value("HERMESLINK_APP_TOKEN") or not devhost.env_value("HERMESLINK_DB_URL"):
        print("SKIP  the gateway fixture env is available — 环境未配置：HERMESLINK_APP_TOKEN / "
              "HERMESLINK_DB_URL 读不到；夹具/环境未就绪，不判产品红"
              "（见 devhost.require_gateway_env / infra runbook staging.md）", flush=True)
        return 77
    app_tok = devhost._app_token()
    node_tok = devhost.node_credential(NODE, app_tok)
    await seed(node_tok)
    try:
        # 前置：靶 App 必须已配对并连上网关（夹具/环境未就绪 → SKIP(77)，不判产品红；M-471）。
        # 未配对时屏上是设置页「未配置」，列表 / 聊天列 / 面板把手一个都画不出来，逐档 FAIL 会把
        # 「靶没配好」读成产品红（run 20261128-225529-2ddd：list=0 chat=0 panel=0 handle=False，
        # 而**同一 run** 的 device_adaptive 绿 —— 产品本身在跑）。
        if not app_linked_probe():
            print(f"SKIP  the target app is linked to a gateway — 靶上 App 未连上网关（未配对 / 未链接）："
                  f"设备日志里没有任何 endpoint 行；属夹具/环境未就绪，不判产品红"
                  f"（先 prepare_device 重配靶 → {BASE}）", flush=True)
            return 77
        for label, w, h, density in TIERS:
            await run_tier(label, w, h, density)
    finally:
        try:
            reset_window()
        except Exception as exc:
            print(f"!! could not reset the display: {exc}")
        await _db_cleanup(NODE)

    ok = all(results)
    print("\n" + ("✅ PAD THREE COLUMN OK" if ok else "❌ FAILURES ABOVE"))
    return 0 if ok else 1


async def _db_cleanup(node: str) -> None:
    """Delete this run's throwaway rows (fixture hygiene; never turns a green gate red).

    Awaited directly on the running loop. It used to be a sync wrapper around
    `asyncio.get_event_loop().run_until_complete(_run())` called from `main()` — which is itself a
    coroutine on that same loop, so it ALWAYS raised `This event loop is already running` and the
    cleanup never ran: every run left its `pc-node-*` node/profile/messages in the shared staging DB
    (measured on mini2-avd 2026-12-14: dozens of `pad column seed …` conversations in the target's
    list). The asyncpg work is unchanged.
    """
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


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
