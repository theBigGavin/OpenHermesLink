#!/usr/bin/env python3
"""mac_attachment_download_lifecycle —— mac 端附件下载生命周期的同口径门禁（M-1012 / #373·#374）。

为什么要有它：mac 端附件下载的四个可见面（进度 / 失败原因 / 断点续传 / 后台下载）虽然已随
M-375、M-457 落地，但**没有任何一条机器判据**把它们钉住 —— 与 Android（M-1011 的
`attachment_download_lifecycle`）同口径对齐之前，任何一侧退化成"只转圈 / 失败不可读 / 离开视图即
断 / 重复整取"都不会被判红。本判据把四件事逐条变成会红的检查。

口径（全部对**被测树** macos 源码 + mac 单测，纯静态可复跑；swift 真编由 `mac_gate` 另跑）：
  ① progress_visible       —— `DownloadProgress` 有 `fraction` / `remainingSeconds`，且视图用
                              `ProgressView(value:)` 画真实比例（不是只有一个无限转圈）。
  ② failure_reason_retry   —— `DownloadFailure` 有可读 `reason` 与 `isRetryable`；视图显示 `failure.reason`
                              且失败可重试（`Button(L10n.t("重试"))`）。
  ③ resume_range           —— `MediaTransfer.rangeHeader` / `resumeOffset` / `partialSize` 齐；
                              下载器真的发 `Range`（`forHTTPHeaderField: "Range"`）；`mediaDownload`
                              带 `resumeFrom`，调用点传半截文件大小（`resumeFrom: existing`）。
  ④ background_decoupled   —— `MediaDownloadCenter` 用 `tasks` / `fileTasks` 按 mediaId 持有在飞任务
                              （与视图生命周期解耦），并有 `loadFile`；视图走 `state.attachmentFile(`。
  ⑤ tests_cover_lifecycle  —— mac 单测里有对应断言：进度 / 失败分类 / 离开视图不打断 / 文件附件
                              进度与存活 / Range 续传。

用法：
    python3 macos/tools/check_attachment_lifecycle.py             # 扫真源码（默认）
    python3 macos/tools/check_attachment_lifecycle.py --selftest  # 合成夹具自证能红能绿（不需要 swift）
    HL_ATTACH_MACOS=<dir> python3 ... check_attachment_lifecycle.py   # 覆盖 macos/ 根（定位壳用）
退出码：0=绿；>0=红（= 未过检查数）。
"""
from __future__ import annotations

import argparse
import os
import pathlib
import re
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent          # macos/
DEFAULT_SRC = ROOT / "Sources"
DEFAULT_TESTS = ROOT / "Tests" / "HermesLinkTests"


def strip_comments(text: str) -> str:
    """去掉块注释与整行注释；计数/匹配时不被注释里的示例干扰（与 check_logging_facade 同款）。"""
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    kept = []
    for line in text.splitlines():
        if line.lstrip().startswith("//"):
            continue
        kept.append(line)
    return "\n".join(kept)


def _read_all(folder: pathlib.Path, pattern: str) -> str:
    chunks = []
    for f in sorted(folder.rglob(pattern)):
        chunks.append(strip_comments(f.read_text(encoding="utf-8", errors="replace")))
    return "\n".join(chunks)


def _has(*needles: str, text: str) -> list[str]:
    """返回 text 里**缺失**的 needle（空 = 全在）。"""
    return [n for n in needles if n not in text]


def run_checks(src: pathlib.Path, tests: pathlib.Path) -> list[tuple[str, bool, str]]:
    results: list[tuple[str, bool, str]] = []
    if not src.is_dir():
        return [("sources_present", False, f"缺源码目录：{src}")]
    sources = _read_all(src, "*.swift")
    tests_txt = _read_all(tests, "*.swift") if tests.is_dir() else ""

    # ① 进度可见
    missing = _has("struct DownloadProgress", "var fraction", "var remainingSeconds", text=sources)
    has_bar = "ProgressView(value:" in sources and ".progress" in sources
    results.append(("progress_visible", not missing and has_bar,
                    "DownloadProgress.fraction/remainingSeconds + ProgressView(value:) 用了真实比例"
                    if not missing and has_bar
                    else (("缺：" + ", ".join(missing)) if missing
                          else "视图没把 progress 喂给 ProgressView(value:)（只有无限转圈）")))

    # ② 失败原因 + 可重试
    missing = _has("enum DownloadFailure", "var reason", "var isRetryable", text=sources)
    shown = "failure.reason" in sources
    retry = ('Button(L10n.t("重试"))' in sources) or ('Button("重试")' in sources)
    results.append(("failure_reason_retry", not missing and shown and retry,
                    "DownloadFailure.reason + 视图显示原因 + 重试按钮"
                    if not missing and shown and retry
                    else "缺：" + ", ".join(missing + ([] if shown else ["failure.reason"])
                                            + ([] if retry else ['Button("重试")']))))

    # ③ 断点续传（Range）
    missing = _has("func rangeHeader(existingBytes:", "func resumeOffset(existingBytes:",
                   "func partialSize(", 'forHTTPHeaderField: "Range"',
                   "func mediaDownload(mediaId:", "resumeFrom:", text=sources)
    caller = "resumeFrom: existing" in sources
    ok3 = not missing and caller
    results.append(("resume_range", ok3,
                    "Range 头/续传偏移/半截文件大小齐，调用点带 resumeFrom"
                    if ok3
                    else "缺：" + ", ".join(missing + ([] if caller else ["resumeFrom: existing"]))))

    # ④ 后台下载（与视图生命周期解耦）
    missing = _has("final class MediaDownloadCenter", "private var tasks: [String:",
                   "private var fileTasks: [String:", "func loadFile(", text=sources)
    used = "state.attachmentFile(" in sources
    ok4 = not missing and used
    results.append(("background_decoupled", ok4,
                    "MediaDownloadCenter 按 mediaId 持有在飞任务（tasks/fileTasks），视图走 attachmentFile"
                    if ok4
                    else "缺：" + ", ".join(missing + ([] if used else ["state.attachmentFile("]))))

    # ⑤ 单测覆盖四态
    want = ["func testProgressFractionAndRemaining", "func testFailureReasonClassification",
            "func testDownloadSurvivesCallerCancel", "func testFileDownloadProgressAndSurvival",
            "func testRangeHeaderOnlyWhenPartial"]
    missing = _has(*want, text=tests_txt)
    results.append(("tests_cover_lifecycle", not missing,
                    "单测覆盖 进度/失败分类/跨视图存活/文件附件进度/Range 续传"
                    if not missing else "缺单测：" + ", ".join(missing)))
    return results


def report(src: pathlib.Path, tests: pathlib.Path) -> int:
    print(f"mac_attachment_download_lifecycle 扫描根：{src}")
    results = run_checks(src, tests)
    fails = 0
    for name, ok, detail in results:
        print(f"{'PASS' if ok else 'FAIL'}  {name} — {detail}")
        if not ok:
            fails += 1
    total = len(results)
    print(f"{total - fails}/{total} passed")
    print(f"fails={fails}")
    return fails


# ---- 自检：合成夹具，逐条证明能红能绿 ----
GOOD_SOURCES = {
    "HermesLink/MediaDownload.swift": (
        "enum DownloadFailure: Error {\n"
        "  case unknown\n"
        "  var reason: String { \"未知错误\" }\n"
        "  var isRetryable: Bool { true }\n"
        "}\n"
        "struct DownloadProgress {\n"
        "  var received: Int64\n"
        "  var fraction: Double? { nil }\n"
        "  var remainingSeconds: Double? { nil }\n"
        "}\n"
        "final class MediaDownloadCenter {\n"
        "  private var tasks: [String: Int] = [:]\n"
        "  private var fileTasks: [String: Int] = [:]\n"
        "  func loadFile() {}\n"
        "}\n"),
    "HermesLink/MediaTransfer.swift": (
        "enum MediaTransfer {\n"
        "  static func rangeHeader(existingBytes: Int) -> String? { nil }\n"
        "  static func resumeOffset(existingBytes: Int, status: Int) -> Int { 0 }\n"
        "  static func partialSize(_ url: Int) -> Int { 0 }\n"
        "}\n"),
    "HermesLink/GatewayAPI.swift": (
        "func mediaDownload(mediaId: String, resumeFrom: Int) {\n"
        "  req.setValue(range, forHTTPHeaderField: \"Range\")\n"
        "}\n"),
    "HermesLink/AppState+Media.swift": (
        "func attachmentFile() async {\n"
        "  let existing = 0\n"
        "  _ = try await api.mediaDownload(mediaId: id, resumeFrom: existing)\n"
        "}\n"),
    "HermesLink/ChatView.swift": (
        "struct Chip: View {\n"
        "  var body: some View {\n"
        "    if let progress = job?.progress { ProgressView(value: fraction) }\n"
        "    else if let failure = job?.failure { Text(failure.reason) }\n"
        "    Button(L10n.t(\"重试\")) {}\n"
        "    _ = state.attachmentFile(attachment)\n"
        "  }\n"
        "}\n"),
}
GOOD_TESTS = {
    "MediaDownloadTests.swift": (
        "final class MediaDownloadTests: XCTestCase {\n"
        "  func testProgressFractionAndRemaining() {}\n"
        "  func testFailureReasonClassification() {}\n"
        "  func testDownloadSurvivesCallerCancel() {}\n"
        "  func testFileDownloadProgressAndSurvival() {}\n"
        "}\n"),
    "MediaTransferTests.swift": (
        "final class MediaTransferTests: XCTestCase {\n"
        "  func testRangeHeaderOnlyWhenPartial() {}\n"
        "}\n"),
}


def make_tree(tmp: pathlib.Path, overrides: dict[str, str] | None = None,
              drop: dict[str, str] | None = None, tests_overrides: dict[str, str] | None = None):
    src = tmp / "Sources"
    tst = tmp / "Tests"
    for rel, txt in GOOD_SOURCES.items():
        p = src / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(txt, encoding="utf-8")
    for rel, txt in GOOD_TESTS.items():
        p = tst / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(txt, encoding="utf-8")
    for rel, txt in (overrides or {}).items():
        (src / rel).write_text(txt, encoding="utf-8")
    for rel, frag in (drop or {}).items():
        p = src / rel
        p.write_text(p.read_text(encoding="utf-8").replace(frag, ""), encoding="utf-8")
    for rel, txt in (tests_overrides or {}).items():
        (tst / rel).write_text(txt, encoding="utf-8")
    return src, tst


def selftest() -> int:
    fails = 0

    def expect(name: str, tree, want_red: bool) -> None:
        nonlocal fails
        results = run_checks(*tree)
        red = [n for n, ok, _ in results if not ok]
        got = bool(red)
        if got == want_red:
            print(f"  SELFTEST PASS  {name}（{'红' if got else '绿'}：{red or '全过'}）")
        else:
            print(f"  SELFTEST FAIL  {name}（期望 {'红' if want_red else '绿'}，实得 {red or '全过'}）")
            fails += 1

    with tempfile.TemporaryDirectory() as t:
        tmp = pathlib.Path(t)
        expect("对齐夹具（应绿）", make_tree(tmp / "g"), want_red=False)
        expect("缺 ProgressView(value:)（只有无限转圈）",
               make_tree(tmp / "p", drop={"HermesLink/ChatView.swift": "ProgressView(value: fraction) "}),
               want_red=True)
        expect("失败不可读（无 reason 显示）",
               make_tree(tmp / "f", drop={"HermesLink/ChatView.swift": "Text(failure.reason) "}),
               want_red=True)
        expect("无重试按钮",
               make_tree(tmp / "r", drop={"HermesLink/ChatView.swift": "Button(L10n.t(\"重试\"))"}),
               want_red=True)
        expect("没发 Range 头",
               make_tree(tmp / "g2", drop={"HermesLink/GatewayAPI.swift": 'req.setValue(range, forHTTPHeaderField: "Range")'}),
               want_red=True)
        expect("调用点不传 resumeFrom",
               make_tree(tmp / "e", drop={"HermesLink/AppState+Media.swift": "resumeFrom: existing"}),
               want_red=True)
        expect("没有后台台账（tasks 缺失）",
               make_tree(tmp / "b", drop={"HermesLink/MediaDownload.swift": "private var tasks: [String: Int] = [:]"}),
               want_red=True)
        expect("单测缺 Range 续传断言",
               make_tree(tmp / "t", tests_overrides={"MediaTransferTests.swift": "final class X: XCTestCase {}\n"}),
               want_red=True)
    print(f"selftest fails={fails}")
    return fails


def main() -> int:
    base = pathlib.Path(os.environ.get("HL_ATTACH_MACOS", str(ROOT)))
    ap = argparse.ArgumentParser(description="mac_attachment_download_lifecycle 判据（M-1012）")
    ap.add_argument("--selftest", action="store_true", help="合成夹具自证能红能绿")
    ap.add_argument("--src", default=os.environ.get("HL_ATTACH_SRC", str(DEFAULT_SRC if base == ROOT else base / "Sources")))
    ap.add_argument("--tests", default=os.environ.get("HL_ATTACH_TESTS",
                    str(DEFAULT_TESTS if base == ROOT else base / "Tests" / "HermesLinkTests")))
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    return report(pathlib.Path(a.src), pathlib.Path(a.tests))


if __name__ == "__main__":
    sys.exit(main())
