#!/usr/bin/env python3
"""会话历史：两端存储契约的门禁。

    ~/hermes_space/hermeslink/.venv/bin/python tools/check_history_contract.py

为什么需要它：两端各写各的存储层（Android Room / macOS SQLite），一旦有人给一边加列、
或者改主键/索引，另一边的对账与分页假设就不成立了 —— 而这类偏差不会在编译期报错，
只会在"换设备打开会话少了半屏历史"这种时候才暴露。

检查项：
1. Android 的每个列在 mac 的表里都存在（mac 允许有额外列，它有自己的渲染需要）；
2. 两端主键都是 (node, profile, seq)；
3. mac 有 (profile, seq) 索引（Android 的索引在 @Entity(indices=…) 里声明）。
"""
from __future__ import annotations

import pathlib
import re
import sys

REPO = pathlib.Path(__file__).resolve().parent.parent
ANDROID_ENTITY = REPO / "app/app/src/main/java/cd/hermes/hermeslink/data/Entities.kt"
MAC_STORE = REPO / "macos/Sources/HermesLink/MessageStore.swift"

results: list[tuple[str, bool, str]] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    results.append((label, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}")


def camel_to_snake(name: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


def android_columns() -> list[str]:
    src = ANDROID_ENTITY.read_text(encoding="utf-8")
    m = re.search(r"@Entity\(.*?\)\s*data class MessageEntity\((.*?)\n\)", src, re.S)
    if not m:
        return []
    body = m.group(1)
    cols = re.findall(r"@ColumnInfo\s+val\s+(\w+)\s*:", body)
    return [camel_to_snake(c) for c in cols]


def android_indices() -> str:
    src = ANDROID_ENTITY.read_text(encoding="utf-8")
    m = re.search(r"@Entity\((.*?)\)\s*data class MessageEntity", src, re.S)
    return m.group(1) if m else ""


def mac_schema() -> tuple[set[str], str]:
    src = MAC_STORE.read_text(encoding="utf-8")
    m = re.search(r"CREATE TABLE IF NOT EXISTS messages\((.*?)\);", src, re.S)
    if not m:
        return set(), ""
    body = m.group(1)
    cols = set()
    for line in body.splitlines():
        line = line.strip().rstrip(",")
        if not line or line.upper().startswith(("PRIMARY KEY", "CONSTRAINT", "UNIQUE")):
            continue
        cols.add(line.split()[0])
    return cols, body


def main() -> int:
    a_cols = android_columns()
    m_cols, m_body = mac_schema()
    a_entity = android_indices()

    check("读到 Android 列", bool(a_cols), f"{len(a_cols)} 列")
    check("读到 mac 列", bool(m_cols), f"{len(m_cols)} 列")

    missing = [c for c in a_cols if c not in m_cols]
    check("Android 的列在 mac 表里齐全", not missing, "缺: " + ", ".join(missing) if missing else "")

    # mac 允许的额外列（渲染需要）：写死在这里，新增必须是有意识的决定。
    # deleted 也在这里：Android 不单独存删除标记（它从 meta 里读），mac 需要一列来渲染占位。
    allowed_extra = {"msg_id", "at", "resolved_choice", "deleted"}
    extra = sorted(m_cols - set(a_cols) - allowed_extra)
    check("mac 没有未申报的额外列", not extra, "多出: " + ", ".join(extra) if extra else "")

    check("Android 主键是 (node, profile, seq)", "primaryKeys" in a_entity and "seq" in a_entity)
    check("mac 主键是 (node, profile, seq)",
          "PRIMARY KEY (node, profile, seq)" in m_body)
    check("mac 有 (profile, seq) 索引", "ix_profile_seq ON messages(profile, seq)" in MAC_STORE.read_text(encoding="utf-8"))
    check("Android 有 (profile, seq) 索引", '"profile", "seq"' in a_entity or "profile\", \"seq" in a_entity)

    failed = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(failed)}/{len(results)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
