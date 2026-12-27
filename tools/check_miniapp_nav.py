#!/usr/bin/env python3
"""小应用浮窗的**导航/可见性**门禁（0.7.20 用户实测的两个回归）。

    ~/hermes_space/hermeslink/.venv/bin/python tools/check_miniapp_nav.py

钉住的两条：

1. **进小程序页之前必须已经切会话**。浮窗是按会话画的一层，如果导航先发生、会话后切
   （例如只在页面的 `LaunchedEffect` 里 `enter`），新页面首帧会画出**上一个**会话的浮窗 ——
   用户实测："先出现远程桌面窗口，然后再跳到新的小应用"。
   所以每一处 `nav.navigate("miniapp/…)` 前面几行内必须出现 `MiniAppSession.enter(`
   （从浮窗回全屏那条路是 `expandToFull(`）。

2. **浮层可见性看路由**，不看 `mode`。`mode` 由页面里的效果异步改，晚一帧；把判据写回
   `mode == Float` 就会把闪回带回来。所以浮层条件里必须出现 `onMiniAppPage`。

只做源码级检查，不跑设备。
"""
from __future__ import annotations

import pathlib
import sys

REPO = pathlib.Path(__file__).resolve().parent.parent
APP = REPO / "app/app/src/main/java/cd/hermes/hermeslink"
results: list[tuple[str, bool, str]] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    results.append((label, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'}  {label}{((' — ' + detail) if detail and not ok else '')}")


def main() -> int:
    nav_file = APP / "MainActivity.kt"
    src = nav_file.read_text(encoding="utf-8")
    lines = src.splitlines()
    sites = 0
    for idx, line in enumerate(lines):
        if 'nav.navigate("miniapp/' not in line:
            continue
        sites += 1
        window = "\n".join(lines[max(0, idx - 6): idx + 1])
        switched = "MiniAppSession.enter(" in window or "MiniAppSession.expandToFull(" in window
        check(f"MainActivity.kt:{idx + 1} 进页面前切换会话", switched,
              "导航前没有 MiniAppSession.enter/expandToFull —— 会闪出上一个会话的浮窗")
    check("找得到小程序导航入口", sites > 0, str(sites))

    # 浮层条件必须由路由驱动
    check("浮层可见性由路由决定（onMiniAppPage）", "onMiniAppPage" in src,
          "缺少 onMiniAppPage 判据：只按 mode 判断会在新页面首帧闪回旧浮窗")
    check("浮层条件确实用了它", "!onMiniAppPage &&" in src or "if (!onMiniAppPage" in src)

    failed = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(failed)}/{len(results)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
