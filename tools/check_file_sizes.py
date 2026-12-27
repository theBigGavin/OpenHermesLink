#!/usr/bin/env python3
"""文件体量棘轮：已经在拆的文件只许变小。

为什么要有它：HO-8 的目标是"把 1294 行的 AppState、3350 行的 Link.kt 拆开"。
拆完不设门，下一个功能又会顺手长回去 —— 半年后同样的病再来一次。
判据是基线表：超过基线即失败；拆小了用 `--update` 把基线**下调**（只能变小）。

用法：
  python3 tools/check_file_sizes.py            # 对比基线
  python3 tools/check_file_sizes.py --update   # 收敛后下调基线
"""
from __future__ import annotations

import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
BASELINE = ROOT / "tools/file-size-baseline.json"

# 只在名单里的文件设上限：其它文件不设门槛（不制造无意义的重构压力）。
FILES = {
    "macos/Sources/HermesLink/AppState.swift": ROOT / "macos/Sources/HermesLink/AppState.swift",
    "app/app/src/main/java/cd/hermes/hermeslink/Link.kt": ROOT / "app/app/src/main/java/cd/hermes/hermeslink/Link.kt",
}


def lines(path: pathlib.Path) -> int:
    return sum(1 for _ in path.open(encoding="utf-8"))


def main() -> int:
    update = "--update" in sys.argv
    base = json.loads(BASELINE.read_text()) if BASELINE.exists() else {}
    now = {name.replace(str(ROOT) + "/", ""): lines(p) for name, p in FILES.items()}

    if update:
        merged = {k: min(int(base.get(k, v)), v) for k, v in now.items()}
        BASELINE.write_text(json.dumps(merged, indent=2, ensure_ascii=False) + "\n")
        print("baseline updated: " + ", ".join(f"{k}={v}" for k, v in merged.items()))
        return 0

    bad = 0
    for name, count in now.items():
        limit = int(base.get(name, count))
        mark = "红" if count > limit else "绿"
        if count > limit:
            bad += 1
        print(f"  [{mark}] {name}: {count} 行（上限 {limit}）")
    print(f"file_sizes={len(now) - bad}/{len(now)}")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
