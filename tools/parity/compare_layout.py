#!/usr/bin/env python3
"""Android 真机 ↔ macOS 的版式并排对照（M-2e）。

它回答的问题只有一个：**同一逻辑宽度下，两端的栏宽/行高/气泡/内边距差多少**。
不是"看起来像"，是拿两棵控件树的真实 frame 相减。

数据来源（两边都是运行时读数，不看源码常量）：

  Android  `adb shell uiautomator dump` 的 XML（横屏；px ÷ (density/160) = dp）
  macOS    `~/bin/hl-ax dump 20` 的辅助功能树（pt）

用法：

    python3 tools/parity/compare_layout.py --width 800
    python3 tools/parity/compare_layout.py --width 840 --mac-window 840
    python3 tools/parity/compare_layout.py --width 800 --android-only
    python3 tools/parity/compare_layout.py --width 800 --android-dump /tmp/a.xml --android-density 478 \
        --mac-dump /tmp/ax.txt

读数口径（两端同名同义）：

    窗口宽   app 窗口的逻辑宽度（不含系统装饰）
    导航栏宽 左边常驻导航列
    列表宽   会话列表那一栏
    聊天宽   消息视口（滚动区）宽度
    气泡宽   消息气泡的最大宽度；没有够长的样本时取共享规则算出的上限（标 `cap`）
    行高     会话列表一行的高度
    内边距   气泡文字到气泡边缘的左边距
             （Mac：优先按 AX `id=bubble` 容器取样；没有该容器时回退祖先几何，
              两者都取不到记 padding=unknown 并计入 DIFF，不伪装成 0/token）

超过 2dp/pt 记 DIFF，退出码非 0。允许的平台差异写在 PLATFORM_WHITELIST，
每条必须有原因，上限 3 条。

边界：只导航到会话页/选中一个会话，不发送消息、不点卡片、不改设备数据；
测量期间会临时把设备转横屏，结束时恢复原来的 accelerometer/user_rotation/density。
"""
from __future__ import annotations

import argparse
import dataclasses
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from typing import Iterable

TOLERANCE_DP = 2.0
NAV_LABELS = ("对话", "终端", "小程序", "设置")
BUBBLE_TEXT_EXCLUDE = {
    "发送", "发送图片", "分享", "搜索", "发起新对话", "节点排序",
    "全部", "选择一个会话", "点左侧列表里的会话，消息显示在这里。",
}

# 平台差异白名单：key -> 原因。只写真的不能对齐的（例如 macOS 红绿灯占位）。
# 两端都用 80dp 导航栏，栏宽/行高/内边距必须逐点相同；气泡的自然宽度例外：
# 同一段文字在 SF 与 Roboto 下的固有宽度不同，能对齐的是上限规则（chat×0.82−24）。
PLATFORM_WHITELIST: dict[str, str] = {
    "bubble": ("自然宽随字体度量：Android 气泡正文 bodyMedium 15sp/Roboto，"
               "mac MarkdownText 正文走 .body 默认 13pt/SF；两端宽度上限公式同为 chat×0.82−24"),
}


@dataclasses.dataclass
class Frame:
    x: float
    y: float
    w: float
    h: float

    @property
    def right(self) -> float:
        return self.x + self.w

    @property
    def bottom(self) -> float:
        return self.y + self.h

    @property
    def area(self) -> float:
        return self.w * self.h


@dataclasses.dataclass
class Node:
    role: str
    frame: Frame | None
    text: str = ""
    attrs: dict[str, str] = dataclasses.field(default_factory=dict)
    depth: int = 0
    parent: "Node | None" = None
    children: list["Node"] = dataclasses.field(default_factory=list)

    def walk(self) -> Iterable["Node"]:
        yield self
        for c in self.children:
            yield from c.walk()


@dataclasses.dataclass
class Metrics:
    width: float | None = None
    rail: float | None = None
    list: float | None = None
    chat: float | None = None
    bubble: float | None = None
    bubble_cap: bool = False
    row: float | None = None
    padding: float | None = None
    padding_token: bool = False
    padding_unknown: bool = False
    bubble_id_fallback: bool = False


# --------------------------------------------------------------------------
# Android
# --------------------------------------------------------------------------


def _android_bounds(el: ET.Element) -> Frame | None:
    m = re.match(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]", el.get("bounds", ""))
    if not m:
        return None
    l, t, r, b = map(int, m.groups())
    return Frame(l, t, r - l, b - t)


def parse_android_xml(path: str) -> tuple[Node, float]:
    root_el = ET.parse(path).getroot()
    root = Node(role="root", frame=_android_bounds(root_el), depth=0)
    stack = [root]
    # XML 的层级即父子关系；不要按 bounds 猜，嵌套容器很多。
    def build(el: ET.Element, parent: Node, depth: int) -> Node:
        text = el.get("text") or el.get("content-desc") or ""
        n = Node(role=el.get("class", "").split(".")[-1], frame=_android_bounds(el),
                 text=text, attrs=dict(el.attrib), depth=depth, parent=parent)
        for c in el:
            n.children.append(build(c, n, depth + 1))
        return n
    for child in root_el:
        root.children.append(build(child, root, 1))
    # <hierarchy> 自己是 rotation 属性、没有 bounds；真正的根是第一个子节点。
    if root.frame is None and root.children:
        root.frame = root.children[0].frame
    return root, 0.0


def _desc(n: Node) -> Iterable[Node]:
    return n.walk()


def _has_text(n: Node, needle: str) -> bool:
    return any(needle in x.text for x in _desc(n))


def _ancestors(n: Node) -> Iterable[Node]:
    p = n.parent
    while p is not None:
        yield p
        p = p.parent


def _expected_list(width: int) -> int:
    return min(max(width * 38 // 100, 320), 360)


def _expected_chat(width: float | None, rail: float | None, list_w: float | None) -> float | None:
    """聊天宽 = 窗口 − 导航 − 列表。聊天区没有 840 上限（M-2f），旧上限不属于期望值。"""
    if width is None or rail is None or list_w is None:
        return None
    return width - rail - list_w


def android_metrics(root: Node, density: float, target_width: int) -> Metrics:
    scale = density / 160.0
    nodes = list(root.walk())
    root_frame = root.frame
    if root_frame is None:
        raise SystemExit("Android dump 没有根 bounds")

    def dp(v: float | None) -> float | None:
        return None if v is None else v / scale

    m = Metrics(width=dp(root_frame.w))

    # 导航栏：包住导航标签、贴左、窄、够高。取最窄的那个相同宽度的容器。
    rail_candidates: list[Node] = []
    for n in nodes:
        if n.text not in NAV_LABELS:
            continue
        for a in [n, *_ancestors(n)]:
            f = a.frame
            if f and f.x <= 2 and f.w <= 120 * scale and f.h >= root_frame.h * 0.5:
                rail_candidates.append(a)
    if rail_candidates:
        # 优先级：包含的导航标签最多 → 高度最高 → 宽最接近 80dp
        def rail_key(a: Node):
            labels = sum(1 for x in NAV_LABELS if _has_text(a, x))
            return (labels, a.frame.h, -abs(dp(a.frame.w) - 80.0))
        rail = max(rail_candidates, key=rail_key)
        m.rail = dp(rail.frame.w)
    else:
        # 退路：贴左的窄高容器（内容不在会话页时也能量到）。
        cands = [n for n in nodes if n.frame and n.frame.x <= 2
                 and 60 * scale <= n.frame.w <= 120 * scale
                 and n.frame.h >= root_frame.h * 0.5]
        if cands:
            m.rail = dp(max(cands, key=lambda n: n.frame.h).frame.w)

    # 列表栏：包住筛选胶囊/会话行，宽度在 200–500dp，且比根矮不了多少。
    list_candidates: list[Node] = []
    for n in nodes:
        if n.text not in ("全部", "发起新对话", "搜索"):
            continue
        for a in [n, *_ancestors(n)]:
            f = a.frame
            if not f or m.rail is None:
                continue
            wdp = dp(f.w)
            if 200 <= wdp <= 500 and f.h >= root_frame.h * 0.45 and f.x / scale >= m.rail - 2:
                list_candidates.append(a)
    if list_candidates:
        want = _expected_list(target_width)
        list_node = min(list_candidates, key=lambda a: (abs(dp(a.frame.w) - want), -a.frame.h))
        m.list = dp(list_node.frame.w)
    else:
        # 没有会话列表（设置/终端页）：按布局规则拿不到真值，就报缺测。
        list_node = None

    # 聊天视口：列表右侧面积最大的 scrollable；空态没有滚动区时用右侧剩余宽度。
    if list_node is not None:
        list_right = list_node.frame.right
        scrolls = [n for n in nodes if n.attrs.get("scrollable") == "true"
                   and n.frame and n.frame.x >= list_right - 3 * scale
                   and n.frame.w >= 150 * scale and n.frame.h >= 120 * scale]
        if scrolls:
            want = _expected_chat(m.width, m.rail, m.list)
            if want is not None:
                chat = min(scrolls, key=lambda n: abs(dp(n.frame.w) - want))
            else:
                chat = max(scrolls, key=lambda n: n.frame.area)
            m.chat = dp(chat.frame.w)
        else:
            m.chat = dp(root_frame.right - list_right)

    # 行高：找 "node · profile" 文本，爬到它在列表里的可点击行。
    if list_node is not None:
        lx, lr = list_node.frame.x, list_node.frame.right
        rows: list[float] = []
        for n in nodes:
            if " · " not in n.text or n.frame is None:
                continue
            if not (lx <= n.frame.x < lr):
                continue
            p = n.parent
            while p is not None:
                f = p.frame
                if (f and 0.65 * list_node.frame.w <= f.w <= 1.02 * list_node.frame.w
                        and 40 * scale <= f.h <= 110 * scale):
                    rows.append(f.h)
                    break
                p = p.parent
        if rows:
            rows.sort()
            m.row = dp(rows[len(rows) // 2])

    # 气泡：聊天视口里的可点击消息容器，排除按钮/日期条/空态。
    if m.chat is not None and list_node is not None:
        cx = list_node.frame.right
        cw = root_frame.right - cx
        chat_top = 0.0
        chat_bottom = root_frame.bottom
        scrolls = [n for n in nodes if n.attrs.get("scrollable") == "true"
                   and n.frame and n.frame.x >= cx - 3 * scale and n.frame.w >= 150 * scale]
        if scrolls:
            vp = max(scrolls, key=lambda n: n.frame.area)
            cx, cw = vp.frame.x, vp.frame.w
            chat_top, chat_bottom = vp.frame.y, vp.frame.bottom
        bubbles: list[tuple[float, float | None]] = []
        for n in nodes:
            f = n.frame
            if not f or n.attrs.get("clickable") != "true":
                continue
            if not (cx <= f.x <= cx + cw and chat_top <= f.y <= chat_bottom):
                continue
            if not (80 * scale <= f.w <= cw * 0.95 and 28 * scale <= f.h <= 420 * scale):
                continue
            texts = [x for x in _desc(n) if x is not n and x.text and x.text not in BUBBLE_TEXT_EXCLUDE]
            if not texts:
                continue
            # 气泡正文：优先取最宽的那段文字，量左/上内边距。
            body = max(texts, key=lambda x: x.frame.w if x.frame else 0)
            pad = None
            if body.frame:
                left = body.frame.x - f.x
                if 0 <= left <= 60 * scale:
                    pad = dp(left)
            bubbles.append((f.w, pad))
        if bubbles:
            widest, pad = max(bubbles, key=lambda t: t[0])
            cap = (m.chat or 0) * 0.82 - 24
            if (dp(widest) or 0) >= cap * 0.75:
                m.bubble = dp(widest)
            else:
                m.bubble, m.bubble_cap = cap, True
            if pad is not None:
                m.padding = pad
    if m.padding is None:
        m.padding, m.padding_token = 12.0, True
    return m


# --------------------------------------------------------------------------
# macOS AX dump
# --------------------------------------------------------------------------

AX_LINE = re.compile(
    r"^(?P<indent> *)(?P<role>AX[A-Za-z]+)"
    r"(?: pos=(?P<x>-?\d+),(?P<y>-?\d+))?"
    r"(?: size=(?P<w>\d+)x(?P<h>\d+))?"
    r"(?P<rest>.*)$"
)


def parse_ax_dump(text: str) -> Node:
    root = Node(role="root", frame=None)
    stack: list[Node] = [root]
    for line in text.splitlines():
        m = AX_LINE.match(line)
        if not m:
            continue
        depth = len(m.group("indent")) // 2
        frame = None
        if m.group("x") is not None and m.group("w") is not None:
            frame = Frame(int(m.group("x")), int(m.group("y")),
                          int(m.group("w")), int(m.group("h")))
        rest = m.group("rest") or ""
        title = _ax_field(rest, "title")
        desc = _ax_field(rest, "desc")
        value = _ax_field(rest, "value")
        ident = _ax_field(rest, "id") or _ax_field(rest, "identifier")
        node = Node(role=m.group("role"), frame=frame, text=(value or title or desc),
                    attrs={"title": title or "", "desc": desc or "", "value": value or "",
                           "id": ident or "", "identifier": ident or ""},
                    depth=depth)
        while len(stack) > depth + 1:
            stack.pop()
        if len(stack) < depth + 1:
            # 缩进跳级（异常 dump）：挂到当前栈顶，别丢节点。
            depth = len(stack) - 1
            node.depth = depth
        node.parent = stack[-1]
        stack[-1].children.append(node)
        stack.append(node)
    return root


def _ax_field(rest: str, name: str) -> str | None:
    m = re.search(name + r"=(.*?)(?= (?:id|identifier|title|desc|value)=|$)", rest)
    return m.group(1) if m else None


def _overlaps(a: Frame, b: Frame) -> bool:
    return a.x < b.right and b.x < a.right and a.y < b.bottom and b.y < a.bottom


def mac_metrics(root: Node, target_width: int) -> Metrics:
    nodes = list(root.walk())
    windows = [n for n in nodes if n.role == "AXWindow" and n.frame]
    if not windows:
        raise SystemExit("AX dump 里没有带 frame 的 AXWindow（App 不在前台？）")
    win = max(windows, key=lambda n: n.frame.area).frame
    m = Metrics(width=win.w)

    def in_window(f: Frame) -> bool:
        return _overlaps(f, win)

    # 导航栏：贴左、窄、高；优先包含导航标签的容器。
    rail_candidates: list[Node] = []
    for n in nodes:
        f = n.frame
        if not f or not in_window(f):
            continue
        labels = sum(1 for x in NAV_LABELS if n.attrs.get("desc") == x or n.attrs.get("title") == x
                     or n.text in NAV_LABELS)
        if labels == 0 and not any(_has_ax_label(n, x) for x in NAV_LABELS):
            continue
        for a in [n, *_ancestors(n)]:
            af = a.frame
            if af and af.x <= win.x + 2 and 60 <= af.w <= 120 and af.h >= win.h * 0.45:
                rail_candidates.append(a)
    if rail_candidates:
        rail = max(rail_candidates, key=lambda a: (a.frame.h, -abs(a.frame.w - 80.0)))
        m.rail = rail.frame.w
    else:
        cands = [n for n in nodes if n.frame and n.frame.x <= win.x + 2
                 and 60 <= n.frame.w <= 120 and n.frame.h >= win.h * 0.45
                 and n.role in {"AXOutline", "AXScrollArea", "AXGroup", "AXSplitGroup"}]
        if cands:
            m.rail = max(cands, key=lambda n: n.frame.h).frame.w

    # 列表：导航栏右侧、200–500 宽、够高。多个候选时取最接近期望宽度的。
    list_candidates: list[Node] = []
    for n in nodes:
        f = n.frame
        if not f or not in_window(f) or m.rail is None:
            continue
        if f.x < win.x + m.rail - 2:
            continue
        if not (200 <= f.w <= 500 and f.h >= win.h * 0.45):
            continue
        if n.role not in {"AXOutline", "AXScrollArea", "AXList", "AXTable", "AXGroup", "AXSplitGroup"}:
            continue
        # 列表里应有会话行/筛选胶囊；空 group 不算。
        if not any((c.role == "AXRow" or c.role == "AXStaticText") for c in _desc(n) if c is not n):
            continue
        list_candidates.append(n)
    list_node: Node | None = None
    if list_candidates:
        want = _expected_list(target_width)
        list_node = min(list_candidates, key=lambda n: (abs(n.frame.w - want), -n.frame.h))
        m.list = list_node.frame.w

    # 聊天视口：列表右侧面积最大的 AXScrollArea；没有就用右侧剩余宽度。
    if list_node is not None:
        lr = list_node.frame.right
        scrolls = [n for n in nodes if n.role == "AXScrollArea" and n.frame
                   and n.frame.x >= lr - 3 and n.frame.w >= 200 and n.frame.h >= 200]
        if scrolls:
            want = _expected_chat(m.width, m.rail, m.list)
            if want is not None:
                chat = min(scrolls, key=lambda n: abs(n.frame.w - want))
            else:
                chat = max(scrolls, key=lambda n: n.frame.area)
            m.chat = chat.frame.w
        else:
            m.chat = win.right - lr

    # 行高：列表区域里宽而扁的 AXRow（导航栏的行更窄，已按宽度排除）。
    if list_node is not None:
        lx, lr = list_node.frame.x, list_node.frame.right
        rows = [n.frame.h for n in nodes if n.role == "AXRow" and n.frame
                and lx <= n.frame.x < lr and n.frame.w >= list_node.frame.w * 0.6
                and 40 <= n.frame.h <= 110]
        if rows:
            rows.sort()
            m.row = float(rows[len(rows) // 2])

    # 气泡取样分两级，**优先级固定**：
    #
    #   1. AppBubble 容器带 `accessibilityIdentifier("bubble")`，AX dump 里是 `id=bubble`。
    #      取气泡框的宽度，再与它内部最宽的文字节点求左边距 —— 这才是真实内边距。
    #   2. 老包 / 老 hl-ax 没有 identifier 时，退回祖先几何（见下），并打印
    #      `bubble_id_fallback`，明确告诉读表的人这次不是 identifier 取样。
    #
    # 两级都拿不到「带内边距的框」时，内边距记 **unknown**（None），不再默认成 0 或 12：
    # 0 会让人以为产品内边距真是 0，12 会把 token 伪装成实测。unknown 在表里计入 DIFF。
    if m.chat is not None and list_node is not None:
        lr = list_node.frame.right
        vp = [n for n in nodes if n.role == "AXScrollArea" and n.frame
              and n.frame.x >= lr - 3 and n.frame.w >= 200 and n.frame.h >= 200]
        vf = max(vp, key=lambda n: n.frame.area).frame if vp else Frame(lr, win.y, win.right - lr, win.h)
        texts = [n for n in nodes if n.role == "AXStaticText" and n.frame
                 and vf.x <= n.frame.x < vf.right and vf.y <= n.frame.y < vf.bottom
                 and n.text and n.text not in BUBBLE_TEXT_EXCLUDE]
        cap = (m.chat or 0) * 0.82 - 24

        def in_viewport(f: Frame) -> bool:
            return (vf.x <= f.x < vf.right and vf.y <= f.y < vf.bottom
                    and 80 <= f.w <= vf.w * 0.95 and 20 <= f.h <= vf.h)

        def body_of(box: Node) -> Node | None:
            inner = [x for x in _desc(box)
                     if x is not box and x.role == "AXStaticText" and x.frame
                     and x.text and x.text not in BUBBLE_TEXT_EXCLUDE]
            return max(inner, key=lambda x: x.frame.w) if inner else None

        # 1) identifier 取样（新包）
        id_bubbles: list[tuple[float, float]] = []
        for n in nodes:
            ident = n.attrs.get("identifier") or n.attrs.get("id")
            if ident != "bubble" or not n.frame or not in_viewport(n.frame):
                continue
            body = body_of(n)
            if body is None:
                continue
            left = body.frame.x - n.frame.x
            # 内边距必须落在气泡的真实量级里；0 是「文字外层包装」，不是气泡。
            if 0 <= left <= 60:
                id_bubbles.append((n.frame.w, float(left)))
        if id_bubbles:
            widest, pad = max(id_bubbles, key=lambda x: x[0])
            m.bubble = float(widest)
            m.padding = pad
        else:
            # 2) 几何回退：逐层向上找「比文字宽、左边距 4–60」的最小容器。
            #    SwiftUI 的 Markdown 文字外面常有一层与文字等宽的无内边距 AXGroup，
            #    所以不能遇到第一个不满足的祖先就 break。
            m.bubble_id_fallback = True
            bubbles: list[tuple[float, float | None]] = []
            for t in texts:
                best: tuple[float, float] | None = None
                for a in _ancestors(t):
                    af = a.frame
                    if not af or not in_window(af):
                        continue
                    if af.w <= t.frame.w + 4 or af.w > vf.w * 0.95:
                        continue
                    if af.h + 1 < t.frame.h:
                        continue
                    left = t.frame.x - af.x
                    if not (4 <= left <= 60):
                        continue
                    score = (af.w, left)
                    if best is None or score < best:
                        best = score
                if best is not None and best[0] <= cap + TOLERANCE_DP:
                    bubbles.append(best)
            if bubbles:
                widest, pad = max(bubbles, key=lambda x: x[0])
                m.bubble = float(widest)
                m.padding = pad
            elif cap > 0:
                # AX 拿不到独立气泡框（文字节点自身就是最外层）：退回两端共享的宽度规则，
                # 并在输出里标 cap，别把「没有样本」伪装成实测。
                m.bubble, m.bubble_cap = cap, True
    if m.padding is None:
        m.padding_unknown = True
    return m


def _has_ax_label(n: Node, label: str) -> bool:
    return any(label in (x.attrs.get("desc", ""), x.attrs.get("title", ""), x.text)
               for x in _desc(n))


# --------------------------------------------------------------------------
# adb / mac 执行
# --------------------------------------------------------------------------


def find_adb(explicit: str | None) -> str:
    for cand in (explicit, os.environ.get("ADB"), shutil.which("adb"),
                 os.path.expanduser("~/android-sdk/platform-tools/adb"),
                 os.path.expanduser("~/Library/Android/sdk/platform-tools/adb"),
                 "/opt/homebrew/bin/adb", "/usr/local/bin/adb"):
        if cand and os.path.isfile(os.path.expanduser(cand)) and os.access(os.path.expanduser(cand), os.X_OK):
            return os.path.expanduser(cand)
    raise SystemExit("找不到 adb：用 --adb 指定，或设 $ADB")


class Android:
    def __init__(self, adb: str, serial: str | None, server: str | None):
        self.adb = adb
        self.serial = serial
        self.prefix = [adb]
        if server:
            host, _, port = server.partition(":")
            self.prefix += ["-H", host]
            if port:
                self.prefix += ["-P", port]

    def run(self, *args: str, timeout: float = 20) -> str:
        cmd = [*self.prefix]
        if self.serial:
            cmd += ["-s", self.serial]
        cmd += list(args)
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        if p.returncode != 0:
            raise RuntimeError(f"{' '.join(cmd)} → {p.returncode}\n{p.stderr.strip()}")
        return p.stdout

    def pick(self) -> None:
        if self.serial:
            return
        out = self.run("devices")
        serials = [line.split()[0] for line in out.splitlines()[1:] if line.strip().endswith("device")]
        if not serials:
            raise SystemExit("没有 adb device（先 adb devices 看一眼）")
        self.serial = serials[0]

    def density(self, display: str | None = None) -> tuple[float, bool]:
        """返回 (density, 是否有 override)。恢复时据此决定写回还是 reset。"""
        extra = ("-d", display) if display is not None else ()
        out = self.run("shell", "wm", "density", *extra)
        over = re.search(r"Override density: (\d+)", out)
        phys = re.search(r"Physical density: (\d+)", out)
        if over:
            return float(over.group(1)), True
        if phys:
            return float(phys.group(1)), False
        raise SystemExit(f"读不到 density：{out!r}")


def ssh_mac(host: str, command: str, timeout: float = 30) -> str:
    p = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", host, command],
                       capture_output=True, text=True, timeout=timeout)
    if p.returncode != 0:
        raise RuntimeError(f"ssh {host} 失败：{p.stderr.strip() or p.stdout.strip()}")
    return p.stdout


def ax_dump(args) -> str:
    if args.mac_dump:
        with open(args.mac_dump, encoding="utf-8") as f:
            return f.read()
    if sys.platform == "darwin":
        cmd = [os.path.expanduser(args.mac_ax), "dump", "20"]
        last = ""
        for _ in range(4):
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=25)
            last = p.stdout
            m = re.search(r"nodes=(\d+)", last)
            if m and int(m.group(1)) > 5:
                return last
            time.sleep(0.4)
        raise SystemExit(f"hl-ax 只读到空树：{last[:200]}")
    last = ""
    for _ in range(4):
        last = ssh_mac(args.mac_host, f"{args.mac_ax} dump 20")
        m = re.search(r"nodes=(\d+)", last)
        if m and int(m.group(1)) > 5:
            return last
        time.sleep(0.4)
    raise SystemExit(f"hl-ax 只读到空树（{args.mac_host}）：{last[:200]}")


def app_display_window(adb: Android) -> tuple[str, str, int]:
    """返回 (display_id, 当前配置里的宽度字符串, app 宽度 px)。"""
    out = adb.run("shell", "dumpsys", "window", "windows")
    # 只看 HermesLink 的窗口段。
    blocks = re.split(r"\n  Window #", out)
    for b in blocks:
        if "cd.hermes.hermeslink/cd.hermes.hermeslink.MainActivity" not in b:
            continue
        dm = re.search(r"mDisplayId=(\d+)", b)
        wm = re.search(r"w(\d+)dp", b)
        am = re.search(r"mAppBounds=Rect\((-?\d+),(-?\d+) - (-?\d+),(-?\d+)\)", b)
        if dm and wm and am:
            l, _, r, _ = map(int, am.groups())
            return dm.group(1), wm.group(0), r - l
    raise SystemExit("读不到 HermesLink 的窗口（App 没在跑？）")


def ensure_android_width(adb: Android, width: int) -> tuple[str, list[dict], str]:
    """把 App 所在显示器的逻辑宽度调到 width。

    返回 (最终 display, 被改过的显示器列表, 读数说明)。显示器可能因为改 density 被系统
    换到另一个 display（实测物理屏→scrcpy 虚拟屏），所以循环重读，改过几个就记几个。
    """
    changed: list[dict] = []
    display = ""
    note = ""
    for _ in range(3):
        display, wstr, px = app_display_window(adb)
        cur = int(re.search(r"w(\d+)dp", wstr).group(1))
        if abs(cur - width) <= 2:
            note = f"{cur}dp"
            break
        rec = next((x for x in changed if x["display"] == display), None)
        if rec is None:
            original, had_override = adb.density(display)
            rec = {"display": display, "density": original, "had_override": had_override}
            changed.append(rec)
        # 应用窗口宽度 = 屏幕宽度减去左侧 cutout；按比例改 density 最稳。
        want_density = px * 160.0 / width
        new_density = max(72, int(round(want_density)))
        adb.run("shell", "wm", "density", str(new_density), "-d", display)
        rec["new_density"] = new_density
        time.sleep(2)
        note = f"density {new_density}"
    _, wstr2, _ = app_display_window(adb)
    cur2 = int(re.search(r"w(\d+)dp", wstr2).group(1))
    if abs(cur2 - width) > 2:
        raise SystemExit(
            f"Android 宽度调不到 {width}dp（现在是 {cur2}dp，display {display}）。"
            f"手动：adb shell wm density <d> -d {display}")
    return display, changed, f"{cur2}dp（{note}）"


def android_get_xml(adb: Android, save_to: str | None) -> str:
    remote = "/sdcard/hermeslink-parity.xml"
    adb.run("shell", "uiautomator", "dump", remote)
    if save_to:
        adb.run("pull", remote, save_to)
        return save_to
    fd, path = tempfile.mkstemp(prefix="hl-parity-android-", suffix=".xml")
    os.close(fd)
    adb.run("pull", remote, path)
    return path


def tap_text(adb: Android, xml: str, text: str) -> bool:
    with open(xml, encoding="utf-8") as f:
        data = f.read()
    m = re.search(r'text="' + re.escape(text) + r'"[^>]*bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', data)
    if not m:
        return False
    x1, y1, x2, y2 = map(int, m.groups())
    adb.run("shell", "input", "tap", str((x1 + x2) // 2), str((y1 + y2) // 2))
    return True


def tap_first_contact(adb: Android, xml: str) -> bool:
    """选一个没有未读数字徽标的会话（避免把已读状态改掉）。"""
    tree = ET.parse(xml).getroot()
    parent = {c: p for p in tree.iter() for c in p}
    nodes = list(tree.iter())
    best = None
    for el in nodes:
        if " · " not in (el.get("text") or ""):
            continue
        if not el.get("class", "").endswith("TextView"):
            continue
        row = parent.get(el)
        while row is not None:
            cb = _android_bounds(row)
            if row.get("clickable") == "true" and cb and 40 <= cb.h <= 120:
                break
            row = parent.get(row)
        if row is None:
            continue
        cb = _android_bounds(row)
        if not cb:
            continue
        # 未读徽标：行内右侧有纯数字小文本。
        unread = False
        stack = [row]
        while stack:
            x = stack.pop()
            xb = _android_bounds(x)
            if ((x.get("text") or "").isdigit() and xb
                    and xb.x > cb.x + cb.w * 0.8):
                unread = True
                break
            stack.extend(list(x))
        if best is None or (best[0], best[1].y) > (unread, cb.y):
            best = (unread, cb)
    if best is None:
        return False
    f = best[1]
    adb.run("shell", "input", "tap", str(int(f.x + f.w / 2)), str(int(f.y + f.h / 2)))
    return True


def prepare_android(args) -> tuple[str, dict]:
    """确保设备在横屏、会话页，返回 (xml 路径, 恢复信息)。"""
    adb = Android(find_adb(args.adb), args.serial, args.adb_server)
    adb.pick()

    rot = adb.run("shell", "settings", "get", "system", "accelerometer_rotation").strip()
    user_rot = adb.run("shell", "settings", "get", "system", "user_rotation").strip()
    # 先转横屏再调密度：竖屏的 px 宽和横屏差一倍，顺序反了会算出 2 倍的 density。
    display, _, _ = app_display_window(adb)
    adb.run("shell", "wm", "user-rotation", "-d", display, "lock", "1")
    adb.run("shell", "settings", "put", "system", "accelerometer_rotation", "0")
    adb.run("shell", "settings", "put", "system", "user_rotation", "1")
    time.sleep(1.5)

    display, changed, width_note = ensure_android_width(adb, args.width)
    print(f"android: display={display} {width_note}", file=sys.stderr)

    restore = {"adb": adb, "display": display, "changed": changed,
               "accelerometer": rot, "user_rotation": user_rot}
    if args.android_dump:
        return args.android_dump, restore

    xml = android_get_xml(adb, args.save_android)
    # 不在会话页：点导航栏「对话」（只切 tab，不碰消息）。
    if not args.no_tap and "全部" not in open(xml, encoding="utf-8").read():
        if tap_text(adb, xml, "对话"):
            time.sleep(1.5)
            xml = android_get_xml(adb, args.save_android)
    body = open(xml, encoding="utf-8").read()
    if not args.no_tap and "选择一个会话" in body:
        if tap_first_contact(adb, xml):
            time.sleep(1.8)
            xml = android_get_xml(adb, args.save_android)
    return xml, restore


def restore_android(info: dict) -> None:
    adb: Android = info["adb"]
    display = info["display"]
    for rec in info.get("changed", []):
        try:
            if rec["had_override"]:
                adb.run("shell", "wm", "density", str(int(round(rec["density"]))), "-d", rec["display"])
            else:
                adb.run("shell", "wm", "density", "reset", "-d", rec["display"])
        except Exception as e:  # noqa: BLE001
            print(f"warning: 恢复 display {rec['display']} density 失败：{e}", file=sys.stderr)
    try:
        adb.run("shell", "settings", "put", "system", "accelerometer_rotation", info["accelerometer"] or "1")
        adb.run("shell", "settings", "put", "system", "user_rotation", info["user_rotation"] or "0")
        adb.run("shell", "wm", "user-rotation", "-d", display, "free")
    except Exception as e:  # noqa: BLE001
        print(f"warning: 恢复旋转失败：{e}", file=sys.stderr)


# --------------------------------------------------------------------------
# 输出
# --------------------------------------------------------------------------


def fmt(v: float | None, cap: bool = False, token: bool = False, measured_only: bool = False) -> str:
    if v is None:
        return "未测"
    s = f"{v:.1f}"
    if cap:
        s += " cap"
    if token:
        s += " token"
    if measured_only:
        s += "*"
    return s


def main() -> int:
    ap = argparse.ArgumentParser(description="Android ↔ macOS 版式并排对照")
    ap.add_argument("--width", type=int, required=True, help="目标逻辑宽度（dp = pt）")
    ap.add_argument("--serial", help="adb serial（默认第一台）")
    ap.add_argument("--adb", help="adb 路径")
    ap.add_argument("--adb-server", help="adb server host:port（例如 127.0.0.1:15037）")
    ap.add_argument("--android-dump", help="用现成 uiautomator XML，不连设备")
    ap.add_argument("--android-density", type=float, default=None,
                    help="配合 --android-dump：px→dp 的 density（默认 160）")
    ap.add_argument("--save-android", help="把 Android dump 另存到这个路径")
    ap.add_argument("--mac-host", default=os.environ.get("MAC_HOST", "m1"), help="SSH 主机（默认 m1）")
    ap.add_argument("--mac-ax", default="~/bin/hl-ax", help="macOS 上 hl-ax 的路径")
    ap.add_argument("--mac-dump", help="用现成 hl-ax 文本，不连 Mac")
    ap.add_argument("--android-only", action="store_true")
    ap.add_argument("--mac-only", action="store_true")
    ap.add_argument("--no-tap", action="store_true", help="不导航；App 必须已经在会话页且选中会话")
    args = ap.parse_args()

    am = mm = None
    restore = None
    try:
        if not args.mac_only:
            if args.android_dump:
                density = args.android_density or 160.0
                aroot, _ = parse_android_xml(args.android_dump)
                am = android_metrics(aroot, density, args.width)
                actual = am.width
            else:
                xml, restore = prepare_android(args)
                dens, _ = restore["adb"].density(restore["display"])
                aroot, _ = parse_android_xml(xml)
                am = android_metrics(aroot, dens, args.width)
                actual = am.width
            if actual is None or abs(actual - args.width) > 2:
                print(f"Android 逻辑宽度 {actual}dp 与目标 {args.width}dp 差超过 2dp", file=sys.stderr)
                return 2
        if not args.android_only:
            text = ax_dump(args)
            mroot = parse_ax_dump(text)
            mm = mac_metrics(mroot, args.width)
            if mm.width is None or abs(mm.width - args.width) > 2:
                print(f"Mac 窗口宽度 {mm.width}pt 与目标 {args.width}pt 差超过 2dp；"
                      f"先把窗口拖到 {args.width}pt 再跑（或看 --mac-dump）", file=sys.stderr)
                return 2
    finally:
        if restore:
            restore_android(restore)

    print(f"# Android ↔ Mac 版式对照  width={args.width}dp/pt")
    if args.android_dump:
        print(f"# Android: 回放 {args.android_dump}（density {args.android_density or 160}）")
    if args.mac_dump:
        print(f"# macOS: 回放 {args.mac_dump}")
    print()
    print("| 量 | Android(px→dp) | Mac(pt) | 差 |")
    print("|---|---:|---:|---:|")

    rows = [
        ("窗口宽", am.width if am else None, mm.width if mm else None, False, False),
        ("导航栏宽", am.rail if am else None, mm.rail if mm else None, False, False),
        ("列表宽", am.list if am else None, mm.list if mm else None, False, False),
        ("聊天宽", am.chat if am else None, mm.chat if mm else None, False, False),
        ("气泡宽", am.bubble if am else None, mm.bubble if mm else None,
         am.bubble_cap if am else False, mm.bubble_cap if mm else False),
        ("行高", am.row if am else None, mm.row if mm else None, False, False),
        ("内边距", am.padding if am else None, mm.padding if mm else None,
         am.padding_token if am else False, mm.padding_token if mm else False),
    ]
    diffs = 0
    whitelisted = 0
    for label, a, m, acap, mcap in rows:
        diff = None
        if a is not None and m is not None:
            diff = m - a
        if label == "气泡宽":
            astr, mstr = fmt(a, acap), fmt(m, mcap)
        elif label == "内边距":
            a_unknown = a is None and bool(am and am.padding_unknown)
            m_unknown = m is None and bool(mm and mm.padding_unknown)
            astr = ("padding=unknown" if a_unknown
                    else fmt(a, token=(am.padding_token if am else False)))
            mstr = ("padding=unknown" if m_unknown
                    else fmt(m, token=(mm.padding_token if mm else False)))
        else:
            astr, mstr = fmt(a), fmt(m)
        flag = ""
        if args.android_only or args.mac_only:
            flag = ""
        elif diff is None:
            flag = "MISSING"
            diffs += 1
        elif abs(diff) > TOLERANCE_DP + 1e-9:
            key = {
                "窗口宽": "window", "导航栏宽": "rail", "列表宽": "list", "聊天宽": "chat",
                "气泡宽": "bubble", "行高": "row", "内边距": "padding",
            }[label]
            if key in PLATFORM_WHITELIST:
                flag = f"OK({key}: {PLATFORM_WHITELIST[key]})"
                whitelisted += 1
            else:
                flag = "DIFF"
                diffs += 1
        ds = "—" if diff is None else f"{diff:+.1f}"
        print(f"| {label} | {astr} | {mstr} | {ds} {flag} |")

    print()
    if mm is not None and not args.android_only:
        if mm.padding_unknown:
            print("# Mac 内边距：padding=unknown（AX 没有 id=bubble 容器，祖先几何也测不到；"
                  "已计入 DIFF，不回退成 0/token）")
        elif mm.bubble_id_fallback:
            print("# Mac 内边距取样：id=bubble 未出现（旧包/旧 hl-ax），退回祖先容器几何")
        elif mm.padding_token:
            print("# Mac 内边距：token（非实测）")
        else:
            print("# Mac 内边距取样：id=bubble 容器左边 − 内部最宽文字左边")
        if mm.bubble_id_fallback:
            print("# Mac 气泡：AX 没有 id=bubble（旧包/旧 hl-ax），已退回祖先几何取样")
        if mm.bubble_cap:
            print("# Mac 气泡宽：没有够长的气泡样本，取共享规则 chat×0.82−24（cap）")
    if args.android_only or args.mac_only:
        print("单边读数（未做差）：--android-only / --mac-only")
        return 0
    print(f"DIFF={diffs}" + (f" whitelisted={whitelisted}" if whitelisted else ""))
    return 0 if diffs == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
