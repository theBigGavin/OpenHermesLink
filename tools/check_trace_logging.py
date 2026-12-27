#!/usr/bin/env python3
"""trace_logging_android —— 安卓端 trace 级日志判据（M-791）。

为什么要有它：owner 2026-12-02 在既有日志门面（M-781：唯一出口 + 编译开关 + release 剥除）
之上追加口径 ——「日志要把**函数调用、传参、拼装结果（提示词/数据）**记录下」。四件事都能机械
核，不该靠"读代码看着像"（同 mac 端 M-792 的 `macos/tools/check_trace_logging.py`，两端同一套判据）：

  ① 函数入口/出口：`app/app/src/main` 里存在**同一个函数**同时发 `HlLog.traceEnter(` 与
     `HlLog.traceExit(`，且入口带上参数读数 —— 同一函数成对。
  ② 拼装结果：存在 `HlLog.traceAssembled(` 出口，且喂给它的是**拼装完成的最终形态**
     （序列化后的请求体 / 出站帧整串：`.toString()` / `JSONObject(`），不是中间碎片。
  ③ release 编译开关：trace 落点（`HlLog.trace` 函数体）在 `if (BuildConfig.HL_LOG)` 内、trace
     哨兵 `HLTRACE_DEBUG_ONLY_MARKER` 只在该 debug 段；其余源文件不得各自 `BuildConfig.HL_LOG`。
     release buildType 的 `HL_LOG` 是 `"false"`。给了 release 产物（`--apk`/`--build`）时**真 grep**
     dex：产物里 grep 不到 trace 哨兵。
  ④ 掩码可验：门面 `maskRules` 的掩码规则**在检查时真的拿示例 token 跑一遍**（正则抽出来用
     Python re 复算），断言示例 token 不出现明文；且源码里有一个应用 `HlLog.sanitize(` 并断言
     明文不残留的自检调用点（`HlLogSelfTest`）。

用法：
    python3 tools/check_trace_logging.py                 # 扫真源码（+ 存在的 release APK）
    python3 tools/check_trace_logging.py --selftest       # 合成夹具自证能红能绿（不需要 gradle）
    HL_TRACE_SRC=<dir> python3 ... check_trace_logging.py # 覆盖扫描根（默认 app/app/src/main）
    python3 tools/check_trace_logging.py --apk <apk>      # 真 grep 指定 release 产物
    python3 tools/check_trace_logging.py --build          # 真编 release 再 grep（慢，需 JDK/SDK）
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
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent.parent          # 产品仓根
DEFAULT_SRC = ROOT / "app" / "app" / "src" / "main"
FACADE_REL = "java/cd/hermes/hermeslink/HlLog.kt"
GRADLE_REL = "app/app/build.gradle.kts"
TRACE_MARKER = "HLTRACE_DEBUG_ONLY_MARKER"
SAMPLE_TOKEN = "HLTRACE-SAMPLE-TOKEN-0123456789"

# 门面必须提供的 trace 级 API（分级 + 入口 + 出口 + 拼装 + 掩码 + 截断）。
REQUIRED_API = ["fun trace(", "fun traceEnter(", "fun traceExit(",
                "fun traceAssembled(", "fun sanitize(", "fun truncate("]


def strip_comments(text: str) -> str:
    """去掉块注释与整行注释；用于计数时不被注释里的示例干扰。"""
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    kept = []
    for line in text.splitlines():
        if line.lstrip().startswith("//"):
            continue
        kept.append(line)
    return "\n".join(kept)


def kt_files(src: pathlib.Path) -> list[pathlib.Path]:
    return sorted(src.rglob("*.kt"))


def func_bodies(text: str):
    """产出 (函数名, 1-based 行号, 函数体文本)。按第一层花括号配对切（Kotlin `fun name(`）。"""
    for m in re.finditer(r"\bfun\s+(\w+)\s*\(", text):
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


def hl_log_spans(text: str):
    """产出 `if (BuildConfig.HL_LOG) { … }` 的字符区间（按花括号配对）。"""
    spans = []
    for m in re.finditer(r"if\s*\(\s*BuildConfig\.HL_LOG\s*\)\s*\{", text):
        i = m.end() - 1                      # 指向那个 `{`
        depth = 0
        for j in range(i, len(text)):
            if text[j] == "{":
                depth += 1
            elif text[j] == "}":
                depth -= 1
                if depth == 0:
                    spans.append((i, j))
                    break
    return spans


def in_span(spans, pos: int) -> bool:
    return any(a <= pos <= b for a, b in spans)


def _mask_rules(facade_txt: str):
    """从门面 maskRules 里抽 `(正则, 替换)` 原始字符串对。抽不到返回 []。"""
    m = re.search(r"maskRules", strip_comments(facade_txt))
    region = strip_comments(facade_txt)[m.end(): m.end() + 3000] if m else facade_txt
    # 规则形如 `Regex("""正则""") to "\$1***\$2"`：正则用 Kotlin raw string，替换是普通字符串。
    pairs = re.findall(r'Regex\("""(.*?)"""\)\s*to\s*"((?:[^"\\]|\\.)*)"', region, flags=re.S)
    return pairs


def _kotlin_unescape(s: str) -> str:
    return s.replace("\\$", "$").replace('\\"', '"').replace("\\\\", "\\")


def _replacement_to_python(repl: str) -> str:
    return re.sub(r"\$(\d)", r"\\\1", _kotlin_unescape(repl))


def _apply_mask_rules(rules, sample: str) -> str:
    out = sample
    for pattern, replacement in rules:
        try:
            out = re.sub(pattern, _replacement_to_python(replacement), out)
        except re.error:
            return out                          # 抠不出来/语法不收就按原样，交给静态断言补
    return out


def _read(path: pathlib.Path) -> str:
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def _run_checks(src: pathlib.Path, gradle: pathlib.Path) -> list[tuple[str, bool, str]]:
    results: list[tuple[str, bool, str]] = []
    files = kt_files(src)
    facade = src / FACADE_REL
    facade_txt = _read(facade)
    facade_code = strip_comments(facade_txt)

    # ① 门面 API + 函数入口/出口成对带参数
    missing = [api for api in REQUIRED_API if api not in facade_txt]
    results.append(("trace_api", not missing,
                    "trace/enter/exit/assembled/sanitize/truncate API 齐" if not missing
                    else "缺：" + ", ".join(missing)))

    pairs: list[str] = []
    for f in files:
        if f == facade:
            continue
        txt = strip_comments(_read(f))
        for name, line, body in func_bodies(txt):
            if "HlLog.traceEnter(" in body and "HlLog.traceExit(" in body \
                    and re.search(r"HlLog\.traceEnter\([^)]*,", body):
                pairs.append(f"{f.relative_to(src)}:{line} {name}")
    results.append(("entry_exit_pair", bool(pairs),
                    "同函数 traceEnter/traceExit 成对且带参数：" + ", ".join(pairs[:3])
                    if pairs else "找不到同一函数里成对的 traceEnter/traceExit（带参数）"))

    # ② 拼装结果（最终形态）：traceAssembled 且喂的是序列化后的整串
    assembled: list[str] = []
    for f in files:
        if f == facade:
            continue
        lines = _read(f).splitlines()
        for n, line in enumerate(lines):
            if "HlLog.traceAssembled(" not in line:
                continue
            window = "\n".join(lines[max(0, n - 12):n + 1])
            if ".toString()" in window or "JSONObject(" in window or ".data(using:" in window:
                assembled.append(f"{f.relative_to(src)}:{n + 1}")
    results.append(("assembled_final_form", bool(assembled),
                    "拼装结果（最终形态）出口：" + ", ".join(assembled[:3])
                    if assembled else "traceAssembled 没有喂序列化后的最终形态"))

    # ③ release 编译开关
    trace_body = next((b for nm, _ln, b in func_bodies(facade_txt) if nm == "trace"), "")
    trace_gated = "BuildConfig.HL_LOG" in trace_body
    marker_spans = [m.start() for m in re.finditer(re.escape(TRACE_MARKER), facade_code)]
    spans = hl_log_spans(facade_code)
    marker_gated = bool(marker_spans) and all(in_span(spans, p) for p in marker_spans)
    leaked = [str(f.relative_to(src)) for f in files
              if f != facade and "BuildConfig.HL_LOG" in _read(f)]
    gradle_code = _read(gradle)
    rel = gradle_code.find("release {")
    gradle_code_release = gradle_code[rel:] if rel >= 0 else ""
    release_off = '"HL_LOG", "false"' in gradle_code_release
    ok3 = trace_gated and marker_gated and not leaked and release_off
    if not trace_gated:
        detail = "trace 落点未被 if (BuildConfig.HL_LOG) 包住"
    elif not marker_gated:
        detail = "trace 哨兵不在 if (BuildConfig.HL_LOG) 段里"
    elif leaked:
        detail = "调用点各自 BuildConfig.HL_LOG：" + ", ".join(leaked)
    elif not release_off:
        detail = f"release buildType 里没有 HL_LOG=false（查 {gradle}）"
    else:
        detail = "trace 落点在 if (BuildConfig.HL_LOG) 内、哨兵只在 debug 段、release 关、调用点不各自判"
    results.append(("release_compile_switch", ok3, detail))

    # ④ 掩码可验：规则真的跑一遍示例 token + 源码里有应用 sanitize 的自检
    rules = _mask_rules(facade_txt)
    sample = '{"device_secret":"' + SAMPLE_TOKEN + '","text":"hi"}'
    masked = _apply_mask_rules(rules, sample)
    masked_ok = bool(rules) and SAMPLE_TOKEN not in masked and "***" in masked
    sanitize_used: list[str] = []
    for f in files:
        if f == facade:
            continue
        txt = _read(f)
        if "HlLog.sanitize(" in txt and ("***" in txt or "contains(" in txt):
            sanitize_used.append(str(f.relative_to(src)))
    mask_ok = masked_ok and bool(sanitize_used)
    if not rules:
        detail = "门面抽不到 maskRules 正则"
    elif not masked_ok:
        detail = f"示例 token 掩码后仍含明文（rules={len(rules)}）"
    elif not sanitize_used:
        detail = "没有应用 HlLog.sanitize( 的自检调用点"
    else:
        detail = f"示例 token 掩码后明文消失（rules={len(rules)}）· 自检点：{', '.join(sanitize_used)}"
    results.append(("mask_verifiable", mask_ok, detail))
    return results


def _apk_silent(apk: pathlib.Path) -> tuple[bool, str]:
    """release 产物里是否 grep 不到 trace 哨兵（逐 dex 查字节）。"""
    try:
        with zipfile.ZipFile(apk) as z:
            dexes = [n for n in z.namelist() if n.endswith(".dex")]
            if not dexes:
                return False, f"{apk.name} 里没有 dex"
            hit = any(TRACE_MARKER.encode() in z.read(n) for n in dexes)
        return (not hit), ("release 产物不含 trace 哨兵（dex={}）".format(len(dexes)) if not hit
                           else "release 产物里仍有 trace 哨兵（trace 没编剥）")
    except Exception as e:  # noqa: BLE001
        return False, f"读 APK 失败：{e}"


def report(src: pathlib.Path, gradle: pathlib.Path, apk: pathlib.Path | None,
           do_build: bool) -> int:
    print(f"trace_logging_android 扫描根：{src}")
    results = _run_checks(src, gradle)
    # ③ 的二进制腿：给了产物就真 grep；--build 就先真编 release。
    built_apk = apk
    build_failed: str | None = None
    if do_build:
        gradlew = ROOT / "app" / "gradlew"
        if gradlew.is_file():
            try:
                print("… assembleRelease（真编 release 以 grep 产物）")
                subprocess.run([str(gradlew), "assembleRelease", "--no-daemon",
                                "-PversionCode=1", "-PversionName=0.0.0-check"],
                               cwd=str(ROOT / "app"), check=True,
                               capture_output=True, timeout=1800)
                cand = ROOT / "app" / "app" / "build" / "outputs" / "apk" / "release"
                apks = sorted(cand.glob("*.apk")) if cand.is_dir() else []
                built_apk = apks[-1] if apks else None
            except Exception as e:  # noqa: BLE001
                build_failed = f"真编 release 失败：{e}"
        else:
            build_failed = f"没有 {gradlew}"
    if build_failed:
        results.append(("release_build", False, build_failed))
    if built_apk is None:
        cand = ROOT / "app" / "app" / "build" / "outputs" / "apk" / "release"
        apks = sorted(cand.glob("*.apk")) if cand.is_dir() else []
        built_apk = apks[-1] if apks else None
    facade = src / FACADE_REL
    if built_apk is not None and built_apk.is_file():
        # 产物比源码旧 = 它根本没编进这次的改动，grep 它只会给假绿（实测：M-791 收尾时
        # outputs 里躺着改动前的包）。旧产物一律跳过，交给 --build / 发版真编。
        stale = facade.is_file() and built_apk.stat().st_mtime < facade.stat().st_mtime
        if stale:
            results.append(("release_binary_silent", True,
                            f"跳过（{built_apk.name} 比 HlLog.kt 旧 —— 没编进本次改动；--build 真编复核）"))
        else:
            ok, detail = _apk_silent(built_apk)
            results.append(("release_binary_silent", ok, detail))
    else:
        results.append(("release_binary_silent", True,
                        "跳过（无 release 产物；发版/`--build` 时真编复核）"))

    fails = 0
    for name, ok, detail in results:
        print(f"  {'PASS' if ok else 'FAIL'}  {name} — {detail}")
        if not ok:
            fails += 1
    print(f"trace_logging: {len(results) - fails}/{len(results)} checks passed")
    print(f"fails={fails}")
    return fails


# ---- 自检：合成夹具，逐条证明能红能绿 ----

GOOD_FACADE = r'''
package cd.hermes.hermeslink

object HlLog {
    private val maskRules: List<Pair<Regex, String>> = listOf(
        Regex("""(?i)("(?:device_secret|secret|token|password|passwd|pin|api[_-]?key|authorization|mac)"\s*:\s*")[^"]*(")""") to "\$1***\$2",
        Regex("""(?i)(Bearer\s+)[A-Za-z0-9._\-]+""") to "\$1***",
        Regex("""(?i)\b(device_secret|secret|token|password|passwd|pin|api[_-]?key)\b\s*[=:]\s*[^\s,;"}]+""") to "\$1=***",
    )
    fun sanitize(text: String): String {
        var s = text
        for ((p, r) in maskRules) s = p.replace(s, r)
        return s
    }
    fun truncate(text: String, limit: Int = 2048): String = text
    fun trace(category: String, message: String) {
        if (BuildConfig.HL_LOG) {
            val traceOnlyMarker = "HLTRACE_DEBUG_ONLY_MARKER"
            if (traceOnlyMarker.isEmpty()) return
            append(category, "TRACE " + message)
        }
    }
    fun traceEnter(fn: String, params: Map<String, Any?> = emptyMap()) {
        if (!BuildConfig.HL_LOG) return
        trace("trace", "entry " + fn)
    }
    fun traceExit(fn: String, params: Map<String, Any?> = emptyMap(), ms: Long? = null) {
        if (!BuildConfig.HL_LOG) return
        trace("trace", "exit " + fn)
    }
    fun traceAssembled(label: String, payload: String) {
        if (!BuildConfig.HL_LOG) return
        trace("trace", "assembled " + truncate(sanitize(payload)))
    }
}
'''

GOOD_NET = (
    "package cd.hermes.hermeslink\n"
    "class Net {\n"
    "    fun request() {\n"
    "        HlLog.traceEnter(\"Net.request\", mapOf(\"path\" to \"/x\"))\n"
    "        val payload = org.json.JSONObject().put(\"a\", 1)\n"
    "        val wire = payload.toString()\n"
    "        HlLog.traceAssembled(\"POST /x\", wire)\n"
    "        HlLog.traceExit(\"Net.request\", mapOf(\"path\" to \"/x\"), ms = 1)\n"
    "    }\n"
    "}\n"
)

GOOD_SELFTEST = (
    "package cd.hermes.hermeslink\n"
    "object HlLogSelfTest {\n"
    "    const val SAMPLE_TOKEN = \"" + SAMPLE_TOKEN + "\"\n"
    "    fun maskSelfCheck(): Boolean {\n"
    "        val masked = HlLog.sanitize(\"{\\\"device_secret\\\":\\\"$SAMPLE_TOKEN\\\"}\")\n"
    "        return !masked.contains(SAMPLE_TOKEN) && masked.contains(\"***\")\n"
    "    }\n"
    "}\n"
)

GOOD_GRADLE = (
    "android {\n"
    "    buildTypes {\n"
    "        debug { buildConfigField(\"boolean\", \"HL_LOG\", \"true\") }\n"
    "        release {\n"
    "            buildConfigField(\"boolean\", \"HL_LOG\", \"false\")\n"
    "        }\n"
    "    }\n"
    "}\n"
)


def _make_root(tmp: pathlib.Path, *, facade: str = GOOD_FACADE, net: str = GOOD_NET,
               selftest: str = GOOD_SELFTEST, gradle: str = GOOD_GRADLE) -> pathlib.Path:
    root = tmp / "repo"
    src = root / "app" / "app" / "src" / "main" / "java" / "cd" / "hermes" / "hermeslink"
    src.mkdir(parents=True, exist_ok=True)
    (src / "HlLog.kt").write_text(facade, encoding="utf-8")
    (src / "Net.kt").write_text(net, encoding="utf-8")
    (src / "HlLogSelfTest.kt").write_text(selftest, encoding="utf-8")
    g = root / "app" / "app" / "build.gradle.kts"
    g.parent.mkdir(parents=True, exist_ok=True)
    g.write_text(gradle, encoding="utf-8")
    return root


def selftest() -> int:
    fails = 0

    def expect(name: str, root: pathlib.Path, want_red: bool) -> None:
        nonlocal fails
        results = _run_checks(root / "app" / "app" / "src" / "main", root / "app" / "app" / "build.gradle.kts")
        red = [n for n, ok, _ in results if not ok]
        got = bool(red)
        if got == want_red:
            print(f"  SELFTEST PASS  {name}（{'红' if got else '绿'}：{red or '全过'}）")
        else:
            print(f"  SELFTEST FAIL  {name}（期望 {'红' if want_red else '绿'}，实得 {red or '全过'}）")
            fails += 1

    with tempfile.TemporaryDirectory() as t:
        tmp = pathlib.Path(t)
        expect("对齐夹具（应绿）", _make_root(tmp / "g"), want_red=False)
        expect("trace API 缺 exit",
               _make_root(tmp / "a", facade=GOOD_FACADE.replace("fun traceExit(", "fun gone(")),
               want_red=True)
        expect("同函数没有成对 enter/exit",
               _make_root(tmp / "p", net=("package cd.hermes.hermeslink\nclass Net {\n"
                                          "    fun request() {\n"
                                          "        HlLog.traceEnter(\"Net.request\", mapOf(\"p\" to \"/x\"))\n"
                                          "    }\n}\n")),
               want_red=True)
        expect("拼装结果不是最终形态",
               _make_root(tmp / "f", net=("package cd.hermes.hermeslink\nclass Net {\n"
                                          "    fun request() {\n"
                                          "        HlLog.traceEnter(\"Net.request\", mapOf(\"p\" to \"/x\"))\n"
                                          "        HlLog.traceExit(\"Net.request\", mapOf(\"p\" to \"/x\"))\n"
                                          "        HlLog.traceAssembled(\"frag\", text)\n"
                                          "    }\n}\n")),
               want_red=True)
        expect("trace 落点没被 if (BuildConfig.HL_LOG) 包住",
               _make_root(tmp / "c", facade=GOOD_FACADE.replace(
                   "        if (BuildConfig.HL_LOG) {\n"
                   "            val traceOnlyMarker = \"HLTRACE_DEBUG_ONLY_MARKER\"\n"
                   "            if (traceOnlyMarker.isEmpty()) return\n"
                   "            append(category, \"TRACE \" + message)\n"
                   "        }\n",
                   "        val traceOnlyMarker = \"HLTRACE_DEBUG_ONLY_MARKER\"\n"
                   "        append(category, \"TRACE \" + message)\n")),
               want_red=True)
        expect("调用点各自 BuildConfig.HL_LOG",
               _make_root(tmp / "l", net=("package cd.hermes.hermeslink\nclass Net {\n"
                                          "    fun request() {\n"
                                          "        if (BuildConfig.HL_LOG) { HlLog.traceEnter(\"x\", mapOf(\"a\" to 1)) }\n"
                                          "        HlLog.traceExit(\"x\", mapOf(\"a\" to 1))\n"
                                          "    }\n}\n")),
               want_red=True)
        expect("release 没关 HL_LOG",
               _make_root(tmp / "r", gradle=GOOD_GRADLE.replace('"HL_LOG", "false"', '"HL_LOG", "true"')),
               want_red=True)
        expect("掩码规则不掩示例 token",
               _make_root(tmp / "m", facade=GOOD_FACADE.replace("device_secret|secret|token", "zzz")),
               want_red=True)
        expect("没有应用 sanitize 的自检点",
               _make_root(tmp / "s", selftest="package cd.hermes.hermeslink\nobject X\n"),
               want_red=True)
    print(f"selftest fails={fails}")
    return fails


def main() -> int:
    ap = argparse.ArgumentParser(description="trace_logging_android 判据（M-791）")
    ap.add_argument("--selftest", action="store_true", help="合成夹具自证能红能绿")
    ap.add_argument("--src", default=os.environ.get("HL_TRACE_SRC", str(DEFAULT_SRC)),
                    help="扫描根（默认 app/app/src/main）")
    ap.add_argument("--apk", default=os.environ.get("HL_TRACE_RELEASE_APK", ""),
                    help="真 grep 的 release 产物（默认自动找 outputs/apk/release/*.apk）")
    ap.add_argument("--build", action="store_true", help="真编 release 再 grep（慢，需 JDK/SDK）")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    src = pathlib.Path(a.src)
    gradle = ROOT / GRADLE_REL
    apk = pathlib.Path(a.apk) if a.apk else None
    return report(src, gradle, apk, a.build)


if __name__ == "__main__":
    sys.exit(main())
