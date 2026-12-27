#!/usr/bin/env python3
"""Device gate (P-2): the decision panel acts in place and jumps back to its message.

The cells, in order:

  * a pending decision created over the real REST API shows up in the 待决策 list;
  * 看上下文 scrolls the chat to the decision's `message_seq` and the row carries the readable
    `decision_target` semantics tag (not just a colour) while it is highlighted;
  * picking an option + noting it and submitting flips the row to 已决策：<option> and it leaves
    待决策;
  * 延期 flips a separate row to 已延期;
  * a real approval card — driven over a node WebSocket (a `kind=approval` MESSAGE is the only thing
    the real path ever produces) — shows up as a decision row and offers 看上下文 (A-363). The gate
    used to pass on a table (`/api/v1/decisions`) that nothing on the real path writes, so the panel
    was empty for the owner while the approvals sat in `messages`; this cell is the one that fails on
    that bug. M-496 makes the GATEWAY the production end, so the same cell now also asserts the card
    became a real `decisions` row linked to its message seq (not a direct store insert);
  * on a pad the panel is Cover and the chat column is never squeezed to 0dp (P-2 rework 2);
  * every fixture is written to a throwaway profile and deleted again in `finally`.

    cd gw/tests && ~/hermes_space/hermeslink/.venv/bin/python device_decision_panel.py
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import time
from pathlib import Path

import aiohttp

import devhost

BASE = devhost.gw_base()
RUN = str(int(time.time()))
NODE = f"dp-node-{RUN}"
PROFILE = f"dp-profile-{RUN}"
TITLE = f"P2 gate {RUN} decide"
DEFER_TITLE = f"P2 gate {RUN} defer"
TARGET = f"decision target {RUN}"
OPTION = "Ship it"
NOTE = f"gate note {RUN}"
SEEDS = 30

PKG = "cd.hermes.hermeslink"
LOGICAL_DENSITY = 160  # px == dp, so bounds read as dp below

# The front window (`dumpsys window` mCurrentFocus) is how the gate tells "the App is on screen" from
# "we are reading the desktop / another package" — the failure A-363 hit in cold/whole-sweep runs.
_FOCUS_RE = re.compile(r"mCurrentFocus=Window\{\S+ \S+ ([^/}\s]+)")

results: list[bool] = []
CHECK_LABELS: list[str] = []
CHECK_DETAILS: list[str] = []
READINGS: dict = {}


def check(label: str, ok: bool, detail: str = "") -> None:
    results.append(bool(ok))
    CHECK_LABELS.append(label)
    CHECK_DETAILS.append(detail)
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def env() -> dict:
    out: dict[str, str] = {}
    try:
        for line in devhost.gw_env_file().read_text().splitlines():
            if line.startswith("HERMESLINK_") and "=" in line:
                k, v = line.split("=", 1)
                out[k] = v.strip()
    except OSError:
        pass
    out.update({k: v for k, v in os.environ.items() if k.startswith("HERMESLINK_")})
    return out


def ssh(cmd: str, timeout: int = 120) -> str:
    return devhost.shell(cmd, timeout)


def adb(*args: str, timeout: int = 90) -> str:
    return ssh("adb " + " ".join(args), timeout)


def dev(*args: str, timeout: int = 120) -> str:
    # 每个设备动作前先确保被测 App 真的在前台：别的窗口（桌面 / 系统文件选择器）盖着时，
    # emu_ui 的 dump 会读到别人的树、tap 落在别人身上 —— 这正是 A-363 冷态/整包下读屏读到
    # 桌面/聊天列表的病根（与 A-342 同源）。前台已是本 App 时这一步只多一次 `dumpsys window`。
    ensure_app_foreground()
    cmd = " ".join(f'"{a}"' if (" " in a or ":" in a) else a for a in args)
    return ssh(f'cd /tmp && python3 emu_ui.py {cmd}', timeout).strip()


def focused_pkg() -> str:
    """前台窗口的包名（`dumpsys window` 的 mCurrentFocus）；读不到回空串。"""
    m = _FOCUS_RE.search(adb("shell", "dumpsys", "window", timeout=30))
    return m.group(1) if m else ""


def front_kind(pkg: str = "") -> str:
    """前台是哪一类：app / launcher（桌面）/ other:<pkg> / unknown（读不到窗口）。

    判据要把「读不到/读到别的窗口」与「产品没通过」分开点名，所以这里给出可读的分类，
    而不是只说「不在前台」。
    """
    pkg = pkg or focused_pkg()
    if not pkg:
        return "unknown"
    if pkg == PKG:
        return "app"
    if "launcher" in pkg:
        return "launcher"
    return f"other:{pkg}"


def front_desc() -> str:
    pkg = focused_pkg()
    return f"front={pkg or '?'}({front_kind(pkg)})"


def ensure_app_foreground(rounds: int = 3) -> bool:
    """前台不是本 App 时把它拉回来（有界）；返回最终前台是否本 App。

    只在**前台确实是别的窗口**（桌面 launcher / 别的包）时动作：BACK 关掉那个窗口 + 重新拉起
    本 App（`am start` 把已有 task 带回前台，不 force-stop，面板/输入状态保留）。前台已是本 App
    就什么都不做，不引入等待，也不打扰正在进行的动画/IME（实测 IME 弹出时 mCurrentFocus 仍是本
    App）。

    `unknown`（`dumpsys window` 读不到 mCurrentFocus）时**不动手**：读不到窗口不等于读到了别人，
    盲目 BACK+重启会把正在打开的会话/面板打掉。这种情况交给调用方按「读不到窗口」报前置失败。
    """
    for _ in range(rounds):
        kind = front_kind()
        if kind == "app":
            return True
        if kind == "unknown":
            time.sleep(0.5)
            continue
        adb("shell", "input", "keyevent", "4")          # 关掉那个前台窗口（不是本 App）
        time.sleep(1.0)
        adb("shell", "am", "start", "-n", f"{PKG}/.MainActivity")
        time.sleep(2.5)
    return front_kind() == "app"


def screen() -> list[str]:
    return [t for t in dev("dump").splitlines() if t.strip()]


def where(limit: int = 16) -> str:
    """失败读数：前台是哪一类 + 截断的屏内容。"""
    return f"{front_desc()} screen={screen()[:limit]}"


def dump_xml() -> str:
    """The raw uiautomator tree.

    `texts()` collapses a node to `text or content-desc`, so a row that carries BOTH the message
    text and the `decision_target` tag would hide the tag. The highlight assertion reads the raw
    `content-desc` attribute instead of guessing which of the two won.
    """
    ensure_app_foreground()
    return ssh(
        "adb shell rm -f /sdcard/dp.xml; "
        "adb shell uiautomator dump /sdcard/dp.xml >/dev/null 2>&1; "
        "adb shell cat /sdcard/dp.xml",
        timeout=60,
    )


def wait_for(text: str, seconds: float = 8.0) -> bool:
    deadline = time.time() + seconds
    while time.time() < deadline:
        if any(text in t for t in screen()):
            return True
        time.sleep(0.5)
    return False


def wait_for_exact(text: str, seconds: float = 8.0) -> bool:
    """Like [wait_for] but the node must equal [text].

    The handle's content-desc is 打开决策面板, which *contains* the panel header 决策面板 — a
    substring wait would report the panel open while only the collapsed handle is on screen.
    """
    deadline = time.time() + seconds
    while time.time() < deadline:
        if any(t == text for t in screen()):
            return True
        time.sleep(0.5)
    return False


class _Node:
    __slots__ = ("cls", "text", "desc", "x1", "y1", "x2", "y2", "clickable", "scrollable")

    def __init__(self, attrs: dict[str, str]) -> None:
        self.cls = attrs.get("class", "")
        self.text = attrs.get("text", "")
        self.desc = attrs.get("content-desc", "")
        self.clickable = attrs.get("clickable") == "true"
        self.scrollable = attrs.get("scrollable") == "true"
        m = re.match(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]", attrs.get("bounds", ""))
        self.x1, self.y1, self.x2, self.y2 = (int(v) for v in m.groups()) if m else (0, 0, 0, 0)

    @property
    def w(self) -> int:
        return self.x2 - self.x1

    @property
    def h(self) -> int:
        return self.y2 - self.y1


def device_nodes() -> list[_Node]:
    """Every node belonging to this app, with its uiautomator bounds (px == dp at 160dpi)."""
    xml = dump_xml()
    out: list[_Node] = []
    for tag in re.findall(r"<node\b[^>]*>", xml):
        attrs = dict(re.findall(r'([\w-]+)="([^"]*)"', tag))
        if attrs.get("package") != PKG:
            continue
        out.append(_Node(attrs))
    return out


def composer(ns: list[_Node]) -> _Node | None:
    """The chat is open iff the message field is on screen (class-based, locale-free)."""
    return next((n for n in ns if n.cls.endswith("EditText")), None)


def seeded_rows(ns: list[_Node]) -> bool:
    """The opened chat really is the fixture's: its timeline carries our unique seed text."""
    return any(n.text.startswith(f"decision seed {RUN}") for n in ns)


def handle_node(ns: list[_Node]) -> _Node | None:
    return next((n for n in ns if n.desc == "打开决策面板"), None)


def panel_visible(ns: list[_Node]) -> bool:
    """The panel is really on screen: its header or close button is a node.

    The collapsed handle's `打开决策面板` description *contains* the header text, so equality (not
    substring) is what separates "drawn" from "still collapsed".
    """
    return any(n.text == "决策面板" or n.desc == "关闭决策面板" for n in ns)


def panel_right_of_chat(ns: list[_Node]) -> bool:
    """A-385: the panel is DOCKED to the right of the chat column, not covering it.

    Reads the panel header's left edge and the chat column's right edge; docked means the header
    starts at/after where the chat column ends. Before the fix the panel covered the pane, so the
    header sat at the pane's left edge and this is False.
    """
    edit = composer(ns)
    if edit is None:
        return False
    col = content_column(ns, edit)
    header = next((n for n in ns if n.text == "决策面板"), None)
    if col is None or header is None:
        return False
    return header.x1 >= col.x2 - 8


# A-368: the collapsed handle's 待决策 bubble. Its count rides on its OWN semantics node with
# contentDescription `待决策气泡 N` (DecisionPanel.kt [decisionBadgeDescription]), a SIBLING of the
# clickable handle — so the bubble is read here without disturbing the handle's exact-match
# `打开决策面板` description the rest of the panel cells rely on.
BADGE_PREFIX = "待决策气泡"


def badge_count(ns: list[_Node]) -> int | None:
    """The bubble's number, or None when no bubble is drawn (0 pending → hidden)."""
    for n in ns:
        if n.desc.startswith(BADGE_PREFIX):
            tail = n.desc[len(BADGE_PREFIX):].strip()
            return int(tail) if tail.isdigit() else None
    return None


def wait_badge(expected: int, seconds: float = 20.0) -> int | None:
    """Wait until the bubble reads [expected]; return the last reading (None = no bubble).

    The count comes from a shared list ([Link.serverDecisions]) fed by a REST read, so on a slow
    tunnel it lands late — a single read would report "no bubble" and read as a product bug.
    """
    last = None
    deadline = time.time() + seconds
    while time.time() < deadline:
        last = badge_count(device_nodes())
        if last == expected:
            return expected
        time.sleep(0.5)
    return last


def wait_badge_gone(seconds: float = 20.0) -> bool:
    """Wait until the handle is DRAWN and the bubble is gone (0 pending → hidden), else False.

    Requiring the handle is what separates "0 pending" from "the App/panel is not on screen": a
    missing bubble on a missing handle would prove nothing.
    """
    deadline = time.time() + seconds
    while time.time() < deadline:
        ns = device_nodes()
        if handle_node(ns) is not None and badge_count(ns) is None:
            return True
        time.sleep(0.5)
    return False


def content_column(ns: list[_Node], edit: _Node) -> _Node | None:
    """The chat column directly above the composer — its width IS the chat column.

    Preferred read is the *scrollable* timeline (as before). The fallback exists because a timeline
    that FITS its pane has no scrollable node at all: on the wide pane a short fixture does not
    overflow, `content_column` returned None, and `pad 1200 collapsed` read `None` — which looks like
    a squeezed column but is really "there was nothing to measure". The column's CONTAINER node is
    present whether or not the content overflows (measured on the devbox target 2026-11-21:
    `[442,164][1200,1320]`, width 758, `scrollable=false`), so fall back to the bottom-most node above
    the composer that overlaps it. The scrollable, when present, still wins — measurement basis for the
    already-green cells is unchanged.
    """
    best_scroll = None
    best_any = None
    for n in ns:
        if n.y2 > edit.y1 or n.x1 > edit.x2 or n.x2 < edit.x1:
            continue
        if n.scrollable and (best_scroll is None or n.y2 > best_scroll.y2):
            best_scroll = n
        # Fallback candidate: must span the composer's own width, so a small node that merely sits
        # above it (a chip, the status line) is never mistaken for the column. When the chat is
        # hidden behind the panel no node spans the composer, so the fallback stays None — exactly
        # the "hidden behind the panel" signal the Cover cells rely on.
        if (n.x1 <= edit.x1 and n.x2 >= edit.x2
                and (best_any is None or n.y2 > best_any.y2)):
            best_any = n
    return best_scroll or best_any


def column_reading() -> tuple[int | None, str]:
    """(聊天列宽 or None, 读数/读不到的原因)。

    None = **这一列没读到**（前台不是本 App / 没开成会话 / 时间线没有可量的 scrollable），
    不是「列宽坏了」。调用方据此把读数写成前置失败并点名是哪一类，而不是只说 column=None。
    """
    ns = device_nodes()
    edit = composer(ns)
    if edit is None:
        return None, f"no composer on screen — the seeded chat is not open ({front_desc()})"
    col = content_column(ns, edit)
    if col is None:
        return None, ("no scrollable above the composer — the seeded timeline did not overflow "
                      f"({front_desc()})")
    return col.w, f"column={col.w}dp"


def column_width() -> int | None:
    return column_reading()[0]


def wait_column(seconds: float = 6.0) -> tuple[int | None, str]:
    """Bounded wait for the chat column to become measurable; returns the last reading either way.

    A freshly opened chat can still be laying out its timeline when the first dump lands, so a single
    read would hand back `column=None` and read as "the pane is broken". We wait for the reading, but
    never past the bound — a still-None result keeps the caller's assertion red with the named reason.
    """
    w, why = column_reading()
    deadline = time.time() + seconds
    while w is None and time.time() < deadline:
        time.sleep(0.5)
        w, why = column_reading()
    return w, why


def current_window() -> tuple[int, int] | None:
    """当前生效窗口尺寸（`wm size` 的 Override，没有则 Physical）；读不到回 None。"""
    hits = re.findall(r"(\d+)x(\d+)", adb("shell", "wm", "size"))
    if not hits:
        return None
    w, h = hits[-1]
    return int(w), int(h)


def current_density() -> int | None:
    """当前生效密度（`wm density` 的 Override，没有则 Physical）；读不到回 None。"""
    hits = re.findall(r"(\d+)", adb("shell", "wm", "density"))
    return int(hits[-1]) if hits else None


def set_window(w: int, h: int) -> None:
    adb("shell", "wm", "size", f"{w}x{h}")
    adb("shell", "wm", "density", str(LOGICAL_DENSITY))
    time.sleep(1.5)


def reset_window() -> None:
    adb("shell", "wm", "size", "reset")
    adb("shell", "wm", "density", "reset")
    time.sleep(1.5)


def ensure_window(w: int, h: int) -> tuple[int, int] | None:
    """进 pad 用例前：窗口/密度与预期不一致就先复位，再返回实测窗口（读不到回 None）。

    全局的 `wm size/density` 是跨用例、跨门禁的共享状态：上一档（或上一道门禁）留下的
    override 会让本档量到错的布局（读成「列宽坏了」）。所以每个 pad 档进门前先校验再复位，
    不靠"上一个 set_window 一定生效了"。
    """
    if current_window() != (w, h) or current_density() != LOGICAL_DENSITY:
        set_window(w, h)
    return current_window()


async def open_chat() -> None:
    """Restart the app and open the seeded conversation via the deep-link route (phone form)."""
    adb("shell", "am", "force-stop", PKG)
    await asyncio.sleep(1.0)
    adb("shell", "am", "start", "-n", f"{PKG}/.MainActivity",
        "--es", "hl_open_profile", PROFILE, "--es", "hl_open_node", NODE)
    await asyncio.sleep(7.0)
    # force-stop 撤下 App 的 task，压在下面的别的窗口（桌面）可能成为前台、am start 未必压回来：
    # 后续读屏会读到别人（A-363 冷态红）。这里确认前台是本 App 再继续。
    ensure_app_foreground()


def tap_profile_row() -> bool:
    """Tap the seeded contact in the left list (leftmost match, so a pane header cannot win)."""
    hits = [n for n in device_nodes() if PROFILE in n.text or PROFILE in n.desc]
    if not hits:
        return False
    n = min(hits, key=lambda node: node.x1)
    adb("shell", "input", "tap", str((n.x1 + n.x2) // 2), str((n.y1 + n.y2) // 2))
    return True


async def open_seeded_pane() -> bool:
    """Open the chat through the two-pane list, like device_adaptive does.

    The deep-link route is a full-window ChatScreen, so its "column" would be the whole 700dp
    window. The pad regression is about the *pane* (700 − 80 rail − 320 list ≈ 300dp), so the
    fixture must tap the list row and get the embedded chat.
    """
    adb("shell", "am", "force-stop", PKG)
    await asyncio.sleep(1.0)
    adb("shell", "am", "start", "-n", f"{PKG}/.MainActivity")
    await asyncio.sleep(7.0)
    ensure_app_foreground()
    # 10 tries (was 5): on a slow tunnel the contacts fetch that puts the fixture profile in the
    # list can take longer than the old ~45 s budget, and the list simply has no row to tap yet —
    # the cell then reads "the seeded chat is not open", which looks like a product bug (A-363).
    for attempt in range(10):
        if attempt:
            dev("desc", "Refresh")
            await asyncio.sleep(4.0)
        if tap_profile_row():
            # The chat is open AND it is ours: a composer alone is ambiguous in the two-pane list
            # (the search field is an EditText too), so require the fixture's seed text — otherwise
            # the gate would measure the list column and read it as "the pane is 0dp".
            deadline = time.time() + 6.0
            while time.time() < deadline:
                ns = device_nodes()
                if composer(ns) is not None and seeded_rows(ns):
                    READINGS.setdefault("pane_open", {})["seeded_chat"] = {
                        "attempt": attempt + 1, "opened": True}
                    return True
                await asyncio.sleep(1.0)
    READINGS.setdefault("pane_open", {})["seeded_chat"] = {"attempt": 10, "opened": False}
    return False


#: SettingsScreen 的连接行在 server 地址为空时显示「未配置」（hostOf("")）——靶上 App 没配对
#: 时前台必然是那一页，这是比"列表没行"更早、更唯一的信号。
UNPROVISIONED_MARK = "未配置"


async def ensure_paired(session, headers) -> tuple[bool, str]:
    """夹具前置：靶上的 App 必须已配对到被测 staging 网关，否则整门禁从第一条断言起连锁红。

    为什么归夹具层而不是产品层：配对态是**靶的共享环境**，门禁之间无人拥有它。发版链/prepare
    重装 APK（签名不符先卸载再装）会清掉它——2026-12-23 实测本门禁连红四轮，读数 32 条全是
    `front=cd.hermes.hermeslink(app) screen=['Settings', 'Connection', '未配置', …]`，而同一判据
    在配对完好的靶上 47/47 全绿（run 20261223-024737-53be）。把"靶没配对"记成产品红，方向错。

    自愈走产品自己开的无人值守投放口（MainActivity 的 hl_server/hl_pair/hl_force extras，与
    infra 的 pair_device.py 同一条路）：从**被测**网关 mint 一次性配对码（地址与凭据同源，
    2026-11-04 的 staging 码打生产就是这么错的），一条 intent 投给 App。
    成功 → (True, 读数)；失败 → (False, 原因)，调用方按 SKIP 收尾——既不拿 32 条连锁红冒充
    产品红，也不把它兜成绿。
    """
    adb("shell", "am", "start", "-n", f"{PKG}/.MainActivity")
    await asyncio.sleep(6.0)
    if UNPROVISIONED_MARK not in dump_xml():
        return True, "app already provisioned"
    server = devhost.env_value("HERMESLINK_PUBLIC_URL").rstrip("/")
    if not server:
        return False, "被测网关的 env 里没有 HERMESLINK_PUBLIC_URL — 没法给 App 一个服务器地址"
    try:
        async with session.post(f"{BASE}/api/v1/pairing", headers=headers,
                                json={"label": f"dp-gate-{RUN}"}) as r:
            body = await r.json()
            code = str((body or {}).get("code") or "")
            status = r.status
    except Exception as exc:  # noqa: BLE001 - 读配对码失败按前置失败报，不当产品红
        return False, f"mint pairing code failed: {type(exc).__name__}: {exc}"
    if len(code) != 6:
        return False, f"mint pairing code failed: http {status} body={body!r}"[:160]
    adb("shell", "am", "force-stop", PKG)
    await asyncio.sleep(1.0)
    adb("shell", "am", "start", "-n", f"{PKG}/.MainActivity",
        "--es", "hl_server", server, "--es", "hl_pair", code, "--ez", "hl_force", "true")
    deadline = time.time() + 90.0
    while time.time() < deadline:
        await asyncio.sleep(3.0)
        ep = devhost.app_endpoint()
        if ep and UNPROVISIONED_MARK not in dump_xml():
            return True, f"paired via the unattended intent, endpoint={ep}"
    return False, ("App 在投放配对 intent 90s 后仍停在「未配置」"
                   f"（endpoint={devhost.app_endpoint() or '—'}）")


async def main() -> int:
    started = time.time()
    cfg = env()
    token = devhost._app_token()
    if not token:
        print("FAIL  no HERMESLINK_APP_TOKEN (set it or point HERMESLINK_GW_ENV at a gateway env file)")
        return 1
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "gw"))
    from hermeslink_gateway.store import Store

    store = Store(cfg.get("HERMESLINK_DB_URL", ""))
    await store.connect()
    await store.upsert_node(NODE, "test", [PROFILE])

    ids: list[str] = []
    try:
        # A page of history with a unique oldest row: the target must be off the initial viewport
        # so "it is visible" can only be true after the jump, never by accident.
        target_seq = 0
        for i in range(SEEDS):
            text = TARGET if i == 0 else f"decision seed {RUN} #{i}"
            seq = await store.add_node_message(NODE, PROFILE, text, msg_id=f"{RUN}-seed-{i}")
            if i == 0:
                target_seq = int(seq)

        async with aiohttp.ClientSession() as session:
            # M-496: the GATEWAY (not a direct DB insert) is the decision's production end. Drive the
            # REAL path — a node WebSocket carrying the approval card — so the decision this gate
            # asserts on is written by the gateway's own ingest handler; `store.upsert_node` above
            # only seeds the fixture node. The panel must then read back what the gateway wrote.
            node_tok = devhost.node_credential(NODE, app_token=token)
            node_ws = await session.ws_connect(
                BASE.replace("http", "ws") + "/node",
                headers={"Authorization": f"Bearer {node_tok}"}, heartbeat=30,
            )
            await node_ws.send_str(json.dumps({
                "op": "hello", "protocol": 1, "node": NODE,
                "profiles": [PROFILE], "since_seq": 0,
            }))

            async def create(payload: dict) -> dict:
                async with session.post(f"{BASE}/api/v1/decisions", headers=headers, json=payload) as r:
                    body = await r.json()
                    item = (body or {}).get("decision") or {}
                    if item.get("id"):
                        ids.append(str(item["id"]))
                    return item

            # Defer row first, then the jump row: newest-first listing puts TITLE on top, so the
            # gate can tap its controls by label without pixel guesses.
            deferred = await create({"profile": PROFILE, "title": DEFER_TITLE, "options": ["Now", "Later"]})
            decision = await create({
                "profile": PROFILE,
                "title": TITLE,
                "background": "The agent needs a call before it can continue.",
                "options": [OPTION, "Hold"],
                "recommendation": OPTION,
                "message_seq": target_seq,
            })
            check("POST /decisions created two pending rows",
                  bool(deferred.get("id")) and bool(decision.get("id")),
                  f"ids={ids}")
            check("the fixture points at a real message", decision.get("message_seq") == target_seq,
                  f"message_seq={decision.get('message_seq')} expected={target_seq}")

            # 夹具前置（M-1312）：靶上的 App 必须已配对。未配对时下面每一条 pad 断言都会红在
            # 「seeded chat 打不开」上（32 条连锁），那是靶的环境态不是产品缺陷——先自愈
            # （intent 投放配对），修不好就如实 SKIP，不拿连锁红冒充产品红。
            paired, paired_why = await ensure_paired(session, headers)
            READINGS.setdefault("precondition", {})["paired"] = paired_why
            if not paired:
                # 账本（hlopd）的 reading 取**最后一条 PASS/FAIL 的 detail**，SKIP 行本身进不了
                # 读数 —— 原因必须挂在一条 PASS 行上，红/绿都能看到是**哪一类**前置没成立。
                print(f"PASS  precondition: unattended pairing intent attempted — "
                      f"SKIP app_not_paired: {paired_why}", flush=True)
                print("SKIP  device_decision_panel — 夹具前置未成立（靶 App 未配对到被测网关且 "
                      "intent 自愈失败；不是产品缺陷，也不记绿）", flush=True)
                return 77

            # ---- P-2 rework 2: pane-width-aware pad panel -------------------------------
            # The panel used to be mounted unconditionally at ≥600dp, permanently taking 320dp
            # from the chat. Then it was docked even when the pane was 300dp wide, squeezing the
            # chat to 0dp and composing the panel without ever drawing it. A 700×1400 window
            # leaves ~300dp of pane (700 − 80 rail − 320 list), so the panel must cover it.
            win = ensure_window(700, 1400)
            check("pad 700×1400: the window override is the pad target (precondition)",
                  win == (700, 1400), f"window={win}")
            check("pad 700×1400: the seeded chat opens in the two-pane window",
                  await open_seeded_pane(), where(16))
            ns = device_nodes()
            handle = handle_node(ns)
            check("pad 700×1400: the panel starts collapsed (no header)",
                  not any(t == "决策面板" for t in screen()), where(16))
            check("pad collapsed: the edge handle is drawn", handle is not None,
                  where(16))
            if handle is not None:
                # px == dp at 160dpi: the old 24dp box was below the 48dp minimum touch target.
                check("pad collapsed: the handle target is ≥48dp",
                      max(handle.w, handle.h) >= 48, f"bounds={handle.w}×{handle.h}dp")
            col_collapsed, col_collapsed_why = wait_column()
            check("pad collapsed: the chat column is the pane (285–340dp)",
                  col_collapsed is not None and 285 <= col_collapsed <= 340,
                  f"{col_collapsed_why} of 700")
            # Only the seeded 30-row timeline can overflow, so a missing column here is a
            # fixture/layout failure worth printing.
            READINGS.setdefault("pad_columns", {})["collapsed"] = col_collapsed

            dev("desc", "打开决策面板")
            check("pad 700×1400: tapping the handle opens the panel",
                  wait_for_exact("决策面板"), where(16))
            # Cover form: two dumps 1.5s apart must both show the panel and agree on the node
            # count. The old bug printed "pad-branch composed" 200+ times in 4s while the dump
            # had no panel node at all — "state=open but nothing drawn" is the failure to catch.
            await asyncio.sleep(1.5)
            ns_a = device_nodes()
            await asyncio.sleep(1.5)
            ns_b = device_nodes()
            check("pad 700×1400: the panel is Cover and actually rendered",
                  panel_visible(ns_a) and panel_visible(ns_b),
                  f"nodes={len(ns_a)}/{len(ns_b)} {where(16)}")
            check("pad Cover: no recomposition storm (node delta ≤5)",
                  abs(len(ns_a) - len(ns_b)) <= 5,
                  f"nodes before={len(ns_a)} after={len(ns_b)}")
            col_cover, col_cover_why = column_reading()
            check("pad Cover: the chat column is not squeezed to 0dp",
                  col_cover is None or col_cover >= 280,
                  f"{col_cover_why} (None = hidden behind the panel)")
            READINGS["pad_columns"]["cover"] = col_cover

            dev("desc", "关闭决策面板")
            col_closed = None
            col_closed_why = ""
            deadline = time.time() + 5.0
            while time.time() < deadline:
                col_closed, col_closed_why = column_reading()
                if col_closed is not None and 285 <= col_closed <= 340:
                    break
                time.sleep(0.5)
            check("pad closed: the chat column returns to the pane (285–340dp)",
                  col_closed is not None and 285 <= col_closed <= 340,
                  f"{col_closed_why} of 700")
            READINGS["pad_columns"]["closed"] = col_closed

            # 1200×1400 (A-385 + A-419): a pane this wide DOCKs the panel as a THIRD column — the chat
            # gives up exactly the panel's width and stays on screen beside it (list + chat + panel).
            # A-419 changed the DEFAULT: the panel is docked the moment the chat opens (the owner saw
            # two columns on 0.7.97 because it always started closed). A 700dp window left ~300dp of
            # pane, too narrow, so that size still covers (above).
            win = ensure_window(1200, 1400)
            check("pad 1200×1400: the window override is the pad target (precondition)",
                  win == (1200, 1400), f"window={win}")
            check("pad 1200×1400: the seeded chat opens in the two-pane window",
                  await open_seeded_pane(), where(16))
            await asyncio.sleep(1.5)
            ns_dock = device_nodes()
            check("pad 1200×1400 (A-419): the panel DEFAULTS to docked — no handle tap",
                  panel_visible(ns_dock), where(16))
            col_wide_open, col_wide_open_why = wait_column()
            check("pad dock (A-385): the chat stays measured beside the panel (not hidden)",
                  col_wide_open is not None and col_wide_open >= 280,
                  f"{col_wide_open_why} (None = the panel covered the chat)")
            check("pad dock (A-385): the panel is a column BESIDE the chat, not over it",
                  panel_visible(ns_dock) and panel_right_of_chat(ns_dock),
                  where(16))
            READINGS["pad_columns"]["dock_wide"] = col_wide_open
            # Fold it: the chat must return to the full pane and the handle must come back (the
            # visible entry). Re-open via the handle so the collapse/re-open path stays covered.
            dev("desc", "关闭决策面板")
            col_wide_before = None
            col_wide_before_why = ""
            deadline = time.time() + 6.0
            while time.time() < deadline:
                col_wide_before, col_wide_before_why = wait_column()
                if col_wide_before is not None and col_wide_before >= 700:
                    break
                time.sleep(0.5)
            check("pad 1200 collapsed: the chat column fills the wide pane (≥700dp)",
                  col_wide_before is not None and col_wide_before >= 700,
                  f"{col_wide_before_why} of 1200")
            READINGS["pad_columns"]["collapsed_wide"] = col_wide_before
            dev("desc", "打开决策面板")
            check("pad 1200×1400: tapping the handle re-opens the docked panel",
                  wait_for_exact("决策面板"), where(16))
            check("pad dock (A-385): the chat column shrank by the panel width, not to zero",
                  col_wide_before is not None and col_wide_open is not None
                  and col_wide_open <= col_wide_before - 300,
                  f"collapsed={col_wide_before} open={col_wide_open} (panel=320dp)")
            dev("desc", "关闭决策面板")

            # A left drag inside the right-edge band must pull the panel out. The exclusion rect
            # is only 200dp tall (the system clamps anything taller and honours nothing) and the
            # detector uses the same band, so the swipe y must sit inside it. 700×1400 centres
            # the band at y≈700: 760 is on the handle.
            win = ensure_window(700, 1400)
            check("pad 700×1400: the window override is the pad target (precondition)",
                  win == (700, 1400), f"window={win}")
            check("pad 700×1400: the seeded chat reopens after resize",
                  await open_seeded_pane(), where(16))
            await asyncio.sleep(1.0)
            adb("shell", "input", "swipe", "690", "760", "480", "760", "250")
            check("right-edge left swipe opens the panel", wait_for_exact("决策面板"),
                  where(16))
            dev("desc", "关闭决策面板")

            # Restore the physical window: the old cells were calibrated on the phone form (88%
            # overlay) and their readings must keep the same meaning.
            reset_window()
            await open_chat()

            # ---- A-368: the handle's 待决策 bubble --------------------------------
            # Two pending decisions exist by now (deferred + decision) and no card yet, so the bubble
            # must read exactly 2 — the same count the panel's 待决策 tab shows, because the merge is
            # shared ([pendingDecisionPanelRows]). The shared list loads over REST, so wait for it.
            badge_reading = wait_badge(2, 90.0)
            check(f"A-368: the collapsed handle bubble reads the two pending decisions "
                  f"(badge={badge_reading})",
                  badge_reading == 2, f"badge={badge_reading} {where(16)}")

            dev("desc", "打开决策面板")   # the edge handle; unique so it cannot hit the row button
            check("the decision panel lists the pending row", wait_for(TITLE, 30.0),
                  where(12))
            check("the second pending row is listed too", any(DEFER_TITLE in t for t in screen()),
                  where(12))
            # A-368's acceptance rule: the bubble's number IS the 待决 list's row count. The badge is
            # read before the panel opens (the handle is hidden while it is open); the rows are read
            # now. Both come from the same shared list, so they cannot drift apart.
            listed_rows = [t for t in (TITLE, DEFER_TITLE) if any(t in row for row in screen())]
            check(f"A-368: the bubble count equals the 待决 list rows "
                  f"(badge={badge_reading} rows={len(listed_rows)})",
                  badge_reading == len(listed_rows) == 2,
                  f"badge={badge_reading} listed={len(listed_rows)} {where(16)}")

            # 1) Jump to the source message. The target is the oldest of 30 rows, i.e. off-screen
            # before the tap; 看上下文 is on the top (newest) row, which is the one with the seq.
            # Prove it is off-screen first, otherwise "it is visible" after the tap proves nothing.
            before = screen()
            check("the target message is off-screen before 看上下文",
                  not any(TARGET in t for t in before), f"{front_desc()} screen={before[:20]}")

            dev("tap", "看上下文")
            saw_tag = False
            deadline = time.time() + 15.0
            while time.time() < deadline:
                if 'content-desc="decision_target"' in dump_xml():
                    saw_tag = True
                    break
            check("the highlighted row exposes the decision_target semantics tag", saw_tag,
                  f"rows={screen()[:20]}")
            check("the source message is in the viewport after 看上下文",
                  any(TARGET in t for t in screen()), where(20))

            # 2) Decide in place: expand, pick an option, note it, submit.
            dev("tap", "决策")
            check("the decide form offers the configured options", wait_for(OPTION, 5.0),
                  where(20))
            dev("tap", OPTION)
            dev("tap-contains", "备注")
            # Let the IME attach before `input text`: the first chunk after a tap is dropped while
            # the keyboard is still coming up (documented in gw/tests/device_ui.py).
            await asyncio.sleep(0.8)
            adb("shell", "input", "text", NOTE.replace(" ", "%s"))
            await asyncio.sleep(0.5)
            check("the note field takes the note", wait_for(NOTE, 3.0),
                  where(20))
            # Close the IME first: with it up, the 提交 button can sit under the keyboard and the
            # tap lands on a key instead of the button.
            adb("shell", "input", "keyevent", "4")
            await asyncio.sleep(0.6)
            dev("tap", "提交")
            deadline = time.time() + 8.0
            left_pending = False
            while time.time() < deadline:
                rows = screen()
                if not any(TITLE in t for t in rows):
                    left_pending = True
                    break
                time.sleep(0.5)
            check("the decided row leaves 待决策", left_pending, where(20))

            dev("tap", "全部")
            check("全部 shows the row as 已决策：<option>",
                  wait_for("已决策：" + OPTION, 30.0), where(20))

            # 3) Defer the other row.
            dev("tap", "待决策")
            check("the deferred row is still pending", wait_for(DEFER_TITLE, 30.0),
                  where(20))
            dev("tap", "延期")
            deadline = time.time() + 8.0
            while time.time() < deadline:
                if not any(DEFER_TITLE in t for t in screen()):
                    break
                time.sleep(0.5)
            dev("tap", "全部")
            check("全部 shows the deferred row as 已延期", wait_for("已延期", 30.0),
                  where(20))

            # 3a) A-368, the 0 side of the rule: both fixture decisions are resolved above and no
            #     card exists yet, so nothing is pending and the bubble must be gone. The handle is
            #     only drawn while the panel is closed, so close it first.
            dev("desc", "关闭决策面板")
            await asyncio.sleep(0.5)
            check("A-368: the bubble is hidden when nothing is pending",
                  wait_badge_gone(60.0),
                  f"badge={badge_count(device_nodes())} {where(16)}")

            # 3b) A real approval card IS a decision (A-363). The panel used to read only
            #     `/api/v1/decisions` — a table nothing on the real path writes — while an approval
            #     arrives as a `kind=approval` MESSAGE. The owner's report ("not one decision ever
            #     showed") is exactly this: 0 decisions in the table, approvals sitting as messages.
            #     M-496: the card is sent over the node WebSocket, so the GATEWAY ingests it and files
            #     the decision itself (no human POST, no direct store insert). RED before the fix: the
            #     table stays empty for the owner and this cell — plus the server-decision check below
            #     — fails even though the card is on screen.
            approval_title = f"P3 gate {RUN} approval"
            approval_card = f"{RUN}-approval"
            await node_ws.send_str(json.dumps({
                "op": "approval", "target": {"profile": PROFILE}, "card_id": approval_card,
                "msg_id": approval_card, "session_key": f"sk-{approval_card}", "subkind": "exec",
                "expires_at_ms": int((time.time() + 900) * 1000),
                "command": f"echo {RUN}", "description": approval_title,
                "text": approval_title, "smart_denied": False,
                "actions": [{"label": "批准", "choice": "once", "style": "primary"},
                            {"label": "拒绝", "choice": "deny", "style": "danger"}],
            }))
            await asyncio.sleep(1.0)
            # Reopen the panel so its load runs again (it re-pulls the pending cards on open).
            dev("desc", "关闭决策面板")
            await asyncio.sleep(0.5)
            dev("desc", "打开决策面板")
            # The title ALONE is not enough: the chat behind the panel renders the same description,
            # so `wait_for(approval_title)` false-passed while the panel listed nothing — the panel
            # showed the empty state 没有待办 and the assertion matched the chat bubble instead
            # (measured on the devbox target 2026-11-20: the row only showed up once the target was
            # running a build with the A-363 card source). 待审批 is the panel row's OWN label
            # ([decisionRowLabel] for `cardKind=approval`); the chat card never carries it, so
            # requiring it proves a real panel decision row, not the message behind it.
            title_seen = wait_for(approval_title, 60.0)
            panel_row = wait_for("待审批", 30.0) if title_seen else False
            check("a real approval card shows up as a decision in the panel",
                  title_seen and panel_row,
                  f"title_seen={title_seen} panel_row={panel_row} {where(20)}")
            check("the approval row offers 看上下文 (answered back in the chat)",
                  wait_for("看上下文", 30.0), where(20))
            # M-496 / G-367 end-to-end read: the row the panel lists must ALSO be a real row in the
            # server's decisions table, written by the gateway on ingest and linked to the card's
            # message seq (the link is what lets answering the card flip it). A direct store insert
            # would satisfy the panel cell above but prove nothing about the production end — this is
            # the assertion that pins "生产端落表".
            appr_seq = await store.node_message_seq(NODE, approval_card, "approval")
            filed = await store.decision_by_message_seq(int(appr_seq)) if appr_seq else None
            check("the gateway filed the approval as a server decision (M-496)",
                  filed is not None and str(filed.get("message_seq")) == str(appr_seq),
                  f"appr_seq={appr_seq} filed={filed}")

            # A-368: the approval card the panel just listed is a pending decision too, so the bubble
            # counts it (1). This is the same merge the panel used to show the row — server decisions
            # plus this chat's pending cards — read back off the handle.
            dev("desc", "关闭决策面板")
            check("A-368: the bubble counts the real approval card (1)",
                  wait_badge(1, 90.0) == 1,
                  f"badge={badge_count(device_nodes())} {where(16)}")

            # 3c) G-367 ④: an agent message that ASKS the owner to decide in PROSE — no card, no
            #     tool call — must also land a `decisions` row. The story names the marker class
            #     itself (要你拍板 / 要不要 / 你定). RED before the fix: the message is stored and
            #     drawn, but the decisions table stays empty, which is exactly #363 ("面板只会在我
            #     手动插入时出现"). The GATEWAY is the production end: it already ingests every node
            #     message, so it files the row on ingest (prose_ask.is_ask), the same "gateway, not
            #     node/client" rule M-496 set for cards — no dependence on a client being connected.
            #     Asserted on the row + its link to the ask's message seq, read from the server,
            #     not on a pixel.
            ask_id = f"{RUN}-ask"
            ask_text = f"{TITLE} 要不要我按 A 方案继续？你定"
            await node_ws.send_str(json.dumps({
                "op": "message", "target": {"profile": PROFILE},
                "msg_id": ask_id, "text": ask_text,
            }))
            ask_seq = None
            filed_ask = None
            deadline = time.time() + 30.0
            while time.time() < deadline:
                if ask_seq is None:
                    ask_seq = await store.node_message_seq(NODE, ask_id, "message")
                if ask_seq:
                    filed_ask = await store.decision_by_message_seq(int(ask_seq))
                    if filed_ask is not None:
                        break
                await asyncio.sleep(0.5)
            check("G-367 ④: a prose 要你拍板 message files a decision row linked to its seq",
                  filed_ask is not None and ask_seq is not None
                  and str(filed_ask.get("message_seq")) == str(ask_seq)
                  and (filed_ask.get("status") or "") == "pending",
                  f"ask_seq={ask_seq} filed={filed_ask}")

            # The negative control: a plain agent message with no marker must file nothing, so the
            # rule is precise (not "every agent message becomes a decision").
            neutral_id = f"{RUN}-neutral"
            await node_ws.send_str(json.dumps({
                "op": "message", "target": {"profile": PROFILE},
                "msg_id": neutral_id, "text": f"decision seed {RUN} 已归档，无需你回答。",
            }))
            neutral_seq = None
            deadline = time.time() + 10.0
            while time.time() < deadline and neutral_seq is None:
                neutral_seq = await store.node_message_seq(NODE, neutral_id, "message")
                await asyncio.sleep(0.5)
            neutral_filed = (await store.decision_by_message_seq(int(neutral_seq))
                             if neutral_seq else None)
            check("G-367 ④: a neutral agent message files no decision (marker required)",
                  neutral_seq is not None and neutral_filed is None,
                  f"neutral_seq={neutral_seq} filed={neutral_filed}")

            # 4) The server is the authority: both writes really landed.
            rows = await store.list_decisions(PROFILE, None)
            by_id = {str(r["id"]): r for r in rows}
            decided = by_id.get(str(decision.get("id"))) or {}
            postponed = by_id.get(str(deferred.get("id"))) or {}
            check("server says decided with the chosen option",
                  decided.get("status") == "decided" and decided.get("decided_option") == OPTION,
                  f"status={decided.get('status')} option={decided.get('decided_option')}")
            check("server says deferred",
                  postponed.get("status") == "deferred", f"status={postponed.get('status')}")

            await node_ws.close()
    finally:
        # The window override is global device state: leaving it at 700×1400/160dpi would make
        # every later gate read a wrong layout ("looks like a regression").
        try:
            reset_window()
            print("display reset to physical size/density", flush=True)
        except Exception as exc:  # noqa: BLE001 - cleanup must not hide the gate result
            print(f"!! could not reset the display: {exc}", flush=True)
        async with store.pool.acquire() as conn:
            await conn.execute("DELETE FROM decisions WHERE profile = $1", PROFILE)
            await conn.execute("DELETE FROM messages WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM profiles WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM manifest WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM nodes WHERE node_id = $1", NODE)
        await store.close()

    bad = results.count(False)
    # A failed label ALONE cannot be told apart from a flake: `pad 1200 collapsed` is red both when
    # the pane really shrank (a number <700) and when the chat simply was not open (None). Carry each
    # failed check's detail into the summary so the ledger's reading shows WHICH. The detail is
    # bounded so a `where(...)` screen dump cannot bloat the recorded reading.
    def _brief(detail: str) -> str:
        one = " ".join((detail or "").split())
        return one if len(one) <= 180 else one[:177] + "…"

    failed = [f"{lbl} [{_brief(det)}]" if det else lbl
              for lbl, ok, det in zip(CHECK_LABELS, results, CHECK_DETAILS) if not ok]
    # Summarise LAST so the recorded reading names the real failure (A-363).
    #
    # The ledger (hlopd) stores a gate's *reading* as the detail of the LAST `PASS`/`FAIL` line
    # (hlopd.py `execute_run`: "读数取最后一条 PASS/FAIL 的 detail"). This gate used to end on the
    # server assertions, so a red run always read `status=deferred` — the detail of the
    # `server says deferred` check, which had PASSED — and the failures that actually broke it were
    # invisible in the ledger. An operator saw `device_decision_panel FAIL status=deferred` and could
    # not tell which layer (取数 / 渲染 / 就地更新) was red. Ending on this summary makes a red run
    # read `<n> failed: <labels>` and a green run `all <n> checks passed`. It relaxes no assertion.
    check("gate reading", bad == 0,
          "all checks passed" if bad == 0 else f"{bad} failed: " + " | ".join(failed))
    bad = results.count(False)
    print(f"readings={json.dumps(READINGS, ensure_ascii=False)}", flush=True)
    print(f"\n{len(results) - bad}/{len(results)} passed")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
