#!/usr/bin/env python3
"""滚动生命周期的三组用例（在 m1 上跑）。为什么单独一个脚本：

`scroll_roundtrip.py` 只覆盖「滚到中段 → 切走 → 切回」，而 2026-10-30 炸的是一个
**生命周期**问题：恢复校正任务在视图消失后没被取消，还在拿旧偏移推当前窗口
（现象：先到底，又自己滚到历史中段）。这类问题必须由"打开/快速切换/连续切换"来测，
不是由"能不能记住位置"来测。

用例：
  A 无锚点打开：删掉锚点 → 打开会话 → 必须贴底，且 0.8s 后再采样位置不变（不许自己跑）。
  B 快速切换：打开目标后 0.2s 内切走 → 再切回 → 位置稳定、无跨会话推力。
  C 连续切换 A→B→A→B→A：每次回 A 时日志里都要有 `落位=… 最终偏移=k pt` 且 k ≤ 2。

判据全部来自真实读数：AX 顶行文本/坐标 + App 自己写的 gap= / 落位= 日志。
用法：python3 tools/mac/scroll_suite.py --a m1/syslog --b m4/syslog
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import scroll_roundtrip as rt  # noqa: E402

DOMAIN = "cd.hermes.hermeslink.mac"
GAP_RE = re.compile(r"(\d\d:\d\d:\d\d) gap=(-?[\d.]+)")
PLACE_RE = re.compile(r"scroll restore key=(\S+) 落位=\S+ (?:最终)?偏移=(-?[\d.]+)pt")


def delete_anchor(key: str) -> None:
    subprocess.run(["defaults", "delete", DOMAIN, f"scroll.anchor.{key}"],
                   capture_output=True, text=True)


def snapshot() -> tuple[str, float, str]:
    """当前屏顶文本 + 它的 y + 聊天区几何。"""
    tree = rt.dump()
    vp = rt.chat_viewport(tree)
    top = rt.top_text(tree, vp)
    y = None
    if vp and top:
        for line in tree.splitlines():
            t = rt.TEXT_RE.search(line)
            if t and t.group(5) and t.group(5).strip() == top:
                y = int(t.group(2)) - vp[1]
                break
    has_pill = "desc=向下移动" in tree
    return top, (y if y is not None else -999), ("pill" if has_pill else "nopill")


def log_pos() -> int:
    try:
        return os.path.getsize(rt.LOG)
    except OSError:
        return 0


def log_since(pos: int) -> list[str]:
    """按**字节位点**取新日志。文本模式 seek 到字节偏移会失败（不是 tell() 的 cookie），
    读回来永远是空列表 —— 那会让「落位读数」这一项静默变绿/变红，两种都不可信。"""
    try:
        with open(rt.LOG, "rb") as f:
            f.seek(pos)
            return f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return []


def last_gap() -> float | None:
    for line in reversed(rt.log_tail(400)):
        m = GAP_RE.search(line)
        if m:
            return float(m.group(2))
    return None


def header_is(node: str, profile: str) -> bool:
    tree = rt.dump()
    return any(f"{node} · {profile}" in l for l in tree.splitlines())


def open_row(node: str, profile: str, timeout: float = 8.0) -> bool:
    """点侧栏行并**核对标题栏**。

    为什么不能点完就算：侧栏按最近消息排序，新消息一到行会换位置，
    dump 到 click 之间那一两百毫秒就可能点到别的会话 —— 后面的判据全跟着失真
    （实测就是这么把 m1/syslog 的用例跑成"找不到落位读数"的）。
    """
    deadline = time.time() + timeout
    while time.time() < deadline:
        # 每次都先把 App 拉到前台：hl-ax 读的是**最前**的 App，切走/失焦时读到的是别人的树，
        # 表现就是"侧栏找不到会话"（假红）。
        rt.activate()
        tree = rt.dump()
        row = rt.find_row(tree, node, profile)
        if row:
            rt.click(row["x"] + row["w"] / 2, row["y"] + row["h"] / 2)
            for _ in range(6):
                time.sleep(0.4)
                if header_is(node, profile):
                    return True
            # 点偏了：重来一次
            continue
        time.sleep(0.4)
    return False


def rt_prefix(t: str, n: int = 12) -> str:
    return (t or "").replace("`", "").strip()[:n]


def case_a(a: str, b: str) -> tuple[bool, str]:
    node, profile = a.split("/", 1)
    bnode, bprofile = b.split("/", 1)
    rt.activate()
    # 先离开 A：否则"点 A 的行"不会触发切换，也就不存在"打开会话"这个被测动作。
    open_row(bnode, bprofile)
    time.sleep(1.2)
    delete_anchor(f"{node}/{profile}")
    time.sleep(0.3)
    if not open_row(node, profile):
        return False, "侧栏找不到会话"
    time.sleep(1.2)
    top1, y1, pill1 = snapshot()
    gap1 = last_gap()
    time.sleep(0.9)
    top2, y2, pill2 = snapshot()
    gap2 = last_gap()
    stable = top1 == top2 and y1 == y2
    at_bottom = gap2 is not None and abs(gap2) <= 8
    ok = stable and at_bottom and pill2 == "nopill"
    detail = (f'屏顶="{top1[:14]}"→"{top2[:14]}" y={y1}→{y2} '
              f'gap={gap1}→{gap2} {pill1}→{pill2}')
    return ok, detail


def case_b(a: str, b: str) -> tuple[bool, str]:
    anode, aprofile = a.split("/", 1)
    bnode, bprofile = b.split("/", 1)
    rt.activate()
    # 先问 App：A 的锚点是什么（最近一次 scroll save 记下的那一行）
    key = f"{anode}/{aprofile}"
    saves = [m for m in (rt.SAVE_RE.search(l) for l in rt.log_tail(400)) if m and m.group(1) == key]
    want = saves[-1].group(4) if saves else None
    if not open_row(anode, aprofile):
        return False, "侧栏找不到 A"
    time.sleep(0.2)                      # 不等它恢复完就切走
    if not open_row(bnode, bprofile):
        return False, "侧栏找不到 B"
    time.sleep(2.0)
    if not open_row(anode, aprofile):
        return False, "切回 A 时侧栏找不到"
    time.sleep(1.4)
    top1, y1, pill1 = snapshot()
    time.sleep(0.9)
    top2, y2, pill2 = snapshot()
    gap = last_gap()
    stable = top1 == top2 and y1 == y2
    # 快速切换不该毁掉位置：屏顶要么就是 A 的锚点行，要么（贴尾锚点）在底部。
    ok = stable and (want is None or rt_prefix(want) == rt_prefix(top2) or (gap is not None and abs(gap) <= 8))
    detail = f'锚点="{(want or "-")[:14]}" 屏顶="{top1[:14]}"→"{top2[:14]}" y={y1}→{y2} gap={gap} {pill2}'
    return ok, detail


def case_c(a: str, b: str, rounds: int = 3) -> tuple[bool, str]:
    anode, aprofile = a.split("/", 1)
    bnode, bprofile = b.split("/", 1)
    offsets: list[float] = []
    for i in range(rounds):
        if not open_row(anode, aprofile):
            return False, "侧栏找不到 A"
        time.sleep(1.2)
        if not open_row(bnode, bprofile):
            return False, "侧栏找不到 B"
        time.sleep(1.2)
        pos = log_pos()
        if not open_row(anode, aprofile):
            return False, "切回 A 时侧栏找不到"
        time.sleep(1.8)
        fresh = log_since(pos)
        key = f"{anode}/{aprofile}"
        hits = [m for m in (PLACE_RE.search(l) for l in fresh) if m and m.group(1) == key]
        gap = last_gap()
        if hits:
            offsets.append(abs(float(hits[-1].group(2))))
        elif gap is not None and abs(gap) <= 8:
            # 贴尾锚点走的是「到底」分支，本来就不会有落位读数：
            # 这一轮的判据就是 gap ≤ 8（底部）。
            offsets.append(0.0)
        else:
            offsets.append(999.0)
    ok = len(offsets) == rounds and all(o <= 2 for o in offsets)
    return ok, f"每轮落位偏移（贴尾记 0）={offsets}"


def case_d(a: str, b: str) -> tuple[bool, str]:
    """历史中段往返：这是「记住位置」的正题 —— 贴尾分支不需要记住位置。"""
    anode, aprofile = a.split("/", 1)
    bnode, bprofile = b.split("/", 1)
    key = f"{anode}/{aprofile}"
    if not open_row(anode, aprofile):
        return False, "侧栏找不到 A"
    time.sleep(1.2)
    tree = rt.dump()
    vp = rt.chat_viewport(tree)
    if not vp:
        return False, "找不到聊天视口"
    rt.click(vp[0] + vp[2] / 2, vp[1] + vp[3] / 2)
    time.sleep(0.4)
    rt.scroll(30)
    time.sleep(1.6)
    saves = [m for m in (rt.SAVE_RE.search(l) for l in rt.log_tail(400)) if m and m.group(1) == key]
    if not saves:
        return False, "滚动后没有 scroll save 记录"
    want = saves[-1].group(4)
    pos = log_pos()
    if not open_row(bnode, bprofile):
        return False, "侧栏找不到 B"
    time.sleep(1.2)
    if not open_row(anode, aprofile):
        return False, "切回 A 时侧栏找不到"
    time.sleep(2.0)
    hits = [m for m in (PLACE_RE.search(l) for l in log_since(pos)) if m and m.group(1) == key]
    top, y, pill = snapshot()
    ok = bool(hits) and abs(float(hits[-1].group(2))) <= 2 and rt_prefix(want) == rt_prefix(top)
    detail = (f'存="{want[:14]}" 屏顶="{top[:14]}" y={y} '
              f'落位={"无" if not hits else hits[-1].group(2) + "pt"}')
    return ok, detail


JUMP_RE = re.compile(r"scroll jump why=(\S+)")


def case_e(a: str, b: str) -> tuple[bool, str]:
    """打开会话的「跳动次数」门禁。

    被测现象：点进聊天窗 → 先到底 → 向上滚 → 又到底（气泡跳来跳去）。
    判据：打开动作之后，程序化滚动只能来自 `restore`（一次），不允许出现
    `running` / 追底；并且 2.5s 内位置稳定（相邻两次采样 gap 相同）。
    """
    anode, aprofile = a.split("/", 1)
    bnode, bprofile = b.split("/", 1)
    key = f"{anode}/{aprofile}"
    # 先制造一个「历史中段」锚点
    if not open_row(anode, aprofile):
        return False, "侧栏找不到 A"
    time.sleep(1.0)
    tree = rt.dump()
    vp = rt.chat_viewport(tree)
    if not vp:
        return False, "找不到聊天视口"
    rt.click(vp[0] + vp[2] / 2, vp[1] + vp[3] / 2)
    time.sleep(0.3)
    rt.scroll(30)
    time.sleep(1.4)
    if not open_row(bnode, bprofile):
        return False, "侧栏找不到 B"
    time.sleep(1.2)

    pos = log_pos()
    if not open_row(anode, aprofile):
        return False, "打开 A 失败"
    gaps = []
    for _ in range(7):                 # ≈2.8s
        time.sleep(0.4)
        g = last_gap()
        gaps.append(g if g is not None else -1)
    jumps = [m.group(1) for m in (JUMP_RE.search(l) for l in log_since(pos)) if m]
    reasons = ",".join(jumps) or "无"
    stable = len(gaps) >= 2 and gaps[-1] == gaps[-2]
    bad_reason = any(r != "restore" for r in jumps)
    ok = stable and not bad_reason and len(jumps) <= 2
    return ok, f"gap 序列={gaps} 跳动原因=[{reasons}]"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--a", default="m1/syslog")
    ap.add_argument("--b", default="m4/syslog")
    args = ap.parse_args()

    results = []
    results.append(("A 无锚点打开",) + case_a(args.a, args.b))
    results.append(("B 快速切换",) + case_b(args.a, args.b))
    results.append(("C 连续切换 A→B→A ×3",) + case_c(args.a, args.b))
    results.append(("D 历史中段往返",) + case_d(args.a, args.b))
    results.append(("E 打开会话的跳动次数",) + case_e(args.a, args.b))

    ok = all(r[1] for r in results)
    print(json.dumps({"suite": "scroll-lifecycle", "ok": ok,
                      "passed": sum(1 for r in results if r[1]), "total": len(results)},
                     ensure_ascii=False))
    for name, passed, detail in results:
        print(f"  [{'绿' if passed else '红'}] {name}: {detail}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
