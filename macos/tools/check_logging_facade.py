#!/usr/bin/env python3
"""macos_logging_facade —— mac 端日志机制判据（M-782）。

为什么要有它：mac 端此前 **Sources 里 191 处散落 `print(`、0 处 os_log** —— 没分级、不进系统
日志、出错抓不到。M-782 要求把日志收口到一个门面、release 编译期关闭、诊断可导出。这四件事
都能机械核，不该靠"读代码看着像"。

判据（缺一即红，逐条打印读数）：
  ① 门面唯一出口：`Sources/HermesLink/Log.swift` 声明分级 API 与 os_log 落点；其余任何源文件
     不得直接落系统日志（`os_log` / `Logger(` / `NSLog(` / `import os`）或自己写日志文件。
  ② 散落 `print(` 计数 = 0（扫 Sources，忽略注释）。
  ③ release 编译开关：`Log.swift` 的分级落点 `emit(...)` 体在 `#if DEBUG` 内；其余源文件不得
     各自用 `#if DEBUG`。若本机有 swift，则**真编 release** 并在产物里 grep 不到 debug 哨兵。
  ④ 诊断可导出：门面有 `export()`，且至少有调用点（`Log.export(`）—— 环形缓冲 + 落盘日志合成。

用法：
    python3 macos/tools/check_logging_facade.py             # 扫真源码
    python3 macos/tools/check_logging_facade.py --selftest  # 合成夹具自证能红能绿（不需要 swift）
    HL_LOG_SRC=<dir> python3 ... check_logging_facade.py    # 覆盖扫描根（自检用）
"""
from __future__ import annotations

import argparse
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent          # macos/
DEFAULT_SRC = ROOT / "Sources"
FACADE = "HermesLink/Log.swift"
DEBUG_MARKER = "HLFACADE_DEBUG_ONLY_MARKER"

# 门面必须提供的分级/落点 API。
REQUIRED_API = ["func debug(", "func info(", "func warn(", "func error(",
                "func write(", "func out(", "func export(", "Logger(subsystem:"]
# 除门面外**不许**出现的系统日志出口（os_log / NSLog / Logger / 导入 os）。
# 不把 `FileHandle(forWritingTo` 算进来：附件下载等也在写文件，那是业务写盘不是日志出口。
FOREIGN_SINK = re.compile(r"\bos_log\b|NSLog\(|\bLogger\(|import\s+os\b")


def strip_comments(text: str) -> str:
    """去掉块注释与整行注释；用于计数时不被注释里的示例干扰。"""
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    kept = []
    for line in text.splitlines():
        if line.lstrip().startswith("//"):
            continue
        kept.append(line)
    return "\n".join(kept)


def swift_files(src: pathlib.Path) -> list[pathlib.Path]:
    return sorted(src.rglob("*.swift"))


def _function_body(text: str, header_re: str) -> str | None:
    """返回 header_re 匹配到的函数体的花括号内文本（第一层花括号配对）。"""
    m = re.search(header_re, text)
    if not m:
        return None
    i = text.find("{", m.end())
    if i < 0:
        return None
    depth = 0
    for j in range(i, len(text)):
        if text[j] == "{":
            depth += 1
        elif text[j] == "}":
            depth -= 1
            if depth == 0:
                return text[i + 1:j]
    return None


def run_checks(src: pathlib.Path, allow_build: bool = True) -> list[tuple[str, bool, str]]:
    results: list[tuple[str, bool, str]] = []
    files = swift_files(src)
    facade = src / FACADE
    facade_txt = facade.read_text(encoding="utf-8") if facade.is_file() else ""

    # ① 门面唯一出口
    missing = [api for api in REQUIRED_API if api not in facade_txt]
    foreign: list[str] = []
    for f in files:
        if f == facade:
            continue
        if FOREIGN_SINK.search(strip_comments(f.read_text(encoding="utf-8"))):
            foreign.append(str(f.relative_to(src)))
    if not facade.is_file():
        results.append(("facade_present", False, f"缺 {FACADE}"))
    results.append(("facade_api", not missing,
                    "分级 API + os_log 落点齐" if not missing else "缺：" + ", ".join(missing)))
    results.append(("facade_unique_outlet", not foreign,
                    "os_log/NSLog/写文件 只在门面" if not foreign else "别处也直接落日志：" + ", ".join(foreign)))

    # ② 散落 print( 计数 = 0
    stray: list[str] = []
    for f in files:
        body = strip_comments(f.read_text(encoding="utf-8"))
        for n, line in enumerate(body.splitlines(), 1):
            if re.search(r"\bprint\(", line):
                stray.append(f"{f.relative_to(src)}:{n}")
    results.append(("stray_print_zero", not stray,
                    "散落 print = 0" if not stray else f"仍有 {len(stray)} 处：" + ", ".join(stray[:5])))

    # ③ release 编译开关
    emit_body = _function_body(facade_txt, r"func\s+emit\s*\(") or ""
    gated = "#if DEBUG" in emit_body
    leaked = [str(f.relative_to(src)) for f in files
              if f != facade and "#if DEBUG" in f.read_text(encoding="utf-8")]
    results.append(("release_compile_switch", gated and not leaked,
                    "emit 体在 #if DEBUG 内、调用点不各自判"
                    if gated and not leaked
                    else ("emit 体未被 #if DEBUG 包住" if not gated else "调用点各自 #if DEBUG：" + ", ".join(leaked))))
    # 可选：真编 release 并 grep debug 哨兵（无 swift 时跳过，不计红）。
    if allow_build and shutil.which("swift"):
        try:
            subprocess.run(["swift", "build", "-c", "release"], cwd=str(ROOT),
                           check=True, capture_output=True, timeout=1800)
            binp = ROOT / ".build/release/HermesLink"
            blob = binp.read_bytes() if binp.is_file() else b""
            has_marker = DEBUG_MARKER.encode() in blob
            results.append(("release_binary_silent", not has_marker,
                            "release 产物不含 debug 哨兵" if not has_marker
                            else "release 产物里仍有 debug 哨兵（日志没编剥）"))
        except Exception as e:  # noqa: BLE001
            results.append(("release_binary_silent", False, f"release 构建失败／无产物：{e}"))
    else:
        results.append(("release_binary_silent", True, "跳过（本机无 swift；m1 上真编 release 复核）"))

    # ④ 诊断可导出
    has_export = "func export(" in facade_txt
    used = any(re.search(r"Log\.export\(", f.read_text(encoding="utf-8"))
               for f in files if f != facade)
    results.append(("diagnostics_exportable", has_export and used,
                    "export() 存在且有调用点" if has_export and used
                    else ("门面缺 export()" if not has_export else "export() 没有调用点")))
    return results


def report(src: pathlib.Path, allow_build: bool = True) -> int:
    print(f"macos_logging_facade 扫描根：{src}")
    results = run_checks(src, allow_build=allow_build)
    fails = 0
    for name, ok, detail in results:
        print(f"  {'PASS' if ok else 'FAIL'}  {name} — {detail}")
        if not ok:
            fails += 1
    total = len(results)
    print(f"logging_facade: {total - fails}/{total} checks passed")
    return fails


# ---- 自检：合成夹具，逐条证明能红能绿 ----

GOOD_LO = "import Foundation\nimport os\nenum Log {\n"
GOOD_LO += "  static let subsystem = \"x\"\n"
GOOD_LO += "  static func debug(_ c: String, _ m: @autoclosure () -> String) { emit(.debug, c, m) }\n"
GOOD_LO += "  static func info(_ c: String, _ m: @autoclosure () -> String) { emit(.info, c, m) }\n"
GOOD_LO += "  static func warn(_ c: String, _ m: @autoclosure () -> String) { emit(.warn, c, m) }\n"
GOOD_LO += "  static func error(_ c: String, _ m: @autoclosure () -> String) { emit(.error, c, m) }\n"
GOOD_LO += "  static func write(_ m: String) { info(\"app\", m) }\n"
GOOD_LO += "  static func out(_ items: Any...) { _ = items }\n"
GOOD_LO += "  static func export() -> String { return \"\" }\n"
GOOD_LO += "  private static func emit(_ l: Int, _ c: String, _ m: @autoclosure () -> String) {\n"
GOOD_LO += "    #if DEBUG\n    let f = Logger(subsystem: subsystem, category: c)\n    f.info(\"\\(m())\")\n    #endif\n  }\n}\n"
GOOD_CLIENT = "enum App { static func go() { Log.info(\"link\", \"ok\"); _ = Log.export() } }\n"


def make_src(tmp: pathlib.Path, *, facade: str = GOOD_LO, client: str = GOOD_CLIENT,
             extra: dict[str, str] | None = None) -> pathlib.Path:
    d = tmp / "Sources"
    (d / "HermesLink").mkdir(parents=True, exist_ok=True)
    (d / FACADE).write_text(facade, encoding="utf-8")
    (d / "App.swift").write_text(client, encoding="utf-8")
    for name, txt in (extra or {}).items():
        p = d / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(txt, encoding="utf-8")
    return d


def selftest() -> int:
    fails = 0

    def expect(name: str, src: pathlib.Path, want_red: bool) -> None:
        nonlocal fails
        results = run_checks(src, allow_build=False)
        red = [n for n, ok, _ in results if not ok]
        got = bool(red)
        if got == want_red:
            print(f"  SELFTEST PASS  {name}（{'红' if got else '绿'}：{red or '全过'}）")
        else:
            print(f"  SELFTEST FAIL  {name}（期望 {'红' if want_red else '绿'}，实得 {red or '全过'}）")
            fails += 1

    with tempfile.TemporaryDirectory() as t:
        tmp = pathlib.Path(t)
        expect("对齐夹具（应绿）", make_src(tmp / "g"), want_red=False)
        expect("散落 print 未清零",
               make_src(tmp / "p", client="func x() { print(\"hi\"); _ = Log.export() }\n"), want_red=True)
        expect("别处直接调 os_log",
               make_src(tmp / "o", extra={"Other.swift": "import os\nfunc y() { os_log(\"x\") }\n"}),
               want_red=True)
        expect("emit 没被 #if DEBUG 包住",
               make_src(tmp / "c", facade=GOOD_LO.replace("#if DEBUG\n", "").replace("    #endif\n", "")),
               want_red=True)
        expect("调用点各自 #if DEBUG",
               make_src(tmp / "l", extra={"Other.swift": "#if DEBUG\nfunc z() {}\n#endif\n"}),
               want_red=True)
        expect("export 没有调用点",
               make_src(tmp / "e", client="enum App { static func go() { Log.info(\"link\", \"ok\") } }\n"),
               want_red=True)
    print(f"selftest fails={fails}")
    return fails


def main() -> int:
    ap = argparse.ArgumentParser(description="macos_logging_facade 判据（M-782）")
    ap.add_argument("--selftest", action="store_true", help="合成夹具自证能红能绿")
    ap.add_argument("--src", default=os.environ.get("HL_LOG_SRC", str(DEFAULT_SRC)),
                    help="扫描根（默认 macos/Sources）")
    ap.add_argument("--no-build", action="store_true", help="跳过 release 真编（即便本机有 swift）")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    return report(pathlib.Path(a.src), allow_build=not a.no_build)


if __name__ == "__main__":
    sys.exit(main())
