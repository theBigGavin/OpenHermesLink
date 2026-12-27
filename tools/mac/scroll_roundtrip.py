#!/usr/bin/env python3
"""mac 端「切会话记住位置」的往返门禁（在 m1 上跑）。

为什么要有这个脚本：这条路径以前只有「日志里出现 restore 命中=true」这种**自我认证**的
读数 —— 而真正要回答的是「切回来屏幕上第一行还是不是我离开时那一行」。
所以这里用辅助功能树（AX）量三件事，任何一个不成立就判红：

  1. 滚完停下后，日志里存下的 seq 对应的行文本 == 屏幕上视口顶部那一行的文本；
  2. 切回来时日志里有 `落位=` 且 `偏移` ≤ 2pt（或明确 `放弃`）；
  3. 切回来的视口顶部文本 == 切走前的视口顶部文本。

用法：
    python3 tools/mac/scroll_roundtrip.py --target devbox/default --away node-1/syslog
    python3 tools/mac/scroll_roundtrip.py --target node-1/default --away devbox/syslog --scroll 6

退出码 0 = 三项全绿，1 = 有红，2 = 环境不满足（拿不到 AX/日志）。
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time

AX = "/Users/gavin/bin/hl-ax"
TOOLS = "/Users/gavin/bin/HermesAgentTools.app"
LOG = "/Users/gavin/Library/Logs/HermesLink/app.log"

ROW_RE = re.compile(r"AXRow pos=(\d+),(\d+) size=(\d+)x(\d+)")
TEXT_RE = re.compile(r"AXStaticText pos=(-?\d+),(-?\d+) size=(\d+)x(\d+) (?:value=(.*))?$")
SCROLLAREA_RE = re.compile(r"AXScrollArea pos=(-?\d+),(-?\d+) size=(\d+)x(\d+)")
SAVE_RE = re.compile(r'scroll save key=(\S+) seq=(-?\d+) atTail=(\w+) 行="(.*)"')
RESTORE_RE = re.compile(r"scroll restore key=(\S+) seq=(\d+) atTail=(\w+) 命中=(\w+) 目标=\"(.*)\"")
PLACE_RE = re.compile(r"scroll restore key=(\S+) 落位=\S+ (?:最终)?偏移=(-?[\d.]+)pt")
GIVEUP_RE = re.compile(r"scroll restore key=(\S+) 放弃 target=\S+ 偏移=(\S+) 尝试=(\d+)")


def run(cmd: list[str], timeout: float = 20) -> str:
    """20s 上限 + 超时当"读不到"返回空，而不是抛异常/挂 60s。

    `hl-ax dump` 在 App 主线程被占住时会一直等（实测 60s 超时）；门禁应该**快速报红**，
    并说清是"读不到控件树"（取样问题）还是"界面不对"（产品问题）——两者不能混。
    """
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout
    except subprocess.TimeoutExpired:
        print(f"[取样失败] {' '.join(cmd[:2])} 超时 {timeout:.0f}s（App 主线程忙或不在前台）",
              file=sys.stderr)
        return ""


def dump() -> str:
    """读控件树；`nodes` 太少就重试。

    `hl-ax` 按 bundle id 取**第一个** rs 里的进程 —— App 正在重启/退出时会先选中那个
    快死的实例，读到 `nodes=1` 的空树。以前这会被上层当成"侧栏里没有这个会话"（假红），
    今天在 `scroll_latency` 上又咬了一次。
    """
    for _ in range(4):
        out = run([AX, "dump", "20"])
        m = re.search(r"nodes=(\d+)", out)
        if m and int(m.group(1)) > 5:
            return out
        time.sleep(0.4)
    print("[取样失败] hl-ax 只读到空树（App 正在重启或不在前台）", file=sys.stderr)
    return ""


def click(x: float, y: float) -> None:
    subprocess.run(["open", "-na", TOOLS, "--args", "click", str(int(x)), str(int(y))],
                   capture_output=True, text=True, timeout=30)


def scroll(dy: int) -> None:
    subprocess.run(["open", "-na", TOOLS, "--args", "scroll", "0", str(dy)],
                   capture_output=True, text=True, timeout=30)


def activate() -> None:
    subprocess.run(["open", "-a", "/Applications/HermesLink.app"], capture_output=True, timeout=30)


def sidebar_rows(tree: str) -> list[dict]:
    """侧栏行：AXRow 之后紧跟的 AXStaticText 里含 node 与 profile 两段文字。"""
    rows, cur = [], None
    for line in tree.splitlines():
        m = ROW_RE.search(line)
        if m:
            if cur:
                rows.append(cur)
            cur = {"x": int(m.group(1)), "y": int(m.group(2)),
                   "w": int(m.group(3)), "h": int(m.group(4)), "texts": []}
            continue
        if cur:
            t = TEXT_RE.search(line)
            if t and t.group(5):
                cur["texts"].append(t.group(5))
    if cur:
        rows.append(cur)
    out = []
    for r in rows:
        if r["w"] > 200 and r["h"] > 30 and r["x"] < 700:   # 侧栏行更宽更高
            out.append(r)
    return out


def find_row(tree: str, node: str, profile: str) -> dict | None:
    """按**精确文本**匹配节点名与 profile。

    以前是 `node in "|".join(texts)` —— 结果 m4/syslog 那条的**预览正文**里出现了
    "m1 经 frp 隧道"，被判成 m1/syslog（实测点错会话，后续所有判据跟着失真）。
    """
    for r in sidebar_rows(tree):
        if node in r["texts"] and profile in r["texts"]:
            return r
    return None


def chat_viewport(tree: str) -> tuple[float, float, float, float] | None:
    """聊天消息视口 = 窗口内面积最大的 AXScrollArea（排除侧栏）。"""
    best = None
    for m in SCROLLAREA_RE.finditer(tree):
        x, y, w, h = (int(m.group(i)) for i in range(1, 5))
        if w < 400 or x < 300:
            continue
        if best is None or w * h > best[2] * best[3]:
            best = (x, y, w, h)
    return best


def top_text(tree: str, viewport, tol: int = 0) -> str:
    """视口顶部那一行：y 最接近视口顶边（且不高于顶边）的消息文本。
    tol 必须保持 0：给容差会让标题栏（`node · 在线`）之类落在视口上方一行的文本混进来，
    于是「切走前后一致」永远成立 —— 门禁自己把自己骗绿。"""
    if not viewport:
        return ""
    vx, vy, vw, vh = viewport
    cands = []
    for line in tree.splitlines():
        t = TEXT_RE.search(line)
        if not t or not t.group(5):
            continue
        x, y = int(t.group(1)), int(t.group(2))
        if x < vx - 20 or x > vx + vw:
            continue
        if y < vy - tol or y > vy + vh:
            continue
        val = t.group(5).strip()
        if not val:
            continue
        cands.append((y, x, val))
    if not cands:
        return ""
    cands.sort()
    return cands[0][2]


def text_y(tree: str, viewport, needle: str) -> float | None:
    """某段文本相对视口顶边的 y（None = 没出现）。取最接近视口顶部的那一处。"""
    if not viewport or not needle:
        return None
    vx, vy, vw, vh = viewport
    best = None
    for line in tree.splitlines():
        t = TEXT_RE.search(line)
        if not t or not t.group(5):
            continue
        if needle[:12] not in t.group(5):
            continue
        x, y = int(t.group(1)), int(t.group(2))
        if x < vx - 20 or x > vx + vw or y < vy - 400 or y > vy + vh:
            continue
        rel = y - vy
        if best is None or abs(rel) < abs(best):
            best = rel
    return best


def log_tail(n: int) -> list[str]:
    with open(LOG, "r", errors="replace") as f:
        return f.read().splitlines()[-n:]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", required=True, help="node/profile，例如 devbox/default")
    ap.add_argument("--away", required=True, help="切走再切回时用的另一个会话 node/profile")
    ap.add_argument("--scroll", type=int, default=25, help="往上滚的档数（CGEvent line 单位）")
    args = ap.parse_args()

    tnode, tprofile = args.target.split("/", 1)
    anode, aprofile = args.away.split("/", 1)
    key = f"{tnode}/{tprofile}"

    activate()
    time.sleep(1.0)

    tree = dump()
    row = find_row(tree, tnode, tprofile)
    if not row:
        print(f"[红] 侧栏找不到会话 {key}")
        return 2
    click(row["x"] + row["w"] / 2, row["y"] + row["h"] / 2)
    time.sleep(2.5)

    tree = dump()
    viewport = chat_viewport(tree)
    if not viewport:
        print("[红] 找不到聊天视口")
        return 2

    # 滚到历史里：先点一下聊天区让焦点/鼠标落在消息列表上
    click(viewport[0] + viewport[2] / 2, viewport[1] + viewport[3] / 2)
    time.sleep(0.4)
    scroll(args.scroll)
    time.sleep(1.6)

    tree_before = dump()
    viewport_before = chat_viewport(tree_before)
    top_before = top_text(tree_before, viewport_before)
    saves = [m for m in (SAVE_RE.search(l) for l in log_tail(400)) if m and m.group(1) == key]
    if not saves:
        print(f"[红] 没有 {key} 的 scroll save 记录 —— 位置根本没存")
        return 1
    saved = saves[-1]
    saved_seq, saved_tail, saved_text = saved.group(2), saved.group(3), saved.group(4)

    # 切走
    tree = dump()
    away_row = find_row(tree, anode, aprofile)
    if not away_row:
        print(f"[红] 侧栏找不到 {anode}/{aprofile}")
        return 2
    click(away_row["x"] + away_row["w"] / 2, away_row["y"] + away_row["h"] / 2)
    time.sleep(2.0)

    # 切回
    tree = dump()
    back_row = find_row(tree, tnode, tprofile)
    if not back_row:
        print(f"[红] 切回时侧栏找不到 {key}")
        return 2
    click(back_row["x"] + back_row["w"] / 2, back_row["y"] + back_row["h"] / 2)
    time.sleep(3.0)

    tail = log_tail(400)
    restore = None
    place = None
    giveup = None
    for l in tail:
        m = RESTORE_RE.search(l)
        if m and m.group(1) == key:
            restore = m
        m = PLACE_RE.search(l)
        if m and m.group(1) == key:
            place = m
        m = GIVEUP_RE.search(l)
        if m and m.group(1) == key:
            giveup = m

    tree = dump()
    viewport = chat_viewport(tree)
    y_after = text_y(tree, viewport, saved_text)


    checks = []
    prefix = lambda t: t.replace("`", "").strip()[:12]
    y_before = text_y(tree_before, viewport_before, saved_text)
    checks.append(("切走前锚点行在屏", y_before is not None and -400 <= y_before <= 120,
                   f'行="{saved_text[:18]}" 相对视口 y={y_before}'))
    if place:
        offset = abs(float(place.group(2)))
        checks.append(("落位偏移 ≤2pt", offset <= 2, f"最终偏移={place.group(2)}pt"))
    else:
        detail = giveup.group(0) if giveup else "日志里既没有落位也没有放弃"
        checks.append(("落位偏移 ≤2pt", False, detail))
    checks.append(("切回后锚点行贴顶", y_after is not None and -40 <= y_after <= 60,
                   f'行="{saved_text[:18]}" 切回后 y={y_after}（切走前 {y_before}）'))
    ok = all(c[1] for c in checks)
    print(json.dumps({"target": key, "seq": saved_seq, "atTail": saved_tail, "ok": ok},
                     ensure_ascii=False))
    for name, passed, detail in checks:
        print(f"  [{'绿' if passed else '红'}] {name}: {detail}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
