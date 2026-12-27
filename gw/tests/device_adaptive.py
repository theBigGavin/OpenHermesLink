#!/usr/bin/env python3
"""v0.3 门禁：折叠屏 / Pad 自适应（三档断点的真机读数）。

断言的是 uiautomator 的 bounds，不是截图：每一次 check 都先量出宽高再判定，输出里带 dp 读数。
三档用 `wm size` + `wm density 160` 造出来（px == dp，读数不用换算），每档强制重启 App 取同一初始态：

  400×800   compact   列表独占一屏；打开会话后列表标题栏消失、聊天区≈整屏宽
  700×1400  medium    列表（320dp 列）与会话同屏；会话列宽≈300dp（700 − 80 rail − 320 列表）
  1200×1600 expanded  双栏；会话列 = 窗口 − rail − 列表；正文宽 ≤ 内容列 86%
  1600×1200 wide      会话列继续变宽（旧的 840dp 上限不再生效）；不居中
  横屏真机  landscape 导航在左边竖带里（不是底部条）、内容用到底边、最下那颗让开左下角刘海

A-419：pad 宽到能容第三列时决策面板**默认 docked**（进会话即三栏）。本门禁量的是会话列，
expanded/wide 两档因此先 `fold_decision_panel()` 把面板折起，再量「会话列 = 窗口 − rail − 列表」；
面板默认态本身由 device_pad_three_column 判。

三条硬约束（都踩过）：
  * 全程只读：只开已有会话、不发消息——上一轮 `device_image_only_bubble` 曾把探针图发进 owner 的
    `default`（seq 15272），发送类门禁必须自己断言「在目标会话里」，本门禁干脆不发送。
  * 屏幕尺寸是全局状态：无论成败都在 finally 里 `wm size reset` / `wm density reset` 并重启 App，
    否则后面每条门禁都在错的屏上跑（会以「布局坏了」的形式红）。
  * 判「列表在不在」用 content-desc（New conversation / 发起新对话），不用标题文字：会话列里也印着
    同一个 profile 名，按名字判必然假绿。

夹具的形状（跑器里踩过，单跑不复现）：seed 完会话必须**先等 App 的会话列表真的出现这个联系人**
（`contact_known`，带刷新与超时，读数打在输出里），再点**它自己那一行**，并且要点开之后用正文
里的 seed 文本验明正身。2026-11-04 全量：15/18，三条宽度断言全读 `column=None` —— 门禁点的是
`rows[0]`，而 App 刚被拉起时列表还是旧的，那一行是另一个只有 1–2 条消息的会话，时间线不溢出就
没有 `scrollable` 节点可量（单跑 22/22，读数 400dp / 298dp / 758dp）。联系人没进列表时不再往下
断言布局，直接以夹具失败红掉（detail 写 `contact_known=False`）。

前置：靶上 App 必须已配对并连上网关。未配对时（重装 / 冷启动后屏上是设置页「未配置」）会话列表、
聊天列一个都画不出来，`contact_known=False` 逐条 FAIL —— 这是**夹具/环境未就绪**，记 SKIP(77) 不判
产品红（M-471；与 device_pad_three_column / device_load_older / device_notification 同口径）。

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_adaptive.py
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import devhost
import ui_staleness  # M-1335：收尾「产品红 vs 判据过时」分流

# gw/ —— 被测树里那个（不是主仓）。清理/登记节点要 import hermeslink_gateway.store；写死主仓
# 路径会在 worktree/lane 里把主仓的网关当被测对象，且沙箱里主仓工作树不在时直接 ImportError。
GW = Path(__file__).resolve().parent.parent

# 共用的设备侧助手（联系人可见性判据只在 device_ui 里实现一份）。
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ui_dump  # noqa: E402
from device_ui import ensure_contact_known, launch_app  # noqa: E402

HOST = devhost.HOST  # "" = 本机 adb；远端由 HERMESLINK_DEV_HOST 指定（见 devhost.py）
PKG = "cd.hermes.hermeslink"
LOGICAL_DENSITY = 160  # px == dp, so every bound below is already a dp reading

# 本门禁灌进会话的正文前缀：用来证明"打开的就是自己造的那个会话"，而不是列表里另一行。
SEED_TEXT = "layout seed line"
# 联系人进列表的等待上限。判据是"profile 出现在 dump 里"，不是睡眠时长：env_repair 后的冷 App
# 要一轮刷新才认新节点（实测 2–10 s，机器忙时更久）。
CONTACT_TIMEOUT = 45.0


class FixtureFailed(RuntimeError):
    """夹具前提不成立（联系人没进列表 / 点开的不是自己的会话）。

    这种红不是布局坏了：拿错会话去量宽度只会得到 column=None，把夹具问题伪装成产品回归。
    所以记录一条 FAIL 后立刻停手，后面的断言一条都不跑。
    """


# The widest container the chat draws is an approval card at 86% of the column; a message bubble is
# 82%. The a11y tree does not say which node is which (both are a Text inside a clickable Box), so the
# gate bounds EVERY text by 86% — still far below a screen-relative layout (≈950dp on this window),
# which is the regression it exists to catch. Measured 2026-10-26: 698dp card text in an 839dp
# column, i.e. the card rule, not a bubble that had escaped its cap.
CONTAINER_FRACTION = 0.86

# Locale-dependent labels, per AGENTS §6.0 (the emulator runs English, the phone Chinese).
NEW_CONV = ("New conversation", "发起新对话")
PICK_TITLE = ("Pick a conversation", "选择一个会话")
TABS = {
    "chats": ("Chats", "会话"),
    "terminal": ("Terminal", "终端"),
    "apps": ("Mini apps", "小应用"),
    "settings": ("Settings", "设置"),
}

results: list[tuple[bool, str]] = []
FAIL_NOTES: list[tuple[str, str]] = []   # (label, detail) of every failed check — 收尾 FAIL 行据此点名
SEEDED_NODE: list[str] = []   # the probe node this run created, deleted in the finally below
READINGS: dict = {}           # 逐条读数：运行器在绿的时候不回显 PASS 行，只有这个文件能引用


def write_artifact() -> str:
    """把读数落一份 JSON（路径同时出现在汇总行里，dashboard 与交接都读得到）。"""
    try:
        out_dir = os.environ.get("HERMESLINK_GATE_ARTIFACTS", "/tmp")
        path = os.path.join(out_dir, f"device_adaptive-{int(time.time())}.json")
        payload = {"passed": sum(1 for ok, _ in results if ok), "total": len(results),
                   "db": devhost.db_name(), "base": devhost.gw_base(), **READINGS}
        with open(path, "w") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
        return path
    except Exception as exc:  # noqa: BLE001 - 读数文件不能盖住门禁结论
        print(f"!! could not write the readings file: {exc}", flush=True)
        return "-"



def check(label: str, ok: bool, detail: str = "") -> None:
    results.append((bool(ok), label))
    if not ok:
        FAIL_NOTES.append((label, detail))
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def ssh(cmd: str, timeout: int = 120) -> str:
    """设备侧命令；本机还是远端由 devhost 决定。"""
    return devhost.shell(cmd, timeout)


def adb(*args: str, timeout: int = 120) -> str:
    return ssh("export PATH=$HOME/android-sdk/platform-tools:$PATH; adb " + " ".join(args), timeout)


class Node:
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

    @property
    def cx(self) -> int:
        return (self.x1 + self.x2) // 2

    @property
    def cy(self) -> int:
        return (self.y1 + self.y2) // 2

    @property
    def label(self) -> str:
        return self.text or self.desc


_LAST_DUMP: list = []   # 最近一次 nodes() 的 DumpResult（空树时 describe() 据此点名原因）
_LAST_FRONT: list[str] = []   # 最近一次读屏/复位时的前台包名（失败读数据此点名 front=）


def nodes() -> list[Node]:
    """Device nodes via the shared multi-strategy reader (`ui_dump.read`).

    这条门禁原来自己拼 `uiautomator dump /sdcard/ui.xml` + `cat`：**没有先删**、也没有任何回退，
    一次失败的 dump（Compose 动画/IME 上滑时 uiautomator 会答 "could not get idle state"）就把
    **上一屏**的 XML 留在盘上，`cat` 读回来当成这一屏 —— 与 A-302 修掉的读屏坑同源。2026-11-16
    受保护扫里 compact「点行不开聊天」/单列判定、expanded/wide「无 840dp 上限」这几条红（读数
    `column=None`）就是这么来的：不是布局坏了，是读到另一屏。`ui_dump.read()` 每次先删候选文件，
    再按 exec-out / 文件+cat / compressed 三种读法取**真的解析出完整树**的那一种；全失败回空树，
    由调用方判「读不到」，绝不把旧的屏当新的。

    空树的另一种来源（2026-11-20 本 lane 复现）：前台被**别的窗口**（系统文件选择器
    `com.google.android.documentsui` 等）盖住，`ui_dump` 读得到树、但里面的 package 不是本 App →
    按 package 过滤后为空。这时断言只会看到「列表里没有这个联系人」，误导成产品红。所以这里把
    最近一次 DumpResult 留档，`describe()` 空树时把「读法 + 前台包名」打出来（读数，不是形容词）。

    A-342 第二棒（前置硬化）：读屏前先 `ensure_app_foreground()`。桌面 launcher / 系统文件选择器
    压在本 App 上时，`ui_dump` 读得到树但里面没有本 App 的 package，过滤后即为空 —— 断言只看到
    「列表里没有这个联系人 / 没有这颗 tab」，把「读到了别的窗口」误报成产品红。读前确认前台是本
    App，是这条门禁稳下来的关键（四条合跑反复红全落在这一层）。
    """
    ensure_app_foreground()
    res = ui_dump.read()
    out = _app_nodes(res)
    if not out:
        # 前台读数（mCurrentFocus）会滞后，或别的窗口盖在 a11y 树上：树里有几十个节点却没有一个
        # 是本 App 的（A-342 复现：medium 开会话阶段 `front=app` 而 `read via file-cat: 35 nodes`
        # 全不是本 App）。`ensure_app_foreground()` 此时以为「已是本 App」什么都不做 —— 主动把本
        # App 的 task 唤到前台再重读，别把别人的屏当这一屏。
        recover_app_foreground()
        res = ui_dump.read()
        out = _app_nodes(res)
    _LAST_DUMP.clear()
    _LAST_DUMP.append(res)
    return out


def _app_nodes(res) -> list[Node]:
    out: list[Node] = []
    for tag in re.findall(r"<node\b[^>]*>", res.xml):
        attrs = dict(re.findall(r'([\w-]+)="([^"]*)"', tag))
        if attrs.get("package") != PKG:
            continue
        out.append(Node(attrs))
    return out


def recover_app_foreground() -> None:
    """前台读数说 app、树里却没有本 App 节点时的补救。

    `am start` 把本 App 的已有 task 唤到前台（不 force-stop，保留会话/输入状态）；这比盲目
    BACK 安全 —— BACK 落在根 Activity（会话列表）上会把 App 退出到桌面。
    """
    launch_app()   # 走 device_ui.launch_app（hl_locale=en 契约）：裸 am start 在中文系统靶上
                   # 会把 App 落回中文界面，bounds 之外的文案断言逐条 NOT-FOUND
    time.sleep(1.5)
    _LAST_FRONT[:] = [focused_pkg()]


def stable_nodes(where: str, tries: int = 6, pause: float = 0.7) -> list[Node]:
    """读到「稳定的一屏」：连续两次 dump 的应用节点数与最深 y 一致才返回。

    为什么：转屏 / 换窗口后 Compose 重组期间，`ui_dump` 可能读到一个**well-formed 但没画完**的
    树（A-342 复现：横屏首读 `content_bottom=180px`，稳定后是 1080px —— 不是布局坏了，是读到了
    没画完的一屏）。有界重试（tries 轮）；始终不稳定就返回最后读到的一屏，交给断言 / 前置判。
    这不是「加长等待掩盖」：稳定后若几何仍不对，断言照样红。
    """
    prev = None
    ns: list[Node] = []
    for _ in range(tries):
        ns = nodes()
        sig = (len(ns), max((n.y2 for n in ns), default=0))
        if prev == sig and ns:
            print(f"      ({where}: screen settled at {len(ns)} nodes after a re-read)", flush=True)
            return ns
        prev = sig
        time.sleep(pause)
    return ns


def has_any(ns: list[Node], labels: tuple[str, ...]) -> bool:
    return any(lbl in (n.text, n.desc) or (lbl and lbl in n.desc) for n in ns for lbl in labels)


def composer(ns: list[Node]) -> Node | None:
    """The chat is open iff the message field is on screen — class-based, locale-free."""
    return next((n for n in ns if n.cls.endswith("EditText")), None)


def density() -> float:
    """px per dp on this device (`wm density` = dpi/160).

    写死像素带是错的：列表行高是设计 token（`Ux.rowMin = 64dp`），同一行在 320dpi 上是
    128px、在 440dpi 上是 176px，而此前的判据写的是 `40..140 px` —— 只要设备密度 ≥ 2.2
    就一条都匹配不上（2026-10-31 实测：1080×2340 @440dpi 的模拟器上 rows=0，屏幕里明明
    有 `m4 · default / 19:13` 这样的行）。所以带子必须由 dp 推导。

    必须读 **Override**：本门禁自己会 `wm density 160` 造小屏，而 `wm density` 同时打印
    `Physical density: 440` 和 `Override density: 160`。取第一个数字拿到的是 440 → 行高带
    变成 121..264px，而 160dpi 下行高 66px，于是每条 check 都 rows=0（2026-11-02 实测，
    三档全红、看起来像布局坏了）。
    """
    raw = adb("shell", "wm density")
    m = re.search(r"Override density: (\d+)", raw) or re.search(r"(\d+)", raw)
    dpi = int(m.group(1)) if m else 160
    return dpi / 160.0


def rail_width(ns: list[Node]) -> float:
    """导航是左侧 rail 时它占的宽度（80dp）；底部条/无导航时为 0。

    列表列的左边界跟着这个数走：有 rail 的窗口里，会话行从 x=80dp 起（本门禁 700dp 与
    1200dp 两档、以及所有横屏手机），写死"贴窗口左边"会让 rows=0 —— 屏幕里明明有行。
    判据用 tab 的 cx，而不是"窗口够不够宽"：底部条的手机上 tab 是横排的，cx 必然大于 80dp。
    """
    d = density()
    labels = {lbl for pair in TABS.values() for lbl in pair}
    tabs = [n for n in ns if n.label in labels]
    if tabs and all(t.cx <= 80 * d for t in tabs):
        return 80 * d
    return 0.0


def rows(ns: list[Node]) -> list[Node]:
    """Conversation rows: clickable, flush with the list column's left edge, list-sized.

    Bubbles are clickable too (long-press), so the x1 filter is what separates a row from a bubble:
    a bubble starts after the timeline's 12dp padding, a row starts at its column's edge (0 without a
    rail, 80dp with one).

    Height band is in dp (44–96dp), not raw pixels — see [density].
    """
    lo, hi = 44 * density(), 96 * density()
    left = rail_width(ns)
    out = []
    for n in ns:
        if not n.clickable or n.x1 > left + 8:
            continue
        if n.w >= 200 and lo <= n.h <= hi:
            out.append(n)
    return out


def content_column(ns: list[Node], edit: Node) -> Node | None:
    """The scrollable that sits directly above the composer and contains it horizontally.

    In a two-pane window there are two scrollers (the list and the messages); the one above the
    composer is the message list, and its width IS the content column.
    """
    best = None
    for n in ns:
        if not n.scrollable:
            continue
        if n.y2 > edit.y1 or n.x1 > edit.cx or n.x2 < edit.cx:
            continue
        if best is None or n.y2 > best.y2:
            best = n
    return best


def widest_text(ns: list[Node], column: Node) -> tuple[int, str]:
    """Widest text drawn inside the column — the visible proxy for 'how wide is a bubble'."""
    wide, sample = 0, ""
    for n in ns:
        if not n.text or n.cls.endswith("EditText"):
            continue
        if n.x1 < column.x1 or n.x2 > column.x2:
            continue
        if n.y1 < column.y1 or n.y2 > column.y2:
            continue
        if n.w > wide:
            wide, sample = n.w, n.text[:24]
    return wide, sample


def restart_app(wait: float = 9.0) -> None:
    adb("shell", "am", "force-stop", PKG)
    launch_app()   # force-stop 后是冷启动：不带 hl_locale=en 的裸 am start 在中文系统靶上
                   # 让 App 落回中文界面（AVD 英文所以「AVD 绿、真机红」）
    time.sleep(wait)
    # force-stop 之后本 App 的 task 被撤下，压在下面的别的窗口（系统文件选择器）可能成为前台，
    # 之后 am start 未必把它压回去 → 读屏读到别人的树。这里确认前台是本 App 再继续。
    ensure_app_foreground()


def set_window(w: int, h: int) -> None:
    """把屏幕覆盖成 w×h / 160dpi 并重启 App，再**校验覆盖真的生效**（不是写完就算）。

    屏幕尺寸是全局状态：前一条门禁（或本门禁上一档）没复位时，后面每条宽度断言读到的都是错的
    宽窄，看起来像布局坏了。所以写完再读回来对一次，不一致就再来一轮；仍不一致 → 前置失败并点名
    （A-342 要求「按该条 assert 的需要把窗口态复位」，与 A-363 的 pad 窗口前置同款）。
    """
    adb("shell", "wm", "size", f"{w}x{h}")
    adb("shell", "wm", "density", str(LOGICAL_DENSITY))
    time.sleep(1.5)
    restart_app()
    want = (w, h, LOGICAL_DENSITY)
    got = current_window()
    if got != want:
        adb("shell", "wm", "size", f"{w}x{h}")
        adb("shell", "wm", "density", str(LOGICAL_DENSITY))
        time.sleep(1.5)
        restart_app()
        got = current_window()
    precondition(f"{w}×{h}: the window override is the target", got == want,
                 f"wm size/density read back {got}, wanted {want}")


def current_window() -> tuple[int, int, int] | None:
    """当前 `wm size` / `wm density` 的**覆盖**值 `(w, h, dpi)`；读不到回 None。

    必须读 Override：本门禁自己会 `wm size/density` 造小屏，`wm density` 同时打印
    `Physical density` 与 `Override density`，取错一个就把「覆盖生效没」判反。
    """
    raw_size = adb("shell", "wm", "size")
    raw_dens = adb("shell", "wm", "density")
    sm = re.search(r"Override size: (\d+)x(\d+)", raw_size) or re.search(r"(\d+)x(\d+)", raw_size)
    dm = re.search(r"Override density: (\d+)", raw_dens) or re.search(r"(\d+)", raw_dens)
    if not sm or not dm:
        return None
    return int(sm.group(1)), int(sm.group(2)), int(dm.group(1))


ROTATION_RE = re.compile(r"mCurrentRotation=ROTATION_(\d+)")


def current_rotation() -> int | None:
    """屏幕当前旋转（度），读 `dumpsys window` 的 `mCurrentRotation`；读不到返回 None。

    实测（本机 emulator-5554，Android 14）：App 在前台时 `settings put user_rotation 1` 之后
    0.3s 该字段即变 `ROTATION_90`，且与同一快照里 `Display{#0 state=ON size=… ROTATION_90}`
    的 display 真实旋转同步翻转；前台换成 launcher（`mCurrentAppOrientation=SCREEN_ORIENTATION_NOSENSOR`）
    时两个字段一起停在 `ROTATION_0` —— 读的是"屏幕真的转没转过去"，不是"settings 写没写进去"。
    """
    m = ROTATION_RE.search(adb("shell", "dumpsys", "window"))
    return int(m.group(1)) if m else None


def wait_rotation(landscape: bool, timeout_s: float = 30.0) -> bool:
    """轮询 `mCurrentRotation` 直到与期望一致；超时返回 False。**不是固定 sleep**。

    旧 `rotate()` 只 `sleep(2.0)` 就 `restart_app()`，没有任何"屏幕真的转过去了"的判据：
    x86 模拟器上 2s 够，m1（arm64 + swiftshader）转屏 + 重组更久，dump 落在旋转完成之前，
    于是两条横屏几何判据读到竖屏底部条（2026-11-10 23:38 m1 实测 `cx=126/401/677/953px`，
    跨度 953 只可能是 1080 宽下的底部条，不是 2340 宽横屏的左 rail）。与 `run_device_gates.sh`
    里"等 boot_completed 而不是 sleep"是同一类修正。
    """
    want = 90 if landscape else 0
    t0 = time.time()
    rot: int | None = None
    while time.time() - t0 < timeout_s:
        rot = current_rotation()
        if rot == want:
            return True
        time.sleep(0.7)
    print(f"      wait_rotation: gave up after {time.time() - t0:.1f}s — wanted ROTATION_{want}, "
          f"last mCurrentRotation read {rot!r}", flush=True)
    return False


def rotate(landscape: bool) -> bool:
    """转屏并**等证据落地**：重启 App → 写 settings → `wait_rotation` → 再 dump 一次确认。

    返回 False = **前置失败**（屏幕没有真的转过去），调用方据此跳过几何断言——这不是布局坏了。

    顺序在 2026-11-11 反转过：旧顺序「写 settings → wait → 重启 → wait」在 m1
    （emulator-5554 / Android 14，00:35 实测）必红——**`am start` 会把 `user_rotation` 重置回 0**
    （手工复现①先 put 再起 App → `mCurrentRotation=ROTATION_0` 且 settings 被清成 0；
    复现②先起 App 再 put → `ROTATION_90`、`user_rotation=1` 保持）。所以先把 App 起起来、
    方向再写进去。x86 模拟器上启动不重置的旧行为不受影响：那里写完 settings 照样立刻转过去。

    转屏必须锁住自动旋转再指方向，否则传感器会掰回去（旧注释里那条坑）。
    `wait_rotation` 成功一次还不够——写完 settings 后再 dump 一次确认仍是目标方向，抓的就是
    "来回抖动"（转过去又掰回来）；不确认就重写 settings 再来，最多 3 轮，全部失败才 False。
    每轮失败都打实测读数（`mCurrentRotation` 与 `settings get system user_rotation`）。
    """
    want_deg = 90 if landscape else 0
    restart_app()
    for attempt in range(1, 4):
        adb("shell", "settings", "put", "system", "accelerometer_rotation", "0")
        adb("shell", "settings", "put", "system", "user_rotation", "1" if landscape else "0")
        settled = wait_rotation(landscape)
        rot = current_rotation()
        if settled and rot == want_deg:
            return True
        ur = adb("shell", "settings", "get", "system", "user_rotation").strip()
        tail = " — rewriting settings" if attempt < 3 else \
               " — precondition failed, NOT a layout problem"
        print(f"      rotate: attempt {attempt}/3 — wanted ROTATION_{want_deg}, "
              f"mCurrentRotation=ROTATION_{rot if rot is not None else '?'}, "
              f"user_rotation={ur!r}{tail}", flush=True)
    return False


def portrait_size() -> tuple[int, int]:
    m = re.search(r"(\d+)x(\d+)", adb("shell", "wm", "size"))
    return (int(m.group(1)), int(m.group(2))) if m else (1080, 2340)


def cutout_rect_landscape() -> tuple[int, int, int, int] | None:
    """刘海在横屏里的矩形（px），由系统报的**竖屏**矩形按 ROTATION_90 换算。

    门禁要断言"最下面那颗 tab 不压在刘海口上"，而 `dumpsys window` 的 insets 只给了
    `[136,0][0,66]` —— 左 136（刘海）+ 底 66（导航条），刘海压底的那一段在 insets 里根本
    不存在（App 侧 `safeDrawing.bottom` 因此只有 66px，齿轮会压到口子上）。所以这里读
    boundingRect 自己转：ROTATION_90 下 (x, y) → (y, W − x)。
    """
    raw = adb("shell", "dumpsys", "display")
    m = re.search(r"cutout DisplayCutout\{.*?boundingRect=\{Bounds=\[(.*?)\]\}", raw, re.S)
    if not m:
        return None
    rects = [tuple(int(v) for v in g) for g in re.findall(
        r"Rect\((-?\d+), (-?\d+) - (-?\d+), (-?\d+)\)", m.group(1))]
    rects = [r for r in rects if r[2] > r[0] and r[3] > r[1]]
    if not rects:
        return None
    px1, py1, px2, py2 = rects[0]
    w_portrait = portrait_size()[0]
    return (py1, w_portrait - px2, py2, w_portrait - px1)


def reset_window() -> None:
    adb("shell", "wm", "size", "reset")
    adb("shell", "wm", "density", "reset")
    time.sleep(1.5)
    restart_app()
    # 复位也要核对：横屏几何按「物理尺寸」推导，若本门禁上一档的 wm 覆盖没被清掉，读到的宽高
    # 和密度全错，横屏断言会以「内容没到底」的形式红（A-342 复现）。读回来确认真的是物理尺寸。
    raw = adb("shell", "wm", "size") + "\n" + adb("shell", "wm", "density")
    precondition("reset: the window override is cleared (physical size/density)",
                 "Override" not in raw, raw.strip().replace("\n", " · "))


def gateway_db_url() -> str:
    """被测网关的库地址（跟着 `HERMESLINK_GW_BASE` 选 env 文件，不写死）。

    走 `devhost.db_url()`：它先读 env 文件、读不到时回退进程环境（A-352 给 `env_value` 加的
    同一条回退）。这里原来自己 `read_text()`，env 文件不可读（lane 沙箱只导出了变量）就直接
    FileNotFoundError —— 上一步「靶丢了 App」之外的第二条夹具红，与产品无关。
    """
    return devhost.db_url()


def register_node(node: str, profile: str) -> None:
    """在网关里登记这个一次性节点（门禁自己造的节点必须自己登记、自己删）。

    必须做：`/api/v1/send` 只认 `known_nodes()` 里的节点，没登记就直接 409
    `{"error": "unknown node '…'"}`。原来这里只 mint 凭据、不建行，于是 30 条 seed **一条都没
    落库**（2026-11-04 实测：`(seed send 0 failed: HTTP Error 409: Conflict)`），会话也从未出现
    在 App 的列表里；门禁量到的其实是列表里另一个恰好很长的会话 —— 单跑 22/22 是这么来的假绿。
    """
    import asyncio

    sys.path.insert(0, str(GW))
    from hermeslink_gateway.store import Store  # noqa: PLC0415

    db_url = gateway_db_url()

    async def _register() -> None:
        store = Store(db_url)
        await store.connect()
        try:
            await store.upsert_node(node, "test", [profile])
        finally:
            await store.close()

    asyncio.run(_register())


def seed_long_chat(n: int = 30) -> tuple[str, str]:
    """Make the newest conversation long enough that its timeline can scroll.

    `content_column()` measures the timeline through the a11y `scrollable` node, and Compose only
    exposes that when the content overflows the viewport. On a staging gateway whose newest chat held
    a single message, every width mode measured `column=None` (2026-11-04, reproduced in isolation);
    the same chat reported `scrollable` at [0,103][400,696] once 30 messages were in it. Seeding here
    keeps the reading about layout instead of about whatever history the gateway happens to hold.

    Returns (node, profile) so the caller can both open *this* conversation and delete it afterwards.
    """
    stamp = int(time.time())
    node, profile = f"adaptive-node-{stamp}", f"adaptive-{stamp}"
    register_node(node, profile)                     # 节点行：不登记 send 会 409 unknown node
    base = os.environ.get("HERMESLINK_GW_BASE", "http://127.0.0.1:9890").rstrip("/")
    token = devhost._app_token()
    sent = 0
    for i in range(n):
        body = json.dumps({"node": node, "profile": profile, "text": f"{SEED_TEXT} {i:02d}",
                           "msg_id": f"layout-{stamp}-{i}"}).encode()
        req = urllib.request.Request(base + "/api/v1/send", data=body, method="POST")
        req.add_header("Authorization", "Bearer " + token)
        req.add_header("Content-Type", "application/json")
        try:
            urllib.request.urlopen(req, timeout=15).read()
            sent += 1
        except urllib.error.HTTPError as exc:
            print(f"      (seed send {i} failed: HTTP {exc.code} "
                  f"{exc.read().decode('utf-8', 'replace')[:120]})", flush=True)
            break
        except Exception as exc:  # noqa: BLE001
            print(f"      (seed send {i} failed: {exc})", flush=True)
            break
    print(f"      (seeded {sent}/{n} messages into {node}/{profile})", flush=True)
    READINGS["seed"] = {"node": node, "profile": profile, "sent": sent, "asked": n}
    if sent < n:
        # 没有这 n 条，时间线不会溢出、没有 scrollable 节点可量 —— 后面每条宽度断言都会是
        # column=None。这是夹具红，不是布局红。
        check("the seed conversation is long enough to scroll", False,
              f"only {sent}/{n} seed messages landed — the timeline cannot overflow")
        raise FixtureFailed("seed")
    return node, profile


def cleanup_seed(node: str) -> None:
    """删掉本门禁自造的节点 / 会话 / 消息（跑器里每跑一次就多一条 adaptive-* 联系人）。

    失败只打印，不改判定：这是清理，不是被测行为。库名跟着被测网关（devhost.gw_env_file），
    不写死 —— 门禁已经改指 staging，写死清理会去删生产。
    """
    try:
        import asyncio

        sys.path.insert(0, str(GW))
        from hermeslink_gateway.store import Store  # noqa: PLC0415

        db_url = gateway_db_url()

        async def _drop() -> None:
            store = Store(db_url)
            await store.connect()
            try:
                async with store.pool.acquire() as conn:
                    for sql in ("DELETE FROM messages WHERE node_id = $1",
                                "DELETE FROM profiles WHERE node_id = $1",
                                "DELETE FROM nodes WHERE node_id = $1"):
                        await conn.execute(sql, node)
            finally:
                await store.close()

        asyncio.run(_drop())
        print(f"      cleanup: {node} messages + profile + node deleted", flush=True)
    except Exception as exc:  # noqa: BLE001
        print(f"      !! cleanup of {node} failed: {exc}", flush=True)


def has_seed(ns: list[Node]) -> bool:
    """Is one of OUR seeded rows on screen? The chat's identity, not just "some chat is open"."""
    return any(SEED_TEXT in n.text for n in ns)


def chat_ready(ns: list[Node], edit: Node | None) -> bool:
    """The pane really shows OUR seeded chat: composer + seed text inside the measured chat column.

    只判「有 EditText 且树里有 seed 文本」会假绿：两栏布局里**列表行的预览**就印着 seed 文本
    （`… · adaptive-…` 那行的预览就是 `layout seed line 29`），列表的搜索框也可能是 EditText。
    所以 seed 文本必须落在 `content_column`（会话时间线）的范围里，且该时间线在列表列右侧 —— 这
    正是后面宽度断言要量到的那一列。A-342 合跑复现：expanded「column not read」，其实点开的不是
    本门禁的会话（列表预览冒充了「会话已打开」）。
    """
    if edit is None or not has_seed(ns):
        return False
    col = content_column(ns, edit)
    if col is None:
        return False
    row_right = max((r.x2 for r in rows(ns)), default=0)
    if row_right and col.x1 < row_right - 8:   # 两栏：时间线必须在列表列右边
        return False
    return any(SEED_TEXT in n.text and col.x1 <= n.x1 and n.x2 <= col.x2 for n in ns)


def profile_on_screen(profile: str) -> bool:
    return any(profile in n.text or profile in n.desc for n in nodes())


def contact_known(profile: str, tag: str, timeout: float = CONTACT_TIMEOUT) -> bool:
    """Wait until the app's conversation list really carries this probe contact.

    Why: the runner force-stops the app before every gate (env_repair), and this gate seeds a node
    *after* it starts — so on the first dump the list is still the old one. Tapping then lands on
    whatever row happens to be first; measured 2026-11-04 in a full sweep: 15/18 with all three width
    checks reading `column=None`, because the tapped chat had 1–2 messages and its timeline never
    overflowed (no `scrollable` node to measure). Standalone the same code was 22/22.

    The judgement is "the profile appears in the dump" (with an explicit Refresh between polls), not
    a longer sleep. If the in-app Refresh still does not bring it in, ONE app restart is allowed —
    a bounded retry, not an open-ended wait.
    """
    ensure_app_foreground()                     # 别的窗口盖住本 App 时先拉回来，否则读屏读到别人
    t0 = time.time()
    known = ensure_contact_known(profile, timeout=timeout * 0.6)
    if not known:
        print(f"      {tag}: not listed after the refreshes — restarting the app once", flush=True)
        restart_app(wait=6.0)
        deadline = time.time() + timeout * 0.4
        while time.time() < deadline and not known:
            known = profile_on_screen(profile)
    print(f"      {tag}: contact_known={known} in {time.time() - t0:.1f}s", flush=True)
    READINGS.setdefault("contact_known", {})[tag] = {
        "known": known, "seconds": round(time.time() - t0, 1)}
    return known


def refresh_list() -> bool:
    """Tap the list's Refresh (content-desc) once and wait for a fresh screen."""
    btn = next((n for n in nodes() if n.desc == "Refresh"), None)
    if btn is None:
        return False
    adb("shell", "input", "tap", str(btn.cx), str(btn.cy))
    time.sleep(2.5)
    return True


def fold_decision_panel() -> bool:
    """Fold the pad's docked decision panel so the two-pane chat column can be measured (A-419).

    A-419 made the panel dock as a THIRD column by default on a wide pad, so entering a conversation
    at 1200/1600dp now shrinks the chat pane by ~320dp. THIS gate measures the LIST|CHAT two-pane
    width (its own subject is the adaptive breakpoints), so the panel is folded first; the panel's
    default-on-entry behaviour is device_pad_three_column's subject, not this one. Tapping the
    panel's 关闭决策面板 is a no-op when it is already collapsed; returns whether it was open.
    """
    was_open = any(n.text == "决策面板" or n.desc == "关闭决策面板" for n in nodes())
    for _ in range(4):
        btn = next((n for n in nodes() if n.desc == "关闭决策面板"), None)
        if btn is None:
            break
        adb("shell", "input", "tap", str(btn.cx), str(btn.cy))
        time.sleep(1.2)
    return was_open


def open_seeded_chat(profile: str, tag: str) -> Node:
    """Confirm the contact, tap ITS row, and prove the opened chat is the seeded one.

    Three separate things are asserted here, each with a bounded wait (≤3 rounds):
      1. contact_known — the profile is in the list; otherwise this is a fixture failure, and the
         layout assertions below are skipped rather than run against the wrong conversation;
      2. the row is drawn — one explicit Refresh is allowed (contact known but list not painted);
      3. identity — the chat's正文 carries `layout seed line`, so a wrong row cannot be measured.
    """
    if not contact_known(profile, tag):
        check(f"{tag}: the app knows the seeded contact before its row is tapped", False,
              f"contact_known=False after {CONTACT_TIMEOUT:.0f}s — the list never showed "
              f"{profile!r}; " + describe(nodes()))
        raise FixtureFailed(tag)

    for attempt in range(1, 4):
        ensure_app_foreground()             # 点行前确认 App 在前台：点按落在别人身上 = 打错会话
        hit = next((n for n in stable_nodes(f"{tag}: row") if profile in n.text or profile in n.desc),
                   None)
        if hit is not None:
            adb("shell", "input", "tap", str(hit.cx), str(hit.cy))
        for _ in range(6):
            time.sleep(1.5)
            ns = stable_nodes(f"{tag}: chat")
            edit = composer(ns)
            if chat_ready(ns, edit):
                return edit
            if edit is not None and not has_seed(ns):
                print(f"      ({tag}: opened a chat without the seeded rows — backing out)", flush=True)
                adb("shell", "input", "keyevent", "4")
                time.sleep(1.5)
                break
            # 有 EditText 且树里有 seed，但时间线还量不到（或量到的是列表列）→ 继续有界等，
            # 不当成「已开成会话」：直接返回就会让后面的断言拿列表当会话列。
        if attempt < 3:
            print(f"      ({tag}: row not drawn yet — refreshing the list (round {attempt}))", flush=True)
            refresh_list()

    # 「读到空 / 读到桌面」是前置问题，不是「开不了会话」的产品问题 —— 分开点名（A-342）。
    ns = stable_nodes(f"{tag}: final")
    if last_front_kind() != "app" or not ns:
        precondition(f"{tag}: the App is on screen while opening the seeded chat", False, describe(ns))
    check(f"{tag}: the seeded conversation can be opened", False,
          f"contact_known=True but no chat with {SEED_TEXT!r} opened in 3 rounds; " + describe(ns))
    raise FixtureFailed(tag)


_FOCUS_PKG_RE = re.compile(r"mCurrentFocus=Window\{\S+ \S+ ([^/}\s]+)")


def focused_pkg() -> str:
    """前台窗口的包名（`dumpsys window` 的 mCurrentFocus）；读不到回空串。"""
    m = _FOCUS_PKG_RE.search(adb("shell", "dumpsys", "window"))
    return m.group(1) if m else ""


def front_kind(pkg: str = "") -> str:
    """前台是哪一类：app / launcher（桌面）/ other:<pkg> / unknown（读不到窗口）。

    判据要把「读不到 / 读到别的窗口」与「产品没通过」分开点名，所以给可读分类，而不是只说
    「不在前台」—— 与 A-363（device_decision_panel）同一口径。
    """
    pkg = pkg or focused_pkg()
    if not pkg:
        return "unknown"
    if pkg == PKG:
        return "app"
    if "launcher" in pkg:
        return "launcher"
    return f"other:{pkg}"


def last_front_kind() -> str:
    """最近一次读屏/复位时的前台分类（用缓存，不再跑一次 `dumpsys window`）。"""
    return front_kind(_LAST_FRONT[-1] if _LAST_FRONT else "")


def front_desc() -> str:
    """前台点名 `front=<pkg>(<kind>)`，失败读数第一条就是这个 —— 一眼分出「前置」还是「产品」。"""
    pkg = _LAST_FRONT[-1] if _LAST_FRONT else focused_pkg()
    return f"front={pkg or '?'}({front_kind(pkg)})"


def ensure_app_foreground(rounds: int = 4) -> bool:
    """前台不是本 App 时把它拉回前台（有界）；返回最终前台是否本 App，并把读到的前台记进
    `_LAST_FRONT`（`describe()` / `front_desc()` 据此点名）。

    只在**前台确实是别的窗口**（桌面 launcher / 系统文件选择器 `com.google.android.documentsui`
    等 / 别的包）时动作：BACK 关掉那个窗口 + `am start` 把本 App 的已有 task 带回前台（不
    force-stop，面板/输入状态保留）。前台已是本 App 就什么都不做，不引入等待。

    `unknown`（`dumpsys window` 读不到 mCurrentFocus）时**不动手**，只等下一轮：读不到窗口不等于
    读到了别人，盲目 BACK+重启会把正在打开的会话打掉。这种情况交给调用方按「读不到窗口」报前置失败。

    A-342 的「读不到」全在这一层复发（合跑时前一条门禁留下桌面/文件选择器，`am start` 未必把被压住
    的 App 顶回前台，而读屏/点按前不确认前台就把「读到别人的屏」当成了产品红）。
    """
    last = ""
    for _ in range(rounds):
        last = focused_pkg()
        kind = front_kind(last)
        if kind == "app":
            _LAST_FRONT[:] = [last]
            return True
        if kind == "unknown":
            time.sleep(0.5)
            continue
        adb("shell", "input", "keyevent", "4")          # 关掉那个前台窗口（不是本 App）
        time.sleep(1.0)
        launch_app()   # 同上：唤回本 App 也走 hl_locale=en 契约（幂等，见 launch_app）
        time.sleep(2.0)
    last = focused_pkg()
    _LAST_FRONT[:] = [last]
    return front_kind(last) == "app"


def describe(ns: list[Node]) -> str:
    """失败读数：前台点名 + 屏内容。

    「读不到」必须一眼能分出是「判据前置问题」（前台=桌面/别的窗口）还是「产品行为问题」——
    所以 `front=` 永远打在最前，空树再把读法/前台包名接上。与 A-363 同口径。
    """
    labels = [n.label for n in ns if n.label][:16]
    if labels:
        return f"{front_desc()} on screen: " + " / ".join(labels)
    why = _LAST_DUMP[-1].explain() if _LAST_DUMP else "no dump read"
    return f"{front_desc()} on screen: <none> · {why}"


def precondition(label: str, ok: bool, detail: str = "") -> None:
    """一条**前置**断言：读不到 / 复位不成时红，label 里带 `(precondition)`。

    与产品断言分开记 —— 红的时候一眼看出是「判据前置问题」还是「产品行为问题」（A-342 要求）。
    不通过即抛 FixtureFailed，后续产品断言不再拿坏状态去量（避免把前置问题伪装成布局回归）。
    """
    check(f"{label} (precondition)", ok, detail)
    if not ok:
        raise FixtureFailed(f"precondition: {label}")


def require_app_readable(where: str, ns: list[Node]) -> None:
    """本段读数只有在「App 真的在前台且读到了它的树」时才成立；否则前置红并停手。

    「读不到」（前台是桌面 / 别的包，或按 package 过滤后空树）不是产品没通过 —— 报成前置失败并
    点名（front=…、读法）。停手是防止后续产品断言拿空屏去量宽窄、把前置问题伪装成布局回归
    （正是 A-342 三条 `rows=0` / `composer=False` 的来源）。
    """
    if last_front_kind() != "app" or not ns:
        precondition(f"{where}: the App is on screen and its tree is readable", False, describe(ns))


def wait_column(ns: list[Node], edit: Node, where: str,
                timeout: float = 10.0) -> tuple[list[Node], Node | None]:
    """开完会话后**有界**等时间线可量（`content_column` 拿到 scrollable），返回 `(ns, column)`。

    不是放宽阈值、也不是「加长等待掩盖」：只是等刚打开的会话把时间线布局出来（A-363 同款
    `wait_column`）。超时仍拿不到 → 调用方报前置失败并点名（哪一列、front=…、读法），不当成
    布局断言失败。返回的 `ns` 是最后读到列的那一屏，供 `widest_text` 复用。
    """
    deadline = time.time() + timeout
    while True:
        col = content_column(ns, edit) if edit is not None else None
        # 两栏布局里列表也是可滚的：必须确认量到的列在列表列**右边**，否则抓的是列表而不是会话。
        if col is not None:
            row_right = max((r.x2 for r in rows(ns)), default=0)
            if row_right and col.x1 < row_right - 8:
                col = None
        if col is not None and last_front_kind() == "app":
            return ns, col
        if time.time() >= deadline:
            return ns, None
        time.sleep(0.7)
        ns = nodes()
        edit = composer(ns) or edit


def run() -> int:
    # The timeline is only measurable when it can scroll (see seed_long_chat): seed first, then let
    # set_window's restart pick the new chat up as the newest row.
    node, profile = seed_long_chat()
    SEEDED_NODE.append(node)

    # ---- compact: the phone layout must be untouched -------------------------------
    set_window(400, 800)
    ns = stable_nodes("compact")
    require_app_readable("compact", ns)
    list_ok = has_any(ns, NEW_CONV)
    check("compact 400×800: the chat list is on screen", list_ok and len(rows(ns)) >= 1,
          f"rows={len(rows(ns))} · {describe(ns)}")
    # 反方向也钉一条：手机竖屏必须是底部条。横屏改 rail 时最容易顺手把 rail 也塞进竖屏，
    # 那会在 393dp 高度上再吃掉 80dp 宽度（列表列变窄 20%）。
    bar_tabs = [n for n in ns if n.label in {lbl for pair in TABS.values() for lbl in pair}]
    check("compact: the nav is a bottom bar, not a rail",
          bool(bar_tabs) and all(t.cy > 800 * 0.75 for t in bar_tabs),
          " · ".join(f"{t.label!r}.cy={t.cy}px" for t in bar_tabs) or "no tab labels")
    check("compact: no composer while only the list is shown", composer(ns) is None)

    open_seeded_chat(profile, "compact")
    ns = stable_nodes("compact open")
    require_app_readable("compact", ns)
    edit = composer(ns)
    check("compact: tapping a row opens the chat", edit is not None, describe(ns))
    check("compact: the list is gone once the chat is open (single column)",
          not has_any(ns, NEW_CONV))
    if edit is not None:
        ns, col = wait_column(ns, edit, "compact")
        precondition("compact: the chat column is measurable", col is not None,
                     f"column not read · {describe(ns)}")
        check("compact: the chat uses the whole window", col.w >= 380, f"column={col.w}dp of 400")
        READINGS.setdefault("columns", {})["compact"] = col.w
        wide, sample = widest_text(ns, col)
        cap = CONTAINER_FRACTION * col.w
        check("compact: nothing in the chat is wider than the column's container rule",
              wide <= cap + 8, f"widest={wide}dp cap={cap:.0f}dp · {sample!r}")

    # ---- medium: order-of-magnitude foldable inner screen ---------------------------
    set_window(700, 1400)
    ns = stable_nodes("medium")
    require_app_readable("medium", ns)
    check("medium 700×1400: nothing selected yet — the list plus an empty pane",
          has_any(ns, NEW_CONV) and has_any(ns, PICK_TITLE) and composer(ns) is None,
          describe(ns))
    open_seeded_chat(profile, "medium")
    ns = stable_nodes("medium open")
    require_app_readable("medium", ns)
    edit = composer(ns)
    rs = rows(ns)
    check("medium: list and chat are on screen at the same time (two panes)",
          edit is not None and has_any(ns, NEW_CONV) and len(rs) >= 1,
          f"rows={len(rs)} composer={edit is not None}")
    if rs:
        widest_row = max(r.w for r in rs)
        check("medium: the list keeps a fixed column (≤360dp), not the whole window",
              widest_row <= 368, f"widest row={widest_row}dp of 700")
    if edit is not None:
        ns, col = wait_column(ns, edit, "medium")
        precondition("medium: the chat column is measurable", col is not None,
                     f"column not read · {describe(ns)}")
        # 700 − 80 (rail) − 320 (list) = 300dp pane; a screen-relative chat would be ~700.
        # 带子随 rail 一起算：medium 档在 600dp 以上本来就有左侧导航（导航占 80dp）。
        check("medium: the chat column is the pane, not the window",
              285 <= col.w <= 340,
              f"column={col.w}dp (700 − 80 rail − 320 list = 300)")
        READINGS.setdefault("columns", {})["medium"] = col.w
        wide, sample = widest_text(ns, col)
        check("medium: nothing in the chat is wider than the pane's container rule",
              wide <= CONTAINER_FRACTION * col.w + 8,
              f"widest={wide}dp cap={CONTAINER_FRACTION * col.w:.0f}dp · {sample!r}")

    # ---- expanded: tablet ----------------------------------------------------------
    set_window(1200, 1600)
    ns = stable_nodes("expanded")
    require_app_readable("expanded", ns)
    check("expanded 1200×1600: two panes before anything is picked",
          has_any(ns, NEW_CONV) and has_any(ns, PICK_TITLE), describe(ns))
    open_seeded_chat(profile, "expanded")
    # A-419: the wide pad docks the decisions panel by default; fold it so the CHAT column is the
    # pane again (this cell measures the pane, not the panel).
    fold_decision_panel()
    ns = stable_nodes("expanded open")
    require_app_readable("expanded", ns)
    edit = composer(ns)
    rs = rows(ns)
    check("expanded: list and chat are on screen together", edit is not None and len(rs) >= 1,
          f"rows={len(rs)} composer={edit is not None}")
    if edit is not None:
        ns, col = wait_column(ns, edit, "expanded")
        precondition("expanded: the chat column is measurable", col is not None,
                     f"column not read · {describe(ns)}")
        check("expanded: the chat column fills the pane (no 840dp cap)",
              700 <= col.w <= 848,
              f"column={col.w}dp (1200 − rail − list)")
        READINGS.setdefault("columns", {})["expanded"] = col.w
        rs = rows(ns)
        left_gap = col.x1 - (max((r.x2 for r in rs), default=0))
        right_gap = 1200 - col.x2
        check("expanded: the column is flush with the pane, not centred",
              left_gap <= 8 and right_gap <= 8,
              f"gaps left={left_gap}dp right={right_gap}dp")
        wide, sample = widest_text(ns, col)
        check("expanded: content is measured against the column, not the tablet",
              wide <= CONTAINER_FRACTION * col.w + 8,
              f"widest text={wide}dp cap={CONTAINER_FRACTION * col.w:.0f}dp · {sample!r}")
        print(f"      readings: column={col.w}dp window=1200dp rows={len(rs)} "
              f"widest_text={wide}dp", flush=True)

    # ---- wide: 1600dp — where the old 840dp content cap used to bite ----------------
    # 1200dp 的 pane 只有 ~760dp，旧上限从未触发；这一档才是"取消上限"的实证：
    # 1600 − 80 rail − 360 列表 − 1 分隔线 ≈ 1159dp，旧实现会停在 840dp 并居中。
    set_window(1600, 1200)
    open_seeded_chat(profile, "wide")
    # A-419: folded on entry (the panel docks by default on a wide pad) — same reason as `expanded`.
    fold_decision_panel()
    ns = stable_nodes("wide open")
    require_app_readable("wide", ns)
    edit = composer(ns)
    rs = rows(ns)
    check("wide 1600×1200: list and chat are on screen together",
          edit is not None and len(rs) >= 1,
          f"rows={len(rs)} composer={edit is not None}")
    if edit is not None:
        ns, col = wait_column(ns, edit, "wide")
        precondition("wide: the chat column is measurable", col is not None,
                     f"column not read · {describe(ns)}")
        check("wide: the chat column fills the pane instead of stopping at 840dp",
              1050 <= col.w <= 1180,
              f"column={col.w}dp (1600 − 80 rail − 360 list = 1160; old cap 840)")
        READINGS.setdefault("columns", {})["wide"] = col.w
        rs = rows(ns)
        left_gap = col.x1 - (max((r.x2 for r in rs), default=0))
        right_gap = 1600 - col.x2
        check("wide: no centring — the column is flush with the pane",
              left_gap <= 8 and right_gap <= 8,
              f"gaps left={left_gap}dp right={right_gap}dp")
        wide, sample = widest_text(ns, col)
        check("wide: content is measured against the pane, not a 840dp reading column",
              wide <= CONTAINER_FRACTION * col.w + 8,
              f"widest text={wide}dp cap={CONTAINER_FRACTION * col.w:.0f}dp · {sample!r}")
        print(f"      readings: column={col.w}dp window=1600dp rows={len(rs)} "
              f"widest_text={wide}dp", flush=True)


    # ---- landscape phone: the nav must live in the width the rotation added --------
    # 339 把横屏手机改成底部条，owner 当场否掉（"可操作面积大打折扣"）：851×393dp 里被拿走
    # 80dp 高度。这一档只断言几何，不看"有没有 rail 这个词"：
    #   1) 四颗 tab 都在左边一条竖带里；
    #   2) 底部带里出现的 tab 必须属于竖栏（339 的四个文字在 926..970px 且 cx 散布到
    #      401/677/953px，就是这条带；Rail 末项锚在栏底、落进带内但 cx 仍在竖栏里，不算）；
    #   3) 内容能用到底部那条带（339 的列表止于 926px）；
    #   4) 最下面那颗不压在左下角刘海上。
    reset_window()
    rotated = rotate(landscape=True)
    rot = current_rotation()
    size_readout = adb("shell", "wm", "size").strip()
    rot_ok = rotated and rot == 90
    check("landscape: the display really rotated", rot_ok,
          f"mCurrentRotation=ROTATION_{rot if rot is not None else '?'} · {size_readout}")
    READINGS["rotation_landscape"] = {"precondition_ok": rot_ok, "mCurrentRotation": rot,
                                      "wm_size": size_readout}
    if not rot_ok:
        # 前置失败，不是布局坏：屏幕根本没转过去时，几何判据读到的永远是竖屏底部条，
        # 只会把"取样太早"伪装成两条布局回归（2026-11-10 的 24/26 就是这么红的）。
        print("      landscape: geometry assertions SKIPPED — the display never really rotated "
              "(precondition failure above), not a layout regression", flush=True)
    else:
        ensure_app_foreground()                 # 转屏后前台被别的窗口接管的话先拉回来（见其 docstring）
        ns = stable_nodes("landscape")
        require_app_readable("landscape", ns)   # 空树/非前台是前置问题，不拿别人的屏判几何
        w_px, h_px = portrait_size()[::-1]      # landscape: the long side is the width
        d = density()
        rail_w = 80 * d                          # NavigationRail 的固定宽度
        found = {k: next((n for n in ns if n.label in labels), None) for k, labels in TABS.items()}
        check("landscape: all four tabs are on screen", all(found.values()), describe(ns))
        check("landscape: every tab sits in the left rail, not in a bottom bar",
              all(t is not None and t.cx <= rail_w for t in found.values()),
              " · ".join(f"{k}.cx={t.cx if t else None}px (rail≤{rail_w:.0f})"
                         for k, t in found.items()))
        bar_top = h_px - 80 * d
        band_detail = " · ".join(
            f"{k}: label={t.label!r} y1={t.y1}px cx={t.cx}px" if t is not None
            else f"{k}: absent" for k, t in found.items())
        check("landscape: no tab label in the band the bottom bar would occupy",
              all(t is not None and (t.y1 < bar_top or t.cx <= rail_w) for t in found.values()),
              f"band starts at {bar_top:.0f}px of {h_px}px · {band_detail}")
        content_bottom = max((n.y2 for n in ns if n.x1 > rail_w and n.text), default=0)
        check("landscape: content reaches the band the old bottom bar occupied",
              content_bottom >= h_px - 24 * d,
              f"content_bottom={content_bottom}px of {h_px}px (339 measured 926)")
        cut = cutout_rect_landscape()
        bottom_tab = max((t for t in found.values() if t is not None), key=lambda t: t.y2, default=None)
        if cut is None:
            precondition("landscape: the cutout rect is readable from the display", False,
                         "dumpsys display has no boundingRect")
        elif bottom_tab is not None:
            overlaps = (bottom_tab.x1 < cut[2] and bottom_tab.x2 > cut[0]
                        and bottom_tab.y1 < cut[3] and bottom_tab.y2 > cut[1])
            check("landscape: the lowest tab clears the bottom-corner cutout", not overlaps,
                  f"tab={bottom_tab.label!r} y={bottom_tab.y1}..{bottom_tab.y2}px "
                  f"x={bottom_tab.x1}..{bottom_tab.x2}px cutout={cut}")
        print(f"      readings: landscape {w_px}×{h_px}px rail≤{rail_w:.0f}px "
              f"content_bottom={content_bottom}px cutout={cut}", flush=True)
    rotate(landscape=False)

    passed = sum(1 for ok, _ in results if ok)
    if passed == len(results):
        return 0
    # M-1335：失败先分流。本门禁的定位锚点 = tab 标签 + New conversation + Pick a conversation
    # （中英候选各成一组）。**每一组**的候选句都已不在当前 app UI 源 → 功能已删/改名而判据没
    # 同步 → 判据疑似过时，按 SKIP(77) 前置不成立口径交回并点名；任一组还有文案活在 app 源里
    # 而屏幕没有 = 真回归，照红（判据不放宽）。
    groups = [tuple(TABS[k]) for k in TABS] + [tuple(NEW_CONV), tuple(PICK_TITLE)]
    gone = [g for g in groups if ui_staleness.group_gone(g)]
    if len(gone) == len(groups):
        ui_staleness.report_stale("device_adaptive", gone)
        return 77
    return 1


def app_linked_probe(deadline_s: float = 15.0) -> str:
    """冷启动 App 并读它自己打出的 `endpoint …` logcat 行；返回 '' = 它没有连任何网关。

    靶上 App 未配对时（重装 / 冷启动停在设置页「未配置」）从不拨号：没有 endpoint 行，会话列表、
    聊天列一个都画不出来，`open_seeded_chat` 的 `contact_known=False` 会把**夹具/环境未就绪**读成
    布局回归（#480 的五次红就是这个形状：`front=cd.hermes.hermeslink(app) on screen: … 未配置 …`）。
    这是前置不成立，不是产品缺陷（M-471），由 [main] 转成 SKIP(77)。先 `logcat -c` 清窗口：旧会话
    的 endpoint 行会在重装后残留，把「未配对」误读成「已连接」（与 device_notification /
    device_pad_three_column 同口径）。只报读数、不判红绿。
    """
    adb("shell", "logcat", "-c")
    adb("shell", "am", "force-stop", PKG)
    time.sleep(1.0)
    launch_app()   # 冷启动走 hl_locale=en 契约（同 launch_app；原先此处手拼同一 extra）
    deadline = time.time() + deadline_s
    ep = ""
    while time.time() < deadline:
        ep = devhost.app_endpoint()
        if ep:
            break
        time.sleep(1.5)
    return ep


def main() -> int:
    """Run the checks; a fixture failure stops the gate instead of judging layout from a bad state."""
    # 靶丢了 APK 时先报环境类 FAIL（见 devhost.require_app_installed），别把空屏当布局回归。
    if not devhost.require_app_installed():
        return 1
    # 网关夹具 env 读不到（app token / DB）：旧版 require_gateway_env() 打一条 FAIL 返回 1，账本读成
    # 产品红（judged nothing；M-471 禁止 —— 夹具/工具故障不许读成产品红）。按 runner 约定 SKIP(77)，
    # 与 device_pad_three_column / device_load_older / device_notification 同口径。
    if not devhost.env_value("HERMESLINK_APP_TOKEN") or not devhost.env_value("HERMESLINK_DB_URL"):
        print("SKIP  the gateway fixture env is available — 环境未配置：HERMESLINK_APP_TOKEN / "
              "HERMESLINK_DB_URL 读不到；夹具/环境未就绪，不判产品红"
              "（见 devhost.require_gateway_env / infra runbook staging.md）", flush=True)
        return 77
    # 前置：靶 App 必须已配对并连上网关（夹具/环境未就绪 → SKIP(77)，不判产品红；M-471）。未配对时
    # 屏上是设置页「未配置」，会话列表 / 聊天列一个都画不出来，`contact_known=False` 会把「靶没配好」
    # 读成产品红（#480：`front=cd.hermes.hermeslink(app) on screen: … 未配置 …`）。
    if not app_linked_probe():
        print("SKIP  the target app is linked to a gateway — 靶上 App 未连上网关（未配对 / 未链接）："
              "设备日志里没有任何 endpoint 行；属夹具/环境未就绪，不判产品红"
              "（先 prepare_device 重配靶）", flush=True)
        return 77
    try:
        return run()
    except FixtureFailed as exc:
        print(f"      (fixture stopped the gate at {exc!r}: layout is NOT judged from this state)",
              flush=True)
        return 1


if __name__ == "__main__":
    code = 1
    try:
        code = main()
    finally:
        # The window override is global device state: leaving it behind fails every later gate in a
        # way that looks like a layout regression.
        try:
            reset_window()
            print("display reset to physical size/density", flush=True)
        except Exception as e:  # noqa: BLE001
            print(f"!! could not reset the display: {e}", flush=True)
        try:
            # Rotation is device state too: a gate that leaves the phone in landscape makes every
            # later gate's "bottom bar" / "top bar" reading wrong.
            adb("shell", "settings", "put", "system", "user_rotation", "0")
            adb("shell", "settings", "put", "system", "accelerometer_rotation", "1")
            print("rotation reset to portrait", flush=True)
        except Exception as e:  # noqa: BLE001
            print(f"!! could not reset the rotation: {e}", flush=True)
        # 自己造的东西自己删：每跑一次就多一条 adaptive-* 联系人，会话列表越长越容易点错行。
        for seeded in SEEDED_NODE:
            cleanup_seed(seeded)
        # SKIP(77)：本体没跑断言（靶未配对环境未就绪），**不打印 `x/y passed`** 收尾行。设备壳
        # （device_gate_shell.sh）先认 `x/y passed` 再看 SKIP；打了它就把 SKIP 短路顶掉、按
        # `rc==0` 判 —— rc=77≠0 → 记红（读成产品红）。SKIP 时只留 main 打的那条 SKIP 行，壳才按
        # runner 约定记 skip 不计红（#338，与 device_pad_three_column / device_load_older 同口径）。
        if code != 77:
            # The total goes AFTER the reset line: record_gate.py takes the last line as the summary,
            # and "reset to physical size" as a summary hides whether the gate actually passed.
            passed = sum(1 for ok, _ in results if ok)
            # 红的时候账本只留「最后一条 PASS/FAIL 的 detail」（hlopd 对 check run 的口径），所以这里
            # 补一条把**所有失败标号**列出来的收尾 FAIL 行 —— 下一次不必翻整份日志就知道红在哪。
            if passed != len(results):
                bad = [lbl for ok, lbl in results if not ok]
                print(f"FAIL verdict — {len(bad)} assertion(s) failed: " + " | ".join(bad), flush=True)
                # 账本只留最后一条 PASS/FAIL 的 detail：把每条失败的 detail（含 front=…）都带出来，
                # 下一班一眼分清「判据前置」与「产品行为」。
                for lbl, det in FAIL_NOTES:
                    print(f"FAIL detail — {lbl} :: {det or '(no detail)'}", flush=True)
            art = write_artifact()
            print(f"{passed}/{len(results)} passed  readings={art}", flush=True)
    sys.exit(code)
