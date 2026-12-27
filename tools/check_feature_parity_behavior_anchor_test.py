#!/usr/bin/env python3
"""`check_feature_parity.py` 的**行为/状态锚点**红/绿自证：先在合成树上证明它会红，再谈真表。

为什么要有它（W-300）：旧判据只核「特性符号存在」。mac `Updater.check()` 失败时静默
（不切 phase），Android 同场景落 `FAILED` 态——两端 `Updater`/`AppUpdate` 符号都在，
门禁全绿，差异只能被用户在客户端撞见。`behavior_anchor` 列要求两端各给一个行为/状态符号，
任一端缺失/找不到即红。本夹具证明这条新口径真的会红，而不是写成「有就过」。

每个用例在临时目录里造一棵合成树（不碰真表、不碰真代码），覆盖：
  1. 两端行为锚点都齐、符号都在 → 绿
  2. 缺 mac 端 → 红，且点名 mac
  3. 缺 android 端 → 红，且点名 android
  4. behavior 格整格为空 → 红（不许静默跳过）
  5. android 侧符号不存在 → 红，且点名 android behavior
  6. mac 侧符号不存在 → 红，且点名 mac behavior
  7. 格式不合法（没有 `=`） → 红
  8. 合法 waiver + 行为锚点为空 → 该行不计缺口
  9. 老表没有 behavior_anchor 列 → 该列不核（向后兼容，绿）

用法：python3 tools/check_feature_parity_behavior_anchor_test.py
"""
from __future__ import annotations

import pathlib
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
SCRIPT = HERE / "check_feature_parity.py"

FEATURE = "syn_feature"
ANDROID = "src/Alpha.kt"
MAC = "src/Beta.swift"
OK_ANDROID = f"{ANDROID}:alpha"
OK_MAC = f"{MAC}:beta"


def build_tree(td: str, behavior_cell: str, waiver: str = "",
               include_behavior_col: bool = True) -> None:
    root = pathlib.Path(td)

    def put(rel: str, text: str) -> None:
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")

    put(ANDROID, "fun alpha() {}\n")
    put(MAC, "struct beta {}\n")
    header = ["feature", "android_anchor", "mac_anchor", "waiver", "mac_test_anchor"]
    row = [FEATURE, OK_ANDROID, OK_MAC, waiver, ""]
    if include_behavior_col:
        header.append("behavior_anchor")
        row.append(behavior_cell)
    put("docs/FEATURES.tsv", "\t".join(header) + "\n" + "\t".join(row) + "\n")


def run(td: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, str(SCRIPT), "--root", td],
                          capture_output=True, text=True)


passed = 0
failed = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global passed, failed
    if cond:
        passed += 1
        print(f"  PASS {name}")
    else:
        failed += 1
        print(f"  FAIL {name}{(' — ' + detail) if detail else ''}")


def case(name: str, behavior_cell: str, want_rc: int, needles: tuple[str, ...],
         waiver: str = "", include_behavior_col: bool = True) -> None:
    with tempfile.TemporaryDirectory() as td:
        build_tree(td, behavior_cell, waiver=waiver, include_behavior_col=include_behavior_col)
        r = run(td)
        out = r.stdout + r.stderr
        check(f"{name} 退出 {want_rc}", r.returncode == want_rc, out.strip())
        for n in needles:
            check(f"{name} 含 {n!r}", n in out, out.strip())


def main() -> int:
    case("两端齐", f"android={OK_ANDROID};mac={OK_MAC}", 0, ("fails=0",))
    case("缺 mac 端", f"android={OK_ANDROID}", 1, ("behavior 锚点缺 mac 端",))
    case("缺 android 端", f"mac={OK_MAC}", 1, ("behavior 锚点缺 android 端",))
    case("整格为空", "", 1, ("缺 behavior 锚点",))
    case("android 符号不存在", f"android={ANDROID}:alphaGone;mac={OK_MAC}", 1,
         ("android behavior 锚点符号找不到",))
    case("mac 符号不存在", f"android={OK_ANDROID};mac={MAC}:betaGone", 1,
         ("mac behavior 锚点符号找不到",))
    case("格式不合法", f"android-{OK_ANDROID};mac={OK_MAC}", 1, ("格式不合法",))
    case("合法 waiver 豁免空锚点", "",
         0, ("fails=0",), waiver="mac 走 dmg，不做增量补丁 | 2026-11-12")
    case("老表无 behavior 列不核", "", 0, ("fails=0",), include_behavior_col=False)
    print(f"{passed}/{passed + failed} passed")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
