#!/usr/bin/env python3
"""设置页两端同页同序：Android 是唯一真源，mac 的二级页必须与它一一对应。

为什么要有它：2026-11-06 owner 说「mac 端的设置全部都废掉，统一为 Android 实现」。
两端各写一份页面列表时，多一页/少一页/顺序不同都只能靠人眼发现 —— 而人眼每次都漏。

判据：
  * mac `SettingsView.swift` 里的 `private enum Page`（`case a, b, c`）；
  * Android `SettingsScreen.kt` 里目录的 `Triple("key", ...)` 列表；
  * 两个有序列表必须完全相等（按键比，不看标题文案；文案由 glossary 管）。

用法：`python3 tools/check_settings_parity.py`
"""
from __future__ import annotations

import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
MAC = ROOT / "macos/Sources/HermesLink/SettingsView.swift"
ANDROID = ROOT / "app/app/src/main/java/cd/hermes/hermeslink/SettingsScreen.kt"

MAC_ENUM = re.compile(
    r"private\s+enum\s+Page\s*:\s*String\s*,\s*CaseIterable\s*\{(.*?)\n    \}",
    re.S,
)
MAC_CASE = re.compile(r"^\s*case\s+([A-Za-z][A-Za-z0-9_,\s]*)$", re.M)
ANDROID_ENTRY = re.compile(r'Triple\(\s*"([^"]+)"\s*,')


def mac_pages(text: str) -> list[str]:
    block = MAC_ENUM.search(text)
    if not block:
        raise SystemExit("找不到 mac 的 private enum Page（页面列表改名了？门禁要跟着改）")
    names: list[str] = []
    for match in MAC_CASE.finditer(block.group(1)):
        for raw in match.group(1).split(","):
            name = raw.strip()
            if name:
                names.append(name)
    return names


def android_pages(text: str) -> list[str]:
    # 目录是唯一一处 `listOf(Triple(...))`；按出现顺序取 key。
    return ANDROID_ENTRY.findall(text)


def main() -> int:
    mac = mac_pages(MAC.read_text(encoding="utf-8"))
    android = android_pages(ANDROID.read_text(encoding="utf-8"))

    print(f"android: {', '.join(android)}")
    print(f"mac    : {', '.join(mac)}")

    if mac == android:
        print(f"settings parity: {len(mac)}/{len(android)} 页同序")
        return 0

    missing = [p for p in android if p not in mac]
    extra = [p for p in mac if p not in android]
    if missing:
        print("  mac 缺页：" + ", ".join(missing))
    if extra:
        print("  mac 多页（Android 没有）：" + ", ".join(extra))
    if not missing and not extra:
        print("  页集合相同，但顺序不同")
    print("settings parity: 未通过（以 Android 的列表为准）")
    return 1


if __name__ == "__main__":
    sys.exit(main())
