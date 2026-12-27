#!/usr/bin/env python3
"""SDK 方法清单比对：文档 §3 的表必须与 hermeslink.js 导出逐条对上。

为什么需要：`docs/MINIAPP-DEV-GUIDE.md` 的「## 3. SDK 接口逐条对照代码」是照
`hermeslink.js` 抄的，但"照抄"没有机器判据时迟早漂移（漏一个方法 / 编一个不存在的方法）。
本脚本从两处抽同一份方法面做集合差：缺一条或编一条都判红。

    用法（仓库根）:
    python3 miniapps/tools/sdk_surface.py

真源：
  · `app/app/src/main/assets/miniapp/hermeslink.js`（五端共用 SDK，页面唯一入口）
  · `docs/MINIAPP-DEV-GUIDE.md` 的「## 3.」表（第一列的 `` `代码` ``）

退出码：0 = 完全对上；1 = 有缺 / 有编 / 找不到结构。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SDK = ROOT / "app" / "app" / "src" / "main" / "assets" / "miniapp" / "hermeslink.js"
GUIDE = ROOT / "docs" / "MINIAPP-DEV-GUIDE.md"

# 不是页面 API：宿主→页面的内部回包入口。文档不需要列它。
INTERNAL = {"__resolve"}


def _strip_js(js: str) -> str:
    """去掉字符串与注释，留下结构字符 —— 免得字符串里的 `{}` 把括号配对带偏。"""
    out: list[str] = []
    i, n = 0, len(js)
    while i < n:
        c = js[i]
        if c in "\"'`":
            quote = c
            i += 1
            while i < n:
                if js[i] == "\\":
                    i += 2
                    continue
                if js[i] == quote:
                    i += 1
                    break
                i += 1
            out.append('""')
            continue
        if c == "/" and i + 1 < n and js[i + 1] == "/":
            while i < n and js[i] != "\n":
                i += 1
            continue
        if c == "/" and i + 1 < n and js[i + 1] == "*":
            i += 2
            while i + 1 < n and not (js[i] == "*" and js[i + 1] == "/"):
                i += 1
            i += 2
            continue
        out.append(c)
        i += 1
    return "".join(out)


def _skip_function(s: str, i: int) -> int:
    """i 指向 `function`；跳到函数体结束，返回下一个未消费的下标。"""
    j = s.find("{", i)
    if j < 0:
        return i
    depth = 0
    while j < len(s):
        if s[j] == "{":
            depth += 1
        elif s[j] == "}":
            depth -= 1
            if depth == 0:
                return j + 1
        j += 1
    return len(s)


def _parse_object(s: str, i: int):
    """把 s[i]（`{`）解析成 dict：key -> 'function' | {子对象} | '标量'。"""
    assert s[i] == "{"
    i += 1
    obj: dict = {}
    while i < len(s):
        while i < len(s) and s[i] in " \t\r\n,":
            i += 1
        if i >= len(s) or s[i] == "}":
            return obj, i + 1
        m = re.match(r"[A-Za-z_$][\w$]*", s[i:])
        if not m:
            i += 1
            continue
        key = m.group(0)
        i += len(key)
        while i < len(s) and s[i] in " \t\r\n":
            i += 1
        if i >= len(s) or s[i] != ":":
            continue
        i += 1
        while i < len(s) and s[i] in " \t\r\n":
            i += 1
        if i < len(s) and s[i] == "{":
            child, i = _parse_object(s, i)
            obj[key] = child
        elif s[i : i + 8] == "function":
            i = _skip_function(s, i)
            obj[key] = "function"
        else:
            start = i
            while i < len(s) and s[i] not in ",}":
                i += 1
            obj[key] = s[start:i].strip()
    return obj, i


def sdk_surface() -> set[str]:
    """从 hermeslink.js 的 `var api = {...}` 抽出页面面方法（叶子路径，不带 hermeslink. 前缀）。"""
    js = _strip_js(SDK.read_text(encoding="utf-8"))
    m = re.search(r"var\s+api\s*=\s*\{", js)
    if not m:
        raise SystemExit("FAIL  找不到 `var api = {`（SDK 结构变了？）")
    api, _ = _parse_object(js, js.index("{", m.start()))
    surface: set[str] = set()
    for key, value in api.items():
        if key in INTERNAL:
            continue
        if isinstance(value, dict):
            for sub in value:
                surface.add(f"{key}.{sub}")
        else:
            surface.add(key)
    return surface


def guide_surface() -> set[str]:
    """从指南「## 3.」表的**第一列** `` `代码` `` 抽出方法名（归一：去前缀、去参数）。"""
    text = GUIDE.read_text(encoding="utf-8")
    m = re.search(r"^##\s*3\b.*?$(.*?)(?=^##\s*4\b)", text, re.S | re.M)
    if not m:
        raise SystemExit("FAIL  指南里找不到「## 3.」到「## 4.」的小节")
    leaves: set[str] = set()
    for line in m.group(1).splitlines():
        cell = re.match(r"\|\s*`([^`]+)`\s*\|", line)
        if not cell:
            continue
        token = cell.group(1).strip().replace("hermeslink.", "")
        token = re.sub(r"\(.*$", "", token).strip()
        if token:
            leaves.add(token)
    return leaves


def main() -> int:
    expected = sdk_surface()
    documented = guide_surface()
    missing = expected - documented
    extra = documented - expected

    print(f"hermeslink.js 导出（叶子）: {len(expected)} 条；指南 §3 表: {len(documented)} 条")
    for t in sorted(expected):
        print(f"  {'OK  ' if t in documented else 'MISS'} {t}")
    print()
    print(f"matched {len(expected & documented)}/{len(expected)}")
    if missing:
        print(f"FAIL  指南漏列 {len(missing)}: {', '.join(sorted(missing))}")
    if extra:
        print(f"FAIL  指南多列（SDK 没有） {len(extra)}: {', '.join(sorted(extra))}")
    ok = not missing and not extra
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
