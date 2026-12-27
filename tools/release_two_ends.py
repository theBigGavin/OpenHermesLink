#!/usr/bin/env python3
"""release_two_ends —— 发版前「两端一致」门禁（R-413）。

为什么要有它：发版时真出过事故的不是"某一端编不过"，而是**两端悄悄不一致**：
特性只落了一端（W-300 实例：mac 只有符号、行为缺，门禁照样绿），或版本号各写各的
（tools/version.sh 注释里记着 Android 0.4.x / Mac 0.30.x 的旧分叉）。这条门禁把
"两端同号 + 特性对齐"钉成一次可复跑的红/绿，作为发版窗口的前置。

断言（行为，不看注释）：
  (a) 特性两端对齐：docs/FEATURES.tsv 的每条特性两端都有代码锚点，且声明了行为/状态锚点的
      行两端都要有（tools/check_feature_parity.py，fails=0）。
  (b) 版本同号：VERSION/BUILD 是唯一来源，发布历史（VERSION-LOG.tsv）构建号单调、覆盖当前
      版本之前的连续补丁版本（tools/check_version_parity.py --phase pre --releasing both）。
  (c) 两端版本来源单一：
        Android `app/app/build.gradle.kts` 的 versionCode/versionName 只从 `-P` 注入
        （`findProperty("versionCode")` / `findProperty("versionName")`），写死即两端会分叉；
        macOS `macos/tools/make_app.sh` 的 Info.plist 用 `${VERSION}`/`${BUILD}` 注入。
      任一端缺少注入点 → 判红。

为什么"两端"用 pre 相位判版本：发版链（tools/release-all.sh）在 bump/出包之前跑，
本轮两端清单 publish 后才更新，此刻判清单会把任何双端批次天生判红（check_version_parity
--phase pre --releasing both 只判发布历史，正是这个口径）。

被测树：--root（默认本脚本上一级 = 产品仓根）。
退出码：0 = 两端一致（fails=0）；1 = 有缺口（fails=N）；4 = 前置缺失（脚本/表读不到）。
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# (c) 两端版本注入点：删掉这行，哪一端就会把版本写死/拿不到共享号 → 两端分叉。
INJECTION_ANCHORS = (
    ("android:gradle-versionCode",
     "app/app/build.gradle.kts",
     r'findProperty\(\s*"versionCode"\s*\)'),
    ("android:gradle-versionName",
     "app/app/build.gradle.kts",
     r'findProperty\(\s*"versionName"\s*\)'),
    ("macos:plist-CFBundleShortVersionString",
     "macos/tools/make_app.sh",
     r'<key>CFBundleShortVersionString</key><string>\$\{VERSION\}</string>'),
    ("macos:plist-CFBundleVersion",
     "macos/tools/make_app.sh",
     r'<key>CFBundleVersion</key><string>\$\{BUILD\}</string>'),
)


def _run(cmd: list[str], cwd: Path) -> tuple[int, str]:
    try:
        p = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except OSError as exc:  # noqa: BLE001 —— 解释器/脚本缺失要能说清楚
        return 127, f"无法执行 {cmd[0]}: {exc}"


def _fails_of(out: str) -> int | None:
    m = re.findall(r"^fails=(\d+)\s*$", out, flags=re.M)
    return int(m[-1]) if m else None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="发版前两端一致门禁")
    ap.add_argument("--root", default=str(ROOT), help="产品仓根（被测树）")
    args = ap.parse_args(argv)
    root = Path(args.root).resolve()

    print(f"== release_two_ends（root={root}）")
    problems: list[str] = []

    # (a) 特性两端对齐
    fp = root / "tools/check_feature_parity.py"
    if not fp.is_file():
        print(f"FAIL script_present — 缺 {fp}")
        print("fails=1")
        return 4
    rc, out = _run([sys.executable, str(fp), "--root", str(root)], root)
    nf = _fails_of(out)
    print(out, end="" if out.endswith("\n") else "\n")
    if rc == 0 and nf == 0:
        print("PASS feature_parity — 两端特性锚点齐（fails=0）")
    else:
        problems.append(f"feature_parity rc={rc} fails={nf}（两端特性锚点有缺口）")
        print(f"FAIL feature_parity — rc={rc} fails={nf}")

    # (b) 版本同号（pre：只判发布历史，本轮清单 publish 后才更新）
    vp = root / "tools/check_version_parity.py"
    if vp.is_file():
        rc, out = _run([sys.executable, str(vp), "--phase", "pre", "--releasing", "both"], root)
        print(out, end="" if out.endswith("\n") else "\n")
        if rc == 0:
            ver = (root / "VERSION").read_text().strip() if (root / "VERSION").is_file() else "?"
            bld = (root / "BUILD").read_text().strip() if (root / "BUILD").is_file() else "?"
            print(f"PASS version_parity — VERSION={ver} BUILD={bld}（两端同号，发布历史覆盖）")
        else:
            problems.append(f"version_parity rc={rc}（两端不同号 / 发布历史缺口）")
            print(f"FAIL version_parity — rc={rc}")
    else:
        problems.append(f"缺 {vp}")
        print(f"FAIL script_present — 缺 {vp}")

    # (c) 两端版本来源单一
    for name, rel, pat in INJECTION_ANCHORS:
        f = root / rel
        if not f.is_file():
            problems.append(f"{name}: 缺文件 {rel}")
            print(f"FAIL {name} — 缺文件 {rel}")
            continue
        if re.search(pat, f.read_text(encoding="utf-8", errors="replace")):
            print(f"PASS {name} — {rel}")
        else:
            problems.append(f"{name}: {rel} 里找不到版本注入点（两端会分叉）")
            print(f"FAIL {name} — {rel} 里找不到版本注入点（两端会分叉）")

    if problems:
        print(f"== release_two_ends：{len(problems)} 项不一致")
        for p in problems:
            print(f"  - {p}")
        print(f"fails={len(problems)}")
        return 1
    print("== release_two_ends：两端一致 ✓")
    print("fails=0")
    return 0


if __name__ == "__main__":
    sys.exit(main())
