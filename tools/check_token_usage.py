#!/usr/bin/env python3
"""聊天面的视图必须真的用上设计 token，不能只把 token 补进 DesignTokens.swift。

扫描面是**所有视图文件**：`macos/Sources/HermesLink/**/*.swift` 里含有 `body:` 的文件
（story M-2c 起，不再只查四个聊天面文件 —— 之前的窄扫描让 `ContactRow` 的裸值漏网）。

规则：
  * 不允许裸色值字面量：`Color(red:` / `Color(hex:` / `#RRGGBB`；
  * `.padding(...)`、`spacing:`、`cornerRadius:`、`.frame(width: ...)` 的实参
    不得是裸数字。`0` 与 `1` 是允许的字面量（无/发丝线），其余必须走 token
    或由 token 推导（例如 `Ux.spaceXs`、`Ux.hairline * 2`）。

显式白名单（可审查，不靠正则猜）：
  * `0`、`1` —— 无间距 / 一条发丝线；
  * `.frame(maxWidth:/maxHeight:/minWidth:/minHeight:)` —— 窗口约束，不是间距 token；
  * `WindowMetrics.*` —— macOS 专有窗口尺寸（见 `MacMetrics.swift`）；
  * `SettingsMetrics.*` / `ChipMetrics.*` / `EmptyMetrics.*` / `BubbleMetrics.*` ——
    由 `Ux` 派生的版式常量，集中定义而非散落。

色值只有一份：DesignTokens.swift 里的 `Ux.*Light` / `Ux.*Dark`。视图通过
`Ux.surface(scheme)` 这类访问器取色，不在这里再写 0xRRGGBB。

用法：
  python3 tools/check_token_usage.py
  python3 tools/check_token_usage.py --root <repo> [file ...]
"""
from __future__ import annotations

import argparse
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
SOURCE_DIR = pathlib.Path("macos/Sources/HermesLink")

COLOR_PATTERNS = [
    (re.compile(r"\bColor\s*\(\s*red\s*:"), "裸色值 Color(red:)"),
    (re.compile(r"\bColor\s*\(\s*hex\s*:"), "裸色值 Color(hex:)"),
    (re.compile(r"(?<![\w])#(?:[0-9A-Fa-f]{8}|[0-9A-Fa-f]{6}|[0-9A-Fa-f]{3})\b"), "裸色值 #RRGGBB"),
]

# 允许的字面量：0 / 1（无间距、发丝线）。
ALLOWED_NUMBERS = {"0", "1"}
# 窗口约束字段：不是间距 token，显式放行（只查 width:，其余几何键不参与）。
WINDOW_FRAME_KEYS = ("maxWidth:", "maxHeight:", "minWidth:", "minHeight:")
BARE_NUMBER = re.compile(r"(?<![\w.])[+-]?\d+(?:\.\d+)?(?![\w.])")
# 命名 token / 版式常量。新增一组常量时把命名空间登记在这里，别放宽成"任何标识符"。
TOKEN_NAMESPACES = (
    "Ux",
    "ChatMetrics",
    "SettingsMetrics",
    "WindowMetrics",
    "ChipMetrics",
    "EmptyMetrics",
    "BubbleMetrics",
    "AboutMetrics",
)
TOKEN_REF = re.compile(r"\b(?:" + "|".join(TOKEN_NAMESPACES) + r")\.")
VIEW_BODY = re.compile(r"\bbody\s*:")


def discover_views(root: pathlib.Path) -> list[pathlib.Path]:
    """所有视图文件：源码目录里含 `body:` 的 Swift 文件。"""
    base = root / SOURCE_DIR
    if not base.exists():
        return []
    return sorted(p for p in base.rglob("*.swift")
                  if VIEW_BODY.search(p.read_text(encoding="utf-8")))


def strip_comment(line: str) -> str:
    """去掉行尾 // 注释；字符串里的 // 目前这四个文件没有，保持简单可读。"""
    return line.split("//", 1)[0]


def split_args(text: str) -> list[str]:
    """按顶层逗号切参数（忽略嵌套括号里的逗号）。"""
    args, depth, start = [], 0, 0
    for i, ch in enumerate(text):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif ch == "," and depth == 0:
            args.append(text[start:i].strip())
            start = i + 1
    tail = text[start:].strip()
    if tail:
        args.append(tail)
    return args


def balanced(text: str, open_at: int) -> str:
    """返回 text[open_at] == '(' 起、配对右括号内的内容（不含括号）。"""
    depth = 0
    for i in range(open_at, len(text)):
        if text[i] == "(":
            depth += 1
        elif text[i] == ")":
            depth -= 1
            if depth == 0:
                return text[open_at + 1 : i]
    return text[open_at + 1 :]


def bare_number_in(expr: str) -> bool:
    """实参里有没有裸数字（0/1 例外；含 token 的推导表达式放行）。"""
    expr = re.sub(r'"(?:\\.|[^"])*"', '""', expr)
    for num in BARE_NUMBER.findall(expr):
        if num in ALLOWED_NUMBERS:
            continue
        if TOKEN_REF.search(expr):
            continue
        return True
    return False


def scan(path: pathlib.Path) -> list[str]:
    problems: list[str] = []
    text = path.read_text(encoding="utf-8")
    code_lines = []
    for number, raw in enumerate(text.splitlines(), 1):
        code = strip_comment(raw)
        code_lines.append(code)
        for pattern, reason in COLOR_PATTERNS:
            if pattern.search(code):
                problems.append(f"{path}:{number}: {reason}: {raw.strip()}")
                break

    code = "\n".join(code_lines)

    for m in re.finditer(r"\.padding\s*\(", code):
        open_at = code.index("(", m.start())
        for arg in split_args(balanced(code, open_at)):
            if bare_number_in(arg):
                line = code.count("\n", 0, m.start()) + 1
                problems.append(f"{path}:{line}: .padding 的实参是裸数字: {arg}")
                break

    for m in re.finditer(r"\.frame\s*\(", code):
        open_at = code.index("(", m.start())
        frame_args = split_args(balanced(code, open_at))
        # 窗口约束（maxWidth/maxHeight/minWidth/minHeight）显式放行；只检查固定 width。
        if any(arg.startswith(WINDOW_FRAME_KEYS) for arg in frame_args):
            continue
        for arg in frame_args:
            if not arg.startswith("width:"):
                continue
            value = arg.split(":", 1)[1].strip()
            if bare_number_in(value):
                line = code.count("\n", 0, m.start()) + 1
                problems.append(f"{path}:{line}: .frame(width:) 的实参是裸数字: {value}")

    for m in re.finditer(r"\b(spacing|cornerRadius)\s*:\s*([^,)\n]+)", code):
        name, value = m.group(1), m.group(2).strip()
        if bare_number_in(value):
            line = code.count("\n", 0, m.start()) + 1
            problems.append(f"{path}:{line}: {name}: 的实参是裸数字: {value}")

    return problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=pathlib.Path, default=ROOT)
    ap.add_argument("files", nargs="*", help="要检查的 Swift 文件（默认：全部含 body: 的视图文件）")
    args = ap.parse_args(argv)

    paths = [pathlib.Path(p) for p in args.files] if args.files else discover_views(args.root)
    if not paths:
        print("没有找到视图文件（macos/Sources/HermesLink/**/*.swift 里含 body:）")
        return 2

    problems: list[str] = []
    for path in paths:
        if not path.exists():
            print(f"缺文件：{path}")
            return 2
        problems.extend(scan(path))

    if problems:
        print("\n".join(problems))
        print(f"token usage: {len(problems)} 处未走 token（{len(paths)} 个文件）")
        return 1
    print(f"token usage: 0 处裸色值/裸尺寸（{len(paths)} 个文件）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
