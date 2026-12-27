#!/usr/bin/env python3
"""uiautomator dump 的**纯文本层**：折叠全角、从带噪声的输出里截出 XML、解析节点。

为什么单独一层（story A-293，实测 2026-11-16）：ZTE A2023P（Android 13，serial
320525051836，挂在 m1）上，同一段界面**截图里**是 ASCII，`uiautomator dump` 里却是全角
（`https://…` → `https：／／…`）；配对门禁 step 8 更是直接 `<no parseable dump>`（读不出树）。
两台 Android 14 模拟器同一脚本正常 → 是这台 ROM 的**读法**问题，不是脚本整体错。

这一层不碰 adb，可以在没有设备的沙箱里单测（gw/tests/test_ui_dump.py）：
* `fold_fullwidth` —— 全角 ASCII（U+FF01–U+FF5E）与表意空格 U+3000 折回半角，匹配前用；
  只影响**比较**，不改节点原文（失败报告仍能贴出设备上的真实字节）。
* `extract_xml` —— 从「UI hierchary dumped to: …」这类状态行/日志混在里面的输出里截出
  `<hierarchy>…</hierarchy>`；截不出回状态字符串说清是空、没有 XML、还是被截断。
* `parse_nodes` —— XML → 节点列表；坏/空一律回 []，调用点据此判「读不到」。
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET

# 全角 ASCII 折叠表：U+FF01..U+FF5E → U+0021..U+007E，外加表意空格。
_FW_OFFSET = 0xFEE0
_BOUNDS_RE = re.compile(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]")


def fold_fullwidth(text: str) -> str:
    """全角 ASCII 与表意空格折回半角；其余字符原样。比较用，不改节点原文。"""
    if not text:
        return text
    out = []
    for ch in text:
        o = ord(ch)
        if 0xFF01 <= o <= 0xFF5E:
            out.append(chr(o - _FW_OFFSET))
        elif o == 0x3000:
            out.append(" ")
        else:
            out.append(ch)
    return "".join(out)


def extract_xml(raw: str) -> tuple[str, str]:
    """从 dump 的原始输出里截出 XML。

    返回 `(xml, status)`，status ∈ {"ok", "empty", "no-xml", "truncated"}：
    * `ok` —— 完整 `<hierarchy>…</hierarchy>`；
    * `empty` —— 什么都没有（dump 没写出东西）；
    * `no-xml` —— 有输出但不是 XML（例如只有 "ERROR: could not get idle state."）；
    * `truncated` —— 有 `<hierarchy` 但没有闭合标签（输出被截断）——**不算可用树**。
    """
    if not raw:
        return "", "empty"
    s = raw.strip()
    if not s:
        return "", "empty"
    start = s.find("<hierarchy")
    decl = s.find("<?xml")
    if decl != -1 and (start == -1 or decl < start):
        start = decl
    if start == -1:
        return "", "no-xml"
    s = s[start:]
    end = s.rfind("</hierarchy>")
    if end == -1:
        return s, "truncated"
    return s[:end + len("</hierarchy>")], "ok"


def parse_nodes(xml: str) -> list[dict]:
    """XML → 节点列表（text / desc / id / class / clickable / enabled / box）。

    坏 XML / 空串 / 截断一律返回空列表，不抛 —— 调用点要的是「读不到」这个事实，不是 traceback。
    文本保持**原文**（不折叠）；折叠发生在比较处。
    """
    if not xml or not xml.strip():
        return []
    try:
        root = ET.fromstring(xml)
    except Exception:
        return []
    out = []
    for node in root.iter("node"):
        m = _BOUNDS_RE.match(node.attrib.get("bounds", ""))
        out.append({
            "text": node.attrib.get("text", ""),
            "desc": node.attrib.get("content-desc", ""),
            "id": node.attrib.get("resource-id", ""),
            "class": node.attrib.get("class", ""),
            "clickable": node.attrib.get("clickable", "false"),
            "enabled": node.attrib.get("enabled", "true"),
            "box": tuple(int(v) for v in m.groups()) if m else (0, 0, 0, 0),
        })
    return out
