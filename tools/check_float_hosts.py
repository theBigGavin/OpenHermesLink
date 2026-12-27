#!/usr/bin/env python3
"""浮窗宿主的静态门禁：两个把 App 搞崩过的约定，钉成可复跑检查。

    ~/hermes_space/hermeslink/.venv/bin/python tools/check_float_hosts.py

检查项：
1. 每一处把会话里的 WebView 挂进 AndroidView 的工厂，都必须在 addView 之前把旧父容器摘掉
   —— 全屏与浮窗会先后挂同一个实例，漏一处就是 "already has a parent" 崩溃（0.7.16 实测）。
   多会话之后这条更要紧：同时活着的实例从 1 个变成 N 个，每个都要走同一条规矩。
2. 会话必须是"一个小程序一个"（0.7.20）：`MiniAppSession.view(` 必须带 app 参数，
   旧的单会话 API（`.app` / `.collapsed` / `.floatX` / `.floatY`）不能再出现在宿主里
   —— 否则又回到"打开第二个小程序把第一个会话冲掉"。
3. 页面必须支持 `body.hl-float` 隐藏控制条，宿主必须真的去切这个类
   —— 否则浮窗里会有一层条挡住画面。

只做源码级检查，不跑设备；它挡的是"改回去"这类回归，不是运行时行为。
"""
from __future__ import annotations

import pathlib
import re
import sys

REPO = pathlib.Path(__file__).resolve().parent.parent
APP = REPO / "app/app/src/main/java/cd/hermes/hermeslink"
PAGE = REPO / "gw/vnc/index.html"
results: list[tuple[str, bool, str]] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    results.append((label, ok, detail))
    # detail 是"失败时该怎么修"，通过时说它只会让人以为挂了。
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail and not ok else ''}")


def host_files() -> list[pathlib.Path]:
    return [p for p in APP.glob("*.kt") if "MiniAppSession.view(" in p.read_text(encoding="utf-8")]


def main() -> int:
    files = host_files()
    check("找得到 WebView 宿主", bool(files), str([f.name for f in files]))
    for f in files:
        src = f.read_text(encoding="utf-8")
        for idx, line in enumerate(src.splitlines(), 1):
            if "MiniAppSession.view(" not in line:
                continue
            window = "\n".join(src.splitlines()[idx - 1: idx + 6])
            detach = "removeView" in window
            check(f"{f.name}:{idx} 挂载前摘掉旧父容器", detach,
                  "缺少 (parent as? ViewGroup)?.removeView(...)" if not detach else "")
            # view(ctx, app)：少了 app 参数就是回到"整个 App 只有一个 WebView"。
            call = line.split("MiniAppSession.view(", 1)[1]
            check(f"{f.name}:{idx} view() 带会话参数", "," in call.split(")")[0],
                  "MiniAppSession.view( 必须传 app，单实例会话已被多会话取代")

    legacy = re.compile(r"MiniAppSession\.(app|collapsed|floatX|floatY)\b")
    legacy_hits = [
        f"{p.name}:{i}"
        for p in APP.glob("*.kt")
        if p.name != "MiniAppSession.kt"
        for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
        if legacy.search(line)
    ]
    check("宿主不再引用单会话 API", not legacy_hits, ", ".join(legacy_hits))

    page = PAGE.read_text(encoding="utf-8")
    check("页面支持隐藏控制条（body.hl-float）", "body.hl-float #bar" in page)

    hosts = "\n".join(p.read_text(encoding="utf-8") for p in APP.glob("*.kt"))
    check("宿主真的切 hl-float 类", "classList.toggle('hl-float'" in hosts or 'classList.toggle(\'hl-float\'' in hosts)

    failed = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(failed)}/{len(results)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
