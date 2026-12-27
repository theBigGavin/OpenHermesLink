#!/usr/bin/env python3
"""多端设计 token 一致性：Android 是唯一真源，mac 侧必须**双向全覆盖**。

旧版只比对两端**同名**的 19 项（间距/圆角/字号），于是 Mac 缺 41 个颜色/行高/字重
token 时仍报 `19/19` —— 判据看不见缺失项，等于没说真话（M-1 被打回的原因）。

现在的判据：
  ① Android 有、Mac 没有            → MISSING（逐条列出）
  ② Mac 有、Android 没有            → EXTRA（多余 token 同样是两套实现）
  ③ 同名 token 数值不等              → MISMATCH
只有三类都为 0 才退出 0。

token 口径（与审计表 `~/.hermes_space/audits/macos-ui-parity-20261106.md` 一致）：
  - `object Tokens` 里全部 `const val UPPER_SNAKE`：颜色 `0x…L`、字号 `*f`、间距/圆角整数；
  - `object Ux` 里真正独立的非数值 token：`TextStyle` / `Typography` / `Dp` 字面量；
  - `Ux` 里 `Tokens.SPACE_X.dp`、`RoundedCornerShape(Tokens.RADIUS_X.dp)` 这类**纯包装**
    不另算一个 token —— 否则同一个事实会被数两遍（RADIUS_CARD 与 radiusCard 是同一份值）。

命名映射：Android `BODY_SM_SP` ↔ Mac `bodySmSp`，忽略大小写与下划线。规则覆盖不了的名字
必须登记在 `NAME_EXCEPTIONS` 里并写明原因；没有例外时该表为空，不要为了变绿放宽规则。

用法：
  python3 tools/check_design_tokens.py
  python3 tools/check_design_tokens.py --android fixture.kt --mac fixture.swift
"""
from __future__ import annotations

import argparse
import dataclasses
import pathlib
import re
import sys
from typing import Optional

ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_KT = ROOT / "app/app/src/main/java/cd/hermes/hermeslink/ui/DesignTokens.kt"
DEFAULT_SWIFT = ROOT / "macos/Sources/HermesLink/DesignTokens.swift"

# Android token 名 → (Mac 名 | None, 原因)。None 表示明确不参与比对（须写明原因）。
#
# 目前没有无法映射的 token：`UPPER_SNAKE → lowerCamel（去掉下划线、忽略大小写）` 能覆盖
# 全部 60 项。保留这张表是为了让“确实没法按规则映射”的情况必须显式登记，而不是静默漂移。
NAME_EXCEPTIONS: dict[str, tuple[Optional[str], str]] = {}

# `const val FOO = 0x…L | 28f | 4`
KT_CONST = re.compile(
    r"^[ \t]*const[ \t]+val[ \t]+([A-Z][A-Z0-9_]*)"
    r"[ \t]*(?::[ \t]*[\w.]+)?[ \t]*=[ \t]*"
    r"(0[xX][0-9a-fA-F]+[lL]?|[+-]?[0-9]+(?:\.[0-9]+)?[fF]?)"
    r"[ \t]*(?://.*)?$",
    re.MULTILINE,
)
# `val foo = <expr>`（不带 const）；`Ux` 里的访问器都走这条
KT_VAL = re.compile(
    r"^[ \t]*(?:private[ \t]+)?val[ \t]+([A-Za-z][A-Za-z0-9_]*)"
    r"[ \t]*(?::[ \t]*[^=\n]+)?=[ \t]*(.+?)[ \t]*$",
    re.MULTILINE,
)
# 纯包装：`Tokens.X.dp` / `RoundedCornerShape(Tokens.X.dp)` —— 不是独立 token
KT_WRAPPER = re.compile(
    r"^(?:Tokens\.[A-Z0-9_]+\.dp|RoundedCornerShape\(Tokens\.[A-Z0-9_]+\.dp\))$"
)
# `static let foo: CGFloat = 4` / `static let foo = Color(...)`
SW_DECL = re.compile(
    r"^[ \t]*static[ \t]+let[ \t]+([A-Za-z][A-Za-z0-9_]*)"
    r"[ \t]*(?::[ \t]*[^=\n]+)?=[ \t]*(.+?)[ \t]*$",
    re.MULTILINE,
)
NUMERIC = re.compile(r"^(?:0[xX][0-9a-fA-F]+|[+-]?[0-9]+(?:\.[0-9]+)?)$")
EPS = 1e-9


@dataclasses.dataclass(frozen=True)
class Token:
    name: str
    value: Optional[float]
    raw: str


def canon(name: str) -> str:
    """命名映射：忽略大小写与下划线/空格。BODY_SM_SP == bodySmSp == bodysMsp。"""
    return re.sub(r"[_\s]+", "", name).lower()


def _kotlin_number(raw: str) -> float:
    s = raw.strip()
    if s.lower().startswith("0x"):
        return float(int(s.rstrip("lL"), 16))
    return float(s.rstrip("fF"))


def parse_kotlin(text: str) -> list[Token]:
    tokens: list[Token] = []
    seen: set[str] = set()
    for m in KT_CONST.finditer(text):
        name, raw = m.group(1), m.group(2)
        tokens.append(Token(name, _kotlin_number(raw), raw))
        seen.add(name)
    for m in KT_VAL.finditer(text):
        name, raw = m.group(1), m.group(2).strip()
        if name in seen or KT_WRAPPER.match(raw):
            continue
        # 非数值 token：TextStyle / Typography / Dp 字面量。值本身跨语言不可比，
        # 只参与“有没有”的检查。
        tokens.append(Token(name, None, raw))
        seen.add(name)
    return tokens


def parse_swift(text: str) -> list[Token]:
    tokens: list[Token] = []
    for m in SW_DECL.finditer(text):
        name, raw = m.group(1), m.group(2).strip()
        if NUMERIC.match(raw):
            value = float(int(raw, 16)) if raw.lower().startswith("0x") else float(raw)
        else:
            value = None
        tokens.append(Token(name, value, raw))
    return tokens


def fmt(tok: Token) -> str:
    if tok.value is None:
        return tok.raw
    if tok.raw.lower().startswith("0x"):
        return tok.raw.rstrip("lL")
    return f"{tok.value:g}"


def mapped(android_name: str) -> Optional[str]:
    if android_name in NAME_EXCEPTIONS:
        target, _reason = NAME_EXCEPTIONS[android_name]
        return None if target is None else canon(target)
    return canon(android_name)


def compare(android: list[Token], mac: list[Token]) -> int:
    mac_by_canon: dict[str, list[Token]] = {}
    for tok in mac:
        mac_by_canon.setdefault(canon(tok.name), []).append(tok)

    matched = missing = mismatch = 0
    total = 0
    claimed: set[str] = set()
    used_mac: set[int] = set()

    for tok in android:
        target = mapped(tok.name)
        if target is None:
            continue
        total += 1
        candidates = mac_by_canon.get(target)
        if not candidates:
            missing += 1
            print(f"  [MISSING] {tok.name} = {fmt(tok)}（Mac 无对应项）")
            continue

        other = candidates[0]
        used_mac.add(id(other))
        claimed.add(target)

        if tok.value is not None and other.value is not None:
            if abs(tok.value - other.value) > EPS:
                mismatch += 1
                print(
                    f"  [MISMATCH] {other.name}: android={tok.value:g} mac={other.value:g}"
                )
            else:
                matched += 1
        elif tok.value is None and other.value is None:
            # 非数值 token 只要两端都有就算存在；跨语言的表达式无法逐字比较。
            matched += 1
        else:
            mismatch += 1
            print(
                f"  [MISMATCH] {other.name}: android={fmt(tok)} mac={fmt(other)}"
                "（一侧数值一侧非数值）"
            )

    extra = 0
    for tok in mac:
        if id(tok) not in used_mac:
            extra += 1
            print(f"  [EXTRA] {tok.name} = {fmt(tok)}（Android 无对应项）")

    print(
        f"tokens total={total} matched={matched} missing={missing} "
        f"extra={extra} mismatch={mismatch}"
    )
    return 0 if missing == 0 and extra == 0 and mismatch == 0 else 1


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--android", type=pathlib.Path, default=DEFAULT_KT)
    ap.add_argument("--mac", type=pathlib.Path, default=DEFAULT_SWIFT)
    args = ap.parse_args(argv)

    for path in (args.android, args.mac):
        if not path.exists():
            print(f"缺文件：{path}")
            return 2

    android = parse_kotlin(args.android.read_text(encoding="utf-8"))
    mac = parse_swift(args.mac.read_text(encoding="utf-8"))
    return compare(android, mac)


if __name__ == "__main__":
    sys.exit(main())
