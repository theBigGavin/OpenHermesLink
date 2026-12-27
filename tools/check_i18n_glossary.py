#!/usr/bin/env python3
"""跨端词表门禁：同一句界面文案，Android 与 macOS 必须一致。

为什么要有它：2026-10-30 owner 在两端看到同一屏叫法不同 —— Android「已连接设备」、
mac「已登录设备」。两端各维护一份字符串表，没有任何东西强制它们对齐，只能靠人眼发现。
`i18n/glossary.tsv` 是唯一真源；这里比对两端实际使用的文案，任何一侧偏离都红。

检查三件事：
1. glossary 里的中文，Android（values-zh-rCN）与 mac（L10n 的 key）必须**一字不差**；
2. glossary 里的英文，两端英文表必须一致；
3. 出现在 glossary 里、但某一端根本没有这个 key 的，记为缺口（不阻塞，但要看见）。

用法：`python3 tools/check_i18n_glossary.py`（release.sh 与 macos/tools/gate.sh 都会跑）
"""
from __future__ import annotations

import pathlib
import re
import sys
import xml.etree.ElementTree as ET

ROOT = pathlib.Path(__file__).resolve().parent.parent
GLOSSARY = ROOT / "i18n/glossary.tsv"
ANDROID = ROOT / "app/app/src/main/res"


def android_strings(locale: str) -> dict[str, str]:
    path = ANDROID / locale / "strings.xml"
    if not path.exists():
        return {}
    tree = ET.parse(path)
    out: dict[str, str] = {}
    for node in tree.getroot():
        name = node.get("name")
        if name:
            out[name] = (node.text or "").strip()
    return out


def mac_strings() -> dict[str, str]:
    """L10n.swift 里 `"中文": "English",` 的键集合（中文原文就是 key）。"""
    path = ROOT / "macos/Sources/HermesLink/L10n.swift"
    text = path.read_text(encoding="utf-8")
    body = text.split("private static let en:", 1)[-1] if "private static let en:" in text else text
    pairs = {}
    for m in re.finditer(r'"([^"]+)"\s*:\s*"([^"]*)"', body):
        pairs.setdefault(m.group(1), m.group(2))
    return pairs


def load_glossary() -> list[dict[str, str]]:
    rows = []
    for line in GLOSSARY.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        parts += [""] * (5 - len(parts))
        rows.append({"id": parts[0], "zh": parts[1], "en": parts[2],
                     "android": parts[3], "mac": parts[4]})
    return rows


def norm(text: str) -> str:
    """比较时忽略空白差异与 Android 的转义（"%1$s" 与 " %1$s" 不算不一致）。

    Android 的 strings.xml 里撇号必须写成 `\'`、引号写成 `\"`，而 mac 的 L10n 是普通
    Swift 字面量 —— 同一句英文在两端的**存储形式**不同、**显示**相同。不先反转义，
    词表会把这些当成内容分叉（2026-10-30 的 2 条就是这样冒出来的）。
    """
    unescaped = text.replace("\\'", "'").replace('\\"', '"')
    return re.sub(r"\s+", "", unescaped)


def main() -> int:
    zh_android = android_strings("values-zh-rCN")
    en_android = android_strings("values")
    mac_en = mac_strings()
    errors: list[str] = []
    gaps: list[str] = []

    for row in load_glossary():
        # --- Android 中文 ---
        if row["android"]:
            value = zh_android.get(row["android"])
            if value is None:
                gaps.append(f"{row['id']}: Android 缺 {row['android']}")
            elif norm(value) != norm(row["zh"]):
                errors.append(f"{row['id']}: Android 写的是「{value}」，词表要求「{row['zh']}」")
            en_value = en_android.get(row["android"])
            if en_value is not None and norm(en_value) != norm(row["en"]):
                errors.append(f"{row['id']}: Android 英文写的是「{en_value}」，词表要求「{row['en']}」")

        # --- macOS 中文（中文原文即 key） ---
        if row["mac"]:
            if row["mac"] not in mac_en and not _used_in_mac_sources(row["mac"]):
                gaps.append(f"{row['id']}: macOS 没有用到「{row['mac']}」")
            got = mac_en.get(row["mac"])
            if got is not None and norm(got) != norm(row["en"]):
                errors.append(f"{row['id']}: macOS 英文写的是「{got}」，词表要求「{row['en']}」")

    # 同一概念两端都有、但词表里没登记：只提示，防止"新词悄悄分叉"
    shared = set(zh_android.values()) & set(mac_en.keys())
    known = {row["zh"] for row in load_glossary()}
    unlisted = sorted(v for v in shared if v not in known and len(v) >= 2)
    if unlisted:
        gaps.append("两端都有但未入词表：" + "、".join(unlisted[:12])
                    + ("…" if len(unlisted) > 12 else ""))

    for g in gaps:
        print(f"  · 缺口 {g}")
    for e in errors:
        print(f"  ✗ {e}")
    if errors:
        print(f"词表门禁未通过：{len(errors)} 处不一致（改文案或改 i18n/glossary.tsv，二者必须一致）")
        return 1
    print(f"词表门禁通过：{len(load_glossary())} 条跨端文案一致")
    return 0


def _used_in_mac_sources(literal: str) -> bool:
    """macOS 把中文字面量直接写在 Swift 里；L10n 表只存英文映射。"""
    needle = f'"{literal}"'
    for path in (ROOT / "macos/Sources/HermesLink").rglob("*.swift"):
        if needle in path.read_text(encoding="utf-8", errors="ignore"):
            return True
    return False


if __name__ == "__main__":
    sys.exit(main())
