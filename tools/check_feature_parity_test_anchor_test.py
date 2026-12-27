#!/usr/bin/env python3
"""`check_feature_parity.py` 的测试锚点红/绿自证：先在 fixture 上证明它会红，再接进门禁。

为什么要有它：0.7.93 mac 小程序只有浮窗、没有整页（`Mode.full` 无渲染者），门禁却判绿 ——
因为只核代码符号存在。本夹具证明新口径（除代码符号外还核行为测试符号）真的会红。

每个用例都在临时目录里造一棵合成树（不碰真表、不碰真代码），覆盖：
  1. 代码锚点 + 测试锚点都齐 → 绿
  2. 测试锚点指向文件里不存在的测试符号 → 红，且 FAIL 行指名该锚点
  3. 测试锚点缺失（格为空） → 红（不许静默跳过）
  4. 整页分支被删掉（代码符号不在） → 红，且指名 mac 锚点
  5. 测试锚点指向非测试目录（Sources/） → 红
  6. 一格多锚点、其一坏 → 红

用法：python3 tools/check_feature_parity_test_anchor_test.py
"""
from __future__ import annotations

import pathlib
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
SCRIPT = HERE / "check_feature_parity.py"

FEATURE = "miniapp_multi_session"
ANDROID = "app/app/src/main/java/cd/hermes/hermeslink/MiniAppFloat.kt"
MAC_CODE = "macos/Sources/HermesLink/MiniAppFloat.swift"
TEST = "macos/Tests/HermesLinkTests/MiniAppFloatTests.swift"
VALID = f"{TEST}:testEnterRendersFullPageWithBarAndTitle"
BAD = f"{TEST}:testThisSymbolDoesNotExist"
OUTSIDE = f"{MAC_CODE}:MiniAppFloat"
# A-367：Android 侧行为测试锚点（`android_test_anchor` 列）。
ANDROID_TEST = "app/app/src/test/java/cd/hermes/hermeslink/MarkdownConstructFixtureTest.kt"
ANDROID_SYM = "everyConstructRendersOnAndroid"
ANDROID_VALID = f"{ANDROID_TEST}:{ANDROID_SYM}"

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


def build_tree(td: str, test_cell: str, code_text: str = "struct MiniAppFloat {}\n",
               feature: str = FEATURE) -> None:
    root = pathlib.Path(td)

    def put(rel: str, text: str) -> None:
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")

    put(ANDROID, "class MiniAppFloat\n")
    put(MAC_CODE, code_text)
    put(TEST, "func testEnterRendersFullPageWithBarAndTitle() {}\n")
    header = "feature\tandroid_anchor\tmac_anchor\twaiver\tmac_test_anchor\n"
    row = f"{feature}\t{ANDROID}:MiniAppFloat\t{MAC_CODE}:MiniAppFloat\t\t{test_cell}\n"
    put("docs/FEATURES.tsv", header + row)


def run(td: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--root", td],
        capture_output=True,
        text=True,
    )


def build_markdown_tree(td: str, android_test_cell: str, include_col: bool = True) -> None:
    """markdown 行合成树：mac 测试锚点合法，android_test_anchor 列按需带上。"""
    root = pathlib.Path(td)

    def put(rel: str, text: str) -> None:
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")

    put(ANDROID, "class MarkdownText\n")
    put(MAC_CODE, "struct MarkdownText {}\n")
    put(TEST, "func testMarkdownConstructFixture() {}\n")
    put(ANDROID_TEST, f"fun {ANDROID_SYM}() {{}}\n")
    header = ["feature", "android_anchor", "mac_anchor", "waiver", "mac_test_anchor"]
    row = ["markdown", f"{ANDROID}:MarkdownText", f"{MAC_CODE}:MarkdownText", "",
           f"{TEST}:testMarkdownConstructFixture"]
    if include_col:
        header.append("android_test_anchor")
        row.append(android_test_cell)
    put("docs/FEATURES.tsv", "\t".join(header) + "\n" + "\t".join(row) + "\n")


def main() -> int:
    with tempfile.TemporaryDirectory() as td:
        build_tree(td, VALID)
        r = run(td)
        check("齐全 fixture 退出 0", r.returncode == 0, r.stdout + r.stderr)
        check("齐全 fixture 报 fails=0", "fails=0" in r.stdout, r.stdout)
    with tempfile.TemporaryDirectory() as td:
        build_tree(td, BAD)
        r = run(td)
        check("坏测试符号 退出 1", r.returncode == 1, r.stdout)
        check("坏测试符号 FAIL 行指名锚点",
              "测试锚点符号找不到" in r.stdout and "testThisSymbolDoesNotExist" in r.stdout,
              r.stdout)
    with tempfile.TemporaryDirectory() as td:
        build_tree(td, "")
        r = run(td)
        check("缺测试锚点 退出 1", r.returncode == 1, r.stdout)
        check("缺测试锚点 被点名", "缺 mac 测试锚点" in r.stdout, r.stdout)
    with tempfile.TemporaryDirectory() as td:
        build_tree(td, VALID, code_text="struct SomethingElse {}\n")
        r = run(td)
        check("整页分支被删 退出 1", r.returncode == 1, r.stdout)
        check("整页分支被删 指名 mac 锚点", "mac 锚点符号找不到" in r.stdout, r.stdout)
    with tempfile.TemporaryDirectory() as td:
        build_tree(td, OUTSIDE)
        r = run(td)
        check("测试锚点不在测试目录 退出 1", r.returncode == 1, r.stdout)
        check("测试锚点不在测试目录 被点名", "不在测试目录" in r.stdout, r.stdout)
    with tempfile.TemporaryDirectory() as td:
        build_tree(td, f"{VALID},{BAD}")
        r = run(td)
        check("多锚点其一坏 退出 1", r.returncode == 1, r.stdout)
        check("多锚点其一坏 指名坏锚点", "testThisSymbolDoesNotExist" in r.stdout, r.stdout)
    # W-300 根因：app_update（M-380 更新检查失败静默成「已是最新」）也进了强制名单 ——
    # 撤掉 M-380 的行为、或删掉它的行为测试，这一行必须红（`Phase` 符号救不了）。
    with tempfile.TemporaryDirectory() as td:
        build_tree(td, "", feature="app_update")
        r = run(td)
        check("app_update 缺行为测试锚点 退出 1", r.returncode == 1, r.stdout)
        check("app_update 缺行为测试锚点 被点名", "缺 mac 测试锚点" in r.stdout, r.stdout)

    # A-367：Android 侧行为测试锚点（android_test_anchor 列）—— markdown 强制要求。
    with tempfile.TemporaryDirectory() as td:
        build_markdown_tree(td, ANDROID_VALID)
        r = run(td)
        check("android 测试锚点齐全 退出 0", r.returncode == 0, r.stdout + r.stderr)
        check("android 测试锚点齐全 报 fails=0", "fails=0" in r.stdout, r.stdout)
    with tempfile.TemporaryDirectory() as td:
        build_markdown_tree(td, f"{ANDROID_TEST}:testThisSymbolDoesNotExist")
        r = run(td)
        check("android 坏测试符号 退出 1", r.returncode == 1, r.stdout)
        check("android 坏测试符号 被点名",
              "android 测试锚点符号找不到" in r.stdout and "testThisSymbolDoesNotExist" in r.stdout,
              r.stdout)
    with tempfile.TemporaryDirectory() as td:
        build_markdown_tree(td, "")
        r = run(td)
        check("markdown 缺 android 测试锚点 退出 1", r.returncode == 1, r.stdout)
        check("markdown 缺 android 测试锚点 被点名", "缺 android 测试锚点" in r.stdout, r.stdout)
    with tempfile.TemporaryDirectory() as td:
        build_markdown_tree(td, f"{ANDROID}:MarkdownText")
        r = run(td)
        check("android 测试锚点不在测试目录 退出 1", r.returncode == 1, r.stdout)
        check("android 测试锚点不在测试目录 被点名", "android 测试锚点不在测试目录" in r.stdout, r.stdout)
    with tempfile.TemporaryDirectory() as td:
        build_markdown_tree(td, "", include_col=False)
        r = run(td)
        check("老表无 android_test 列不核 退出 0", r.returncode == 0, r.stdout + r.stderr)
    print(f"{passed}/{passed + failed} passed")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
