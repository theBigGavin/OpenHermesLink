#!/usr/bin/env python3
"""真实窗口的滚动读数（不是离屏基准窗口）。

为什么要有它：`--bench-scroll` 建的是**自己的**离屏窗口（1100x800、合成行），
它能比较算法，但答不了"用户在我的聊天窗口里点一下要等多久"。owner 2026-10-30：
"感觉你没有测量实际聊天窗口的滚动，老弹出一个模拟窗口测试，这有啥用？"

这里的口径全部来自**正在运行的那个 App**：
  * 几何：AX 树里聊天区的真实视口与顶行文本；
  * 动作：真实滚动事件（`HermesAgentTools scroll`）+ 真实点击「回到最新」；
  * 读数：从**点击发生**到**顶行文本停止变化**的毫秒数（含 SwiftUI 一轮布局/绘制）。

判据行：`real_jump ms median=… p90=… rounds=…`；同一会话跑多轮取中位数。
用法：python3 tools/mac/scroll_latency.py --chat m1/syslog [--rounds 5]
"""
from __future__ import annotations

import argparse
import os
import re
import statistics
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import scroll_roundtrip as rt  # noqa: E402

# 回到最新的浮动按钮在 AX 里是 `desc=向下移动`（不是可见文案"回到最新"）。
BUTTON_RE = re.compile(r"AXButton pos=(\d+),(\d+) size=(\d+)x(\d+)[^\n]*?desc=(?:向下移动|回到最新)")


def open_chat(key: str) -> bool:
    """点侧栏那一行（用 scroll_roundtrip.find_row 的**精确文本**匹配，防串会话）。

    以前按 `row["node"]/row["profile"]` 取字段 —— 那两个键根本不存在，所以永远找不到行，
    读到的是"侧栏里找不到 m1/syslog"这种假失败。
    """
    node, _, profile = key.partition("/")
    row = rt.find_row(rt.dump(), node, profile or "default")
    if row is None:
        return False
    rt.click(row["x"] + row["w"] / 2, row["y"] + row["h"] / 2)
    return True


def to_top() -> None:
    """先点一下聊天区空白处：CGEvent 的滚动落在**鼠标当前位置**，指针停在侧栏上时
    滚的是会话列表（实测这样滚 8 次顶行文本一动不动，看起来像"滚不动"）。"""
    vp = rt.chat_viewport(rt.dump())
    if vp:
        rt.click(vp[0] + vp[2] * 0.7, vp[1] + vp[3] * 0.6)
        time.sleep(0.25)
    for _ in range(24):
        rt.scroll(600)         # 正数 = 向上（scroll_roundtrip.scroll(dy)）
        time.sleep(0.02)


def find_back_button() -> tuple[float, float] | None:
    tree = rt.dump()
    m = BUTTON_RE.search(tree)
    if not m:
        return None
    x, y, w, h = (float(m.group(i)) for i in range(1, 5))
    return x + w / 2, y + h / 2


def settle_ms(timeout: float = 4.0, poll: float = 0.03) -> tuple[float, str]:
    """从点击到顶行文本稳定：连续 3 次采样相同才算稳定。"""
    t0 = time.perf_counter()
    last, same, top = None, 0, ""
    while (time.perf_counter() - t0) < timeout:
        tree = rt.dump()
        vp = rt.chat_viewport(tree)
        top = rt.top_text(tree, vp) if vp else ""
        if top and top == last:
            same += 1
            if same >= 2:
                return (time.perf_counter() - t0) * 1000, top
        else:
            same = 0
        last = top
        time.sleep(poll)
    return (time.perf_counter() - t0) * 1000, top


def scroll_burst_quartz(dy: int, times: int, gap_ms: int) -> None:
    """在本进程里直接发滚动事件（Quartz），不经过 `open -na` 起一个助手 App。

    为什么：`rt.scroll()` 每次要起一个进程（实测 43ms/次），8 次就是 350ms —— 这部分
    会被算进"首帧变化"，让读数看起来比实际慢。Quartz 在同一个进程里发，成本可忽略。
    本机 pyobjc 可用（`import Quartz` 成功）。
    """
    import Quartz
    for _ in range(times):
        ev = Quartz.CGEventCreateScrollWheelEvent(None, Quartz.kCGScrollEventUnitLine, 1, dy)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
        time.sleep(gap_ms / 1000)


def burst(events: int = 8, gap_ms: int = 45, settle_timeout: float = 5.0) -> tuple[float, int]:
    """真实滚动手势的**跟随延迟**：发出 N 个滚动事件 → 画面顶行第一次变化 / 彻底停稳的时间。

    为什么不用"点按钮回到底"：浮动按钮在 AX 里只是 `desc=向下移动` 的小按钮（25x25），
    点它只挪一点，顶行文本不变 —— 拿它当"跳到底"会量出一堆超时（第一版就是这么错的）。
    """
    vp = rt.chat_viewport(rt.dump())
    if vp:
        rt.click(vp[0] + vp[2] * 0.7, vp[1] + vp[3] * 0.6)
        time.sleep(0.25)
    base = rt.top_text(rt.dump(), rt.chat_viewport(rt.dump()))
    t0 = time.perf_counter()
    # 先在 to_top() 之后往下滚，否则在最顶上滚什么都没动。
    try:
        scroll_burst_quartz(-120, events, gap_ms)
    except Exception:
        for _ in range(events):
            rt.scroll(-400)
            time.sleep(gap_ms / 1000)
    first_change = None
    last, same = base, 0
    while (time.perf_counter() - t0) < settle_timeout:
        top = rt.top_text(rt.dump(), rt.chat_viewport(rt.dump()))
        if top != base and first_change is None:
            first_change = (time.perf_counter() - t0) * 1000
        if top == last and top != base:
            same += 1
            if same >= 2:
                return (time.perf_counter() - t0) * 1000, (first_change or -1)
        else:
            same = 0
        last = top
        time.sleep(0.03)
    return (time.perf_counter() - t0) * 1000, (first_change or -1)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--chat", default="m1/syslog")
    ap.add_argument("--rounds", type=int, default=5)
    args = ap.parse_args()

    rt.activate()
    time.sleep(0.6)
    if not open_chat(args.chat):
        print(f"侧栏里找不到 {args.chat}")
        return 2
    time.sleep(1.2)

    samples: list[float] = []
    firsts: list[float] = []
    for i in range(args.rounds):
        to_top()
        time.sleep(0.4)
        ms, first = burst()
        samples.append(ms)
        if first > 0:
            firsts.append(first)
        print(f"  round {i + 1}: 停稳 {ms:.0f}ms，首帧变化 {first:.0f}ms")
        time.sleep(0.5)

    if not samples:
        print("real_jump ms=无样本")
        return 3
    s = sorted(samples)
    med = statistics.median(s)
    p90 = s[int(len(s) * 0.9) - 1] if len(s) > 1 else s[0]
    fmed = statistics.median(firsts) if firsts else -1
    print(f"real_scroll settle_ms median={med:.0f} p90={p90:.0f} first_ms={fmed:.0f} "
          f"events=8 rounds={len(s)} chat={args.chat}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
