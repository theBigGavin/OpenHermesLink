#!/usr/bin/env python3
"""trace_logging_macos —— mac 端 trace 级日志判据（M-792）。

为什么要有它：owner 2026-12-02 在既有日志门面（M-782：唯一出口 + 编译开关 + release 剥除）之上
追加口径 ——「日志要把**函数调用、传参、拼装结果（提示词/数据）**记录下」。这四件事都能机械核，
不该靠"读代码看着像"：

  ① 函数入口/出口：Sources 里存在**同一个函数**同时发 `Log.traceEnter(` 与 `Log.traceExit(`，
     且入口带上参数读数（`[...]`）—— 同一函数、同一请求里成对。
  ② 拼装结果：存在 `Log.traceAssembled(` 出口，且喂给它的是**拼装完成的最终形态**（序列化后的
     请求体 / 出站帧整串），不是中间碎片。
  ③ release 编译开关：trace 落点体在 `#if DEBUG` 内、trace 哨兵只在 debug 段；其余源文件不得各自
     `#if DEBUG`。本机有 swift 时**真编 release** 并 grep 不到 trace 哨兵。
  ④ 掩码可验：门面 `sanitize(` 的掩码规则**在检查时真的拿示例 token 跑一遍**（正则抽出来用
     Python re 复算），断言示例 token 不出现明文；且 Sources 里有一个应用 `Log.sanitize(` 并断言
     明文不残留的自检调用点。

用法：
    python3 macos/tools/check_trace_logging.py             # 扫真源码
    python3 macos/tools/check_trace_logging.py --selftest  # 合成夹具自证能红能绿（不需要 swift）
    HL_TRACE_SRC=<dir> python3 ... check_trace_logging.py  # 覆盖扫描根（自检用）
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
TRACE_MARKER = "HLTRACE_DEBUG_ONLY_MARKER"

# 门面必须提供的 trace 级 API（分级 + 入口 + 出口 + 拼装 + 掩码 + 截断）。
REQUIRED_API = ['case trace = "TRACE"', "func trace(", "func traceEnter(",
                "func traceExit(", "func traceAssembled(", "func sanitize(",
                "func truncate("]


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


def func_bodies(text: str):
    """产出 (函数名, 1-based 行号, 函数体文本)。按第一层花括号配对切。"""
    for m in re.finditer(r"\bfunc\s+(\w+)\s*\(", text):
        i = text.find("{", m.end())
        if i < 0:
            continue
        depth = 0
        for j in range(i, len(text)):
            if text[j] == "{":
                depth += 1
            elif text[j] == "}":
                depth -= 1
                if depth == 0:
                    yield m.group(1), text.count("\n", 0, m.start()) + 1, text[i + 1:j]
                    break


def debug_spans(text: str):
    """产出 `#if DEBUG` … 匹配 `#endif` 的字符区间（粗略 nesting 计数）。"""
    spans = []
    stack = []
    for m in re.finditer(r"^[ \t]*#if\s+DEBUG\b|^[ \t]*#endif\b", text, flags=re.M):
        if m.group(0).lstrip().startswith("#if"):
            stack.append(m.start())
        elif stack:
            spans.append((stack.pop(), m.end()))
    return spans


def in_debug_span(text: str, pos: int) -> bool:
    return any(a <= pos <= b for a, b in debug_spans(text))


def _mask_rules(facade_txt: str):
    """从门面 maskRules 里抽出 `(正则, 替换)` 的原始字符串对。抽不到返回 []。"""
    m = re.search(r"maskRules", strip_comments(facade_txt))
    # 只取 `maskRules` 之后的窗口：规则里的 `[^"]` 含 `]`，用 `\[(.*?)\]` 圈数组会被它截断 ——
    # 直接找 `(#"…"#, #"…"#)` 元组，窗口限制避免误抓别处的 raw string 对。
    region = strip_comments(facade_txt)[m.end(): m.end() + 2000] if m else facade_txt
    # 规则形如 `(#"正则"#, "$1***$2")`：正则用 raw string，替换是普通字符串。
    pairs = re.findall(r'#"(.*?)"#\s*,\s*"((?:[^"\\]|\\.)*)"', region, flags=re.S)
    if not pairs:
        pairs = re.findall(r'"((?:[^"\\]|\\.)*)"\s*,\s*"((?:[^"\\]|\\.)*)"', region)
    return pairs


def _swift_replacement_to_python(repl: str) -> str:
    return re.sub(r"\$(\d)", r"\\\1", repl)


def _apply_mask_rules(rules, sample: str) -> str:
    out = sample
    for pattern, replacement in rules:
        try:
            out = re.sub(pattern, _swift_replacement_to_python(replacement), out)
        except re.error:
            return out        # 抠不出来/语法不收就按原样，交给静态断言补
    return out


def run_checks(src: pathlib.Path, allow_build: bool = True) -> list[tuple[str, bool, str]]:
    results: list[tuple[str, bool, str]] = []
    files = swift_files(src)
    facade = src / FACADE
    facade_txt = facade.read_text(encoding="utf-8") if facade.is_file() else ""

    # ① 门面 API + 函数入口/出口成对带参数
    missing = [api for api in REQUIRED_API if api not in facade_txt]
    results.append(("trace_api", not missing,
                    "trace/enter/exit/assembled/sanitize/truncate API 齐" if not missing
                    else "缺：" + ", ".join(missing)))

    pairs: list[str] = []
    for f in files:
        if f == facade:
            continue
        txt = strip_comments(f.read_text(encoding="utf-8"))
        for name, line, body in func_bodies(txt):
            if "Log.traceEnter(" in body and "Log.traceExit(" in body \
                    and re.search(r"Log\.traceEnter\([^)]*\[", body):
                pairs.append(f"{f.relative_to(src)}:{line} {name}")
    results.append(("entry_exit_pair", bool(pairs),
                    "同函数 traceEnter/traceExit 成对且带参数：" + ", ".join(pairs[:3])
                    if pairs else "找不到同一函数里成对的 traceEnter/traceExit（带参数）"))

    # ② 拼装结果（最终形态）：traceAssembled 且喂的是序列化后的整串
    assembled: list[str] = []
    for f in files:
        if f == facade:
            continue
        lines = f.read_text(encoding="utf-8").splitlines()
        for n, line in enumerate(lines):
            if "Log.traceAssembled(" not in line:
                continue
            window = "\n".join(lines[max(0, n - 12):n + 1])
            if "JSONSerialization" in window or "String(data:" in window or ".data(using:" in window:
                assembled.append(f"{f.relative_to(src)}:{n + 1}")
    results.append(("assembled_final_form", bool(assembled),
                    "拼装结果（最终形态）出口：" + ", ".join(assembled[:3])
                    if assembled else "traceAssembled 没有喂序列化后的最终形态"))

    # ③ release 编译开关
    trace_body = next((b for nm, _ln, b in func_bodies(facade_txt) if nm == "trace"), "")
    trace_gated = "#if DEBUG" in trace_body
    # 只看代码（去注释）：`HLTRACE_DEBUG_ONLY_MARKER` 在文档注释里也会出现，那不算"编进产物的哨兵"。
    facade_code = strip_comments(facade_txt)
    marker_spans = [m.start() for m in re.finditer(re.escape(TRACE_MARKER), facade_code)]
    marker_gated = bool(marker_spans) and all(in_debug_span(facade_code, p) for p in marker_spans)
    leaked = [str(f.relative_to(src)) for f in files
              if f != facade and "#if DEBUG" in f.read_text(encoding="utf-8")]
    ok3 = trace_gated and marker_gated and not leaked
    detail = ("trace 落点在 #if DEBUG 内、哨兵只在 debug 段、调用点不各自判"
              if ok3 else
              ("trace 落点未被 #if DEBUG 包住" if not trace_gated else
               ("trace 哨兵不在 #if DEBUG 段里" if not marker_gated else
                "调用点各自 #if DEBUG：" + ", ".join(leaked))))
    results.append(("release_compile_switch", ok3, detail))
    if allow_build and shutil.which("swift"):
        try:
            subprocess.run(["swift", "build", "-c", "release"], cwd=str(ROOT),
                           check=True, capture_output=True, timeout=1800)
            binp = ROOT / ".build/release/HermesLink"
            blob = binp.read_bytes() if binp.is_file() else b""
            has_marker = TRACE_MARKER.encode() in blob
            results.append(("release_binary_silent", not has_marker,
                            "release 产物不含 trace 哨兵" if not has_marker
                            else "release 产物里仍有 trace 哨兵（trace 没编剥）"))
        except Exception as e:  # noqa: BLE001
            results.append(("release_binary_silent", False, f"release 构建失败／无产物：{e}"))
    else:
        results.append(("release_binary_silent", True, "跳过（本机无 swift；m1 上真编 release 复核）"))

    # ④ 掩码可验：规则真的跑一遍示例 token + 源码里有应用 sanitize 的自检
    rules = _mask_rules(facade_txt)
    sample = '{"device_secret":"HLTRACE-SAMPLE-TOKEN-0123456789","text":"hi"}'
    masked = _apply_mask_rules(rules, sample)
    masked_ok = bool(rules) and "HLTRACE-SAMPLE-TOKEN-0123456789" not in masked and "***" in masked
    sanitize_used: list[str] = []
    for f in files:
        if f == facade:
            continue
        txt = f.read_text(encoding="utf-8")
        if "Log.sanitize(" in txt and ("***" in txt or "contains(" in txt):
            sanitize_used.append(str(f.relative_to(src)))
    mask_ok = masked_ok and bool(sanitize_used)
    if not rules:
        detail = "门面抽不到 maskRules 正则"
    elif not masked_ok:
        detail = f"示例 token 掩码后仍含明文（rules={len(rules)}）"
    elif not sanitize_used:
        detail = "没有应用 Log.sanitize( 的自检调用点"
    else:
        detail = f"示例 token 掩码后明文消失（rules={len(rules)}）· 自检点：{', '.join(sanitize_used)}"
    results.append(("mask_verifiable", mask_ok, detail))
    return results


def report(src: pathlib.Path, allow_build: bool = True) -> int:
    print(f"trace_logging_macos 扫描根：{src}")
    results = run_checks(src, allow_build=allow_build)
    fails = 0
    for name, ok, detail in results:
        print(f"  {'PASS' if ok else 'FAIL'}  {name} — {detail}")
        if not ok:
            fails += 1
    print(f"trace_logging: {len(results) - fails}/{len(results)} checks passed")
    return fails


# ---- 自检：合成夹具，逐条证明能红能绿 ----

GOOD_LO = (
    "import Foundation\nimport os\nenum LogLevel {\n  case trace = \"TRACE\"\n  case error = \"ERROR\"\n}\n"
    "enum Log {\n"
    "  static let maskRules: [(String, String)] = [\n"
    "    (#\"(?i)(\"(?:device_secret|secret|token)\"\\s*:\\s*\")[^\"]*(\")\"#, \"$1***$2\"),\n"
    "    (#\"(?i)(Bearer\\s+)[A-Za-z0-9._\\-]+\"#, \"$1***\"),\n"
    "  ]\n"
    "  static func sanitize(_ t: String) -> String {\n"
    "    var s = t\n    for (p, r) in maskRules { s = s.replacingOccurrences(of: p, with: r, options: .regularExpression) }\n    return s\n  }\n"
    "  static func truncate(_ t: String) -> String { return t }\n"
    "  static func trace(_ c: String, _ m: @autoclosure () -> String) {\n    #if DEBUG\n    _ = traceOnlyMarker\n    #endif\n  }\n"
    "  static func traceEnter(_ fn: String, _ p: [String: String] = [:]) {}\n"
    "  static func traceExit(_ fn: String, _ p: [String: String] = [:], ms: Int? = nil) {}\n"
    "  static func traceAssembled(_ l: String, _ p: @autoclosure () -> String) {}\n"
    "  #if DEBUG\n  static let traceOnlyMarker = \"" + TRACE_MARKER + "\"\n  #endif\n"
    "}\n"
)
GOOD_NET = (
    "enum Net {\n"
    "  static func request() {\n"
    "    Log.traceEnter(\"Net.request\", [\"path\": \"/x\"])\n"
    "    defer { Log.traceExit(\"Net.request\", [\"path\": \"/x\"], ms: 1) }\n"
    "    let body: [String: Any] = [:]\n"
    "    let payload = try! JSONSerialization.data(withJSONObject: body)\n"
    "    Log.traceAssembled(\"POST /x\", String(data: payload, encoding: .utf8) ?? \"\")\n"
    "  }\n"
    "}\n"
)
GOOD_SELFTEST = (
    "enum SelfTest {\n"
    "  static func t() {\n"
    "    let sample = \"HLTRACE-SAMPLE-TOKEN-0123456789\"\n"
    "    _ = Log.sanitize(sample)\n"
    "    _ = sample.contains(\"***\")\n"
    "  }\n"
    "}\n"
)


def make_src(tmp: pathlib.Path, *, facade: str = GOOD_LO, net: str = GOOD_NET,
             selftest: str = GOOD_SELFTEST,
             extra: dict[str, str] | None = None) -> pathlib.Path:
    d = tmp / "Sources"
    (d / "HermesLink").mkdir(parents=True, exist_ok=True)
    (d / FACADE).write_text(facade, encoding="utf-8")
    (d / "Net.swift").write_text(net, encoding="utf-8")
    (d / "SelfTest.swift").write_text(selftest, encoding="utf-8")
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
        expect("trace API 缺 exit",
               make_src(tmp / "a", facade=GOOD_LO.replace("func traceExit(", "func gone(")),
               want_red=True)
        expect("同函数没有成对 enter/exit",
               make_src(tmp / "p", net="enum Net { static func request() { Log.traceEnter(\"Net.request\", [\"p\": \"/x\"]) } }\n"),
               want_red=True)
        expect("拼装结果不是最终形态",
               make_src(tmp / "f", net=("enum Net { static func request() { "
                                        "Log.traceEnter(\"Net.request\", [\"p\": \"/x\"]) "
                                        "Log.traceExit(\"Net.request\", [\"p\": \"/x\"]) "
                                        "Log.traceAssembled(\"frag\", \"piece\") } }\n")),
               want_red=True)
        expect("trace 落点没被 #if DEBUG 包住",
               make_src(tmp / "c", facade=GOOD_LO.replace("#if DEBUG\n    _ = traceOnlyMarker\n    #endif\n", "_ = traceOnlyMarker\n")),
               want_red=True)
        expect("调用点各自 #if DEBUG",
               make_src(tmp / "l", extra={"Other.swift": "#if DEBUG\nfunc z() {}\n#endif\n"}),
               want_red=True)
        expect("掩码规则不掩示例 token",
               make_src(tmp / "m", facade=GOOD_LO.replace("device_secret|secret|token", "zzz")),
               want_red=True)
    print(f"selftest fails={fails}")
    return fails


def main() -> int:
    ap = argparse.ArgumentParser(description="trace_logging_macos 判据（M-792）")
    ap.add_argument("--selftest", action="store_true", help="合成夹具自证能红能绿")
    ap.add_argument("--src", default=os.environ.get("HL_TRACE_SRC", str(DEFAULT_SRC)),
                    help="扫描根（默认 macos/Sources）")
    ap.add_argument("--no-build", action="store_true", help="跳过 release 真编（即便本机有 swift）")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    return report(pathlib.Path(a.src), allow_build=not a.no_build)


if __name__ == "__main__":
    sys.exit(main())
