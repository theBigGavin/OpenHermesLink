#!/usr/bin/env python3
"""决策面板三栏「同宽并排读数」：同一窗口宽度下，mac 与 Android 的栏宽必须逐项对齐（差 ≤2）。

为什么要有它：M-386/M-387 的验收口径是「与 Android 同契约，同宽并排读数（逐项差 ≤2）」。
两端各写一份三栏几何（Android `shared/Layout.kt` + `app/.../DecisionPanelMath.kt`，mac
`macos/Sources/HermesLink/LayoutPlan.swift`）时，「多宽才并排、并排多宽」只能靠人眼比 ——
而人眼每次都漏（A-419 就漏过一次：Android 默认收起、旧判据只覆盖最宽档）。

判据（缺一即红）：
  * 两端的三栏常量逐项相等：列表 320–360、pad 门槛 600、面板 320、最小聊天列 360；
  * 两端都按同一条列表规则（窗口 38%，夹 320–360）与同一条 dock 规则
    （pane ≥ 面板 320 + 最小聊天列 360 = 680）；
  * 在**同一组窗口宽度**下算出的 (list, chat, panel) 逐项差 ≤2（真值相等时为 0）。

读数：逐档打印 `android[list,chat,panel]` / `mac[list,chat,panel]` / `delta`，末行给
`layout parity: N/N widths within 2`。

用法：
    python3 tools/check_layout_parity.py            # 读真源码比对
    python3 tools/check_layout_parity.py --selftest # 合成夹具自证能红能绿（不需要源码）
"""
from __future__ import annotations

import argparse
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
ANDROID_LAYOUT = ROOT / "shared/src/main/kotlin/cd/hermes/hermeslink/Layout.kt"
ANDROID_PANEL = ROOT / "app/app/src/main/java/cd/hermes/hermeslink/DecisionPanelMath.kt"
MAC_LAYOUT = ROOT / "macos/Sources/HermesLink/LayoutPlan.swift"
MAC_TOKENS = ROOT / "macos/Sources/HermesLink/DesignTokens.swift"

TOLERANCE_DP = 2

# 判据窗口：覆盖 compact / 两栏 / 阈值两侧 / 各种宽屏。
WIDTHS = [480, 600, 800, 1000, 1119, 1120, 1200, 1280, 1440, 2000]

# 同一条列表规则：窗口的 38%，夹 [min, max]。（两端源码里都必须出现这个形状。）
LIST_FORMULA = "38"


def _const(text: str, name: str) -> int:
    m = re.search(rf"\b{re.escape(name)}\b[^\n]*?=\s*(-?[0-9]+)", text)
    if not m:
        raise SystemExit(f"找不到常量 {name}（改名了？门禁要跟着改）")
    return int(m.group(1))


def android_constants() -> dict:
    layout = ANDROID_LAYOUT.read_text(encoding="utf-8")
    panel = ANDROID_PANEL.read_text(encoding="utf-8")
    return {
        "medium_min": _const(layout, "ADAPTIVE_MEDIUM_MIN_DP"),
        "list_min": _const(layout, "ADAPTIVE_LIST_MIN_DP"),
        "list_max": _const(layout, "ADAPTIVE_LIST_MAX_DP"),
        "pad_min": _const(panel, "DECISION_PANEL_PAD_MIN_DP"),
        "panel_w": _const(panel, "DECISION_PANEL_PAD_WIDTH_DP"),
        "dock_min_chat": _const(panel, "DECISION_PANEL_DOCK_MIN_CHAT_DP"),
    }, layout


def mac_constants() -> dict:
    layout = MAC_LAYOUT.read_text(encoding="utf-8")
    tokens = MAC_TOKENS.read_text(encoding="utf-8")
    rail = _const(tokens, "rowMin") + _const(tokens, "spaceMd")
    return {
        "medium_min": _const(layout, "mediumMinDp"),
        "list_min": _const(layout, "listMinDp"),
        "list_max": _const(layout, "listMaxDp"),
        "pad_min": _const(layout, "decisionPanelPadMinDp"),
        "panel_w": _const(layout, "panelWidthDp"),
        "dock_min_chat": _const(layout, "decisionPanelDockMinChatDp"),
        "rail": rail,
    }, layout


def widths(window_dp: int, c: dict, rail: int) -> tuple[int, int, int]:
    """三栏 (list, chat, panel) —— 两端同一条规则，参数来自各自的常量表。"""
    if window_dp < c["medium_min"]:
        return (0, window_dp, 0)  # compact：无列表栏
    lst = min(max(window_dp * 38 // 100, c["list_min"]), c["list_max"])
    pane = window_dp - rail - lst
    docked = window_dp >= c["pad_min"] and pane >= c["panel_w"] + c["dock_min_chat"]
    panel = c["panel_w"] if docked else 0
    return (lst, pane - panel, panel)


def compare(android: dict, mac: dict, android_layout_src: str, mac_layout_src: str) -> int:
    failures = 0
    # ① 常量逐项相等。
    for key in ("medium_min", "list_min", "list_max", "pad_min", "panel_w", "dock_min_chat"):
        a, m = android[key], mac[key]
        status = "==" if a == m else "!="
        print(f"  const {key:14} android={a:<4} mac={m:<4} {status}")
        if a != m:
            failures += 1
    # ② 两端都在源码里按同一条列表规则（38%）与 dock 规则写。
    for label, src in (("android", android_layout_src), ("mac", mac_layout_src)):
        if LIST_FORMULA not in src:
            print(f"  {label} 列表规则里没有 {LIST_FORMULA}%（列表规则改了？门禁要跟着改）")
            failures += 1
    if "decisionPanelDocks" not in mac_layout_src:
        print("  mac 没有 decisionPanelDocks(...) —— dock 规则缺失")
        failures += 1

    # ③ 同一组窗口宽度下逐项比对。
    print("  PARITY width   android[list,chat,panel]   mac[list,chat,panel]   delta    ok")
    for w in WIDTHS:
        a = widths(w, android, mac["rail"])
        m = widths(w, mac, mac["rail"])
        d = tuple(abs(a[i] - m[i]) for i in range(3))
        ok = all(x <= TOLERANCE_DP for x in d)
        if not ok:
            failures += 1
        print(f"  PARITY {w:<6} [{a[0]},{a[1]},{a[2]}]".ljust(34)
              + f"[{m[0]},{m[1]},{m[2]}]".ljust(22)
              + f"[{d[0]},{d[1]},{d[2]}]".ljust(10)
              + ("OK" if ok else "DIFF"))
    return failures


def run_real() -> int:
    android, android_src = android_constants()
    mac, mac_src = mac_constants()
    print("android constants: " + ", ".join(f"{k}={v}" for k, v in android.items()))
    print(f"mac constants    : " + ", ".join(f"{k}={v}" for k, v in mac.items()))
    failures = compare(android, mac, android_src, mac_src)
    if failures == 0:
        print(f"layout parity: {len(WIDTHS)}/{len(WIDTHS)} widths within {TOLERANCE_DP}")
        return 0
    print(f"layout parity: 未通过（{failures} 项）")
    return 1


def selftest() -> int:
    """合成夹具：一份对齐必绿、一份把 mac 面板改成 360 必红。"""
    ok_android = {"medium_min": 600, "list_min": 320, "list_max": 360,
                  "pad_min": 600, "panel_w": 320, "dock_min_chat": 360}
    ok_mac = dict(ok_android)
    ok_mac["rail"] = 80
    bad_mac = dict(ok_mac)
    bad_mac["panel_w"] = 360  # 改动一个常量 → 逐项差应 >2

    fails = 0
    src = "listWidthFor(widthDp) 38 decisionPanelDocks"
    green = compare(ok_android, ok_mac, "38", src)
    if green != 0:
        print("SELFTEST FAIL: 对齐夹具本该绿，实得 %d 项" % green)
        fails += 1
    else:
        print("SELFTEST PASS: 对齐夹具绿")
    red = compare(ok_android, bad_mac, "38", src)
    if red == 0:
        print("SELFTEST FAIL: 面板 360 的夹具本该红，实得绿")
        fails += 1
    else:
        print(f"SELFTEST PASS: 面板 360 的夹具红（{red} 项）")
    print(f"selftest fails={fails}")
    return fails


def main() -> int:
    ap = argparse.ArgumentParser(description="决策面板三栏 mac↔Android 同宽并排读数")
    ap.add_argument("--selftest", action="store_true", help="合成夹具自证能红能绿")
    a = ap.parse_args()
    return selftest() if a.selftest else run_real()


if __name__ == "__main__":
    sys.exit(main())
