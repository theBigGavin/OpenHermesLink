#!/usr/bin/env python3
"""性能报告口径门禁：两端必须输出同一组七项指标。

为什么要有它：0.6.1 之前两端各测各的，"总耗时"这种数字根本没法和另一台机器比 ——
段落不同、样本量不同、有的还包含了对方不测的东西。0.6.2 起报告开头是一块机器可读字段：

    platform=<android|macos> version=<ver>(<build>)
    scale convs=<n> msgs=<n> bytes=<n>
    grouping_ms=<ms> n=<rows>
    timeparse_ms=<ms> n=2000
    store_ms=<ms> n=200
    net_ms=<ms> n=1
    firstpaint_ms=<ms> n=200
    rss_mb=<mb>

用法：`python3 tools/check_perf_fields.py <perf log>...`
读数：每个文件一行 `perf_fields=9/9`；缺项或非数字即红。
"""
from __future__ import annotations

import pathlib
import re
import sys

FIELDS = ["platform", "version", "scale", "grouping_ms", "timeparse_ms",
          "store_ms", "net_ms", "firstpaint_ms", "rss_mb"]
NUMERIC = FIELDS[2:]


def check(path: pathlib.Path) -> bool:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        print(f"{path}: 读不出来（{exc}）")
        return False
    head = "\n".join(text.splitlines()[:12])

    def present(field: str) -> bool:
        # `scale` 是一行三个数字（convs=/msgs=/bytes=），其余是 key=value。
        pat = rf"^scale\s" if field == "scale" else rf"(?:^|\s){re.escape(field)}="
        return re.search(pat, head, re.M) is not None

    missing = [f for f in FIELDS if not present(f)]
    nonnumeric = [f for f in NUMERIC
                  if re.search(rf"{re.escape(f)}=", head)
                  and not re.search(rf"{re.escape(f)}=[0-9]+(?:\.[0-9]+)?", head)]
    ok = not missing and not nonnumeric
    detail = ""
    if missing:
        detail += f" 缺 {','.join(missing)}"
    if nonnumeric:
        detail += f" 非数字 {','.join(nonnumeric)}"
    print(f"{path.name}: perf_fields={len(FIELDS) - len(missing)}/{len(FIELDS)}{detail}")
    return ok


def main() -> int:
    args = sys.argv[1:]
    if not args:
        print("用法: check_perf_fields.py <perf-*.log>...")
        return 2
    paths: list[pathlib.Path] = []
    for a in args:
        p = pathlib.Path(a)
        paths.extend(sorted(p.parent.glob(p.name)) if any(ch in a for ch in "*?") else [p])
    results = [check(p) for p in paths]
    if all(results) and results:
        print(f"口径门禁通过：{len(results)} 份报告七项齐全")
        return 0
    print("口径门禁未通过")
    return 1


if __name__ == "__main__":
    sys.exit(main())
