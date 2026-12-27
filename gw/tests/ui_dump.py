#!/usr/bin/env python3
"""设备 a11y 树的**多策略读取层**：同一次读取里依次换读法，一种能解析出完整树就用它。

背景：story A-293（ZTE A2023P / Android 13，挂 m1）上 `uiautomator dump` 读不出可用 UI 树，配对
门禁 step 8 直接 `<no parseable dump>`；story A-302（devbox 模拟器，2026-11-16）上 dump 把
`ERROR: null root node returned by UiTestAutomationBridge.` 打到 stderr、**文件却是有效 XML**，
旧实现只看 stdout 就判 no-xml。既有实现只有一种读法（写 `/sdcard/ui.xml` 再 `adb shell cat`），
读不出时**静默**返回空串，调用点再把「读不到」当成「控件不在」→ 假红 + 无从定位。

**判据是设备上那个文件能不能读出可解析的 `<hierarchy>`，不是 dump 命令的 stdout / 退出码**
（A-302 的核心教训）。`read()` 逐个试这三种读法，第一种解析出**完整** XML 的胜出：

1. `exec-out-tty`  —— `adb exec-out uiautomator dump /dev/tty`，直接走 stdout，不落地文件；
2. `file-cat`      —— 先 `rm` 候选路径，再 `uiautomator dump`（不带路径走 ROM 默认，再一次带显式
   路径），然后 cat **dump 实际写的那个文件**：候选来自 dump 自己报的 `dumped to:` 行 + AOSP 默认
   `/sdcard/window_dump.xml` + 历史路径 `/sdcard/ui.xml`（devbox 上旧实现 cat 的路径根本没有）；
3. `compressed`    —— `uiautomator dump --compressed`，树大时输出小、解析更稳。

`null root node` / `could not get idle state` 会被点名为对应状态并在有界轮数内重试（带稳定等待）；
全部失败时抛 `DumpUnavailable`，报告逐条给出**读法 + 路径 + 原始输出 + 重试轮数** —— 绝不静默返回
空串把「读不到」混进断言。`read()` 不抛（返回带 `ok()` 的结果），`read_or_fail()` 抛。

    python3 -c "import ui_dump; r = ui_dump.read(); print(r.strategy, len(r.nodes))"
"""

from __future__ import annotations

import re
import time

import devhost
import ui_xml

# 设备上 uiautomator dump 的实际落点：AOSP 不带路径时写 `/sdcard/window_dump.xml`。旧实现只认
# 自己拼的 `/sdcard/ui.xml`，而 devbox ROM（2026-11-16 实测）的 dump 没写这个路径 —— 文件明明有效
# （6172–9166 字节），读法却回 `cat: /sdcard/ui.xml: No such file or directory`，于是整条读屏链
# 回退到全失败。落点是「dump 写了哪」的事实，不是它打印了什么。
DUMP_DEFAULT = "/sdcard/window_dump.xml"
_LEGACY_PATHS = {False: "/sdcard/ui.xml", True: "/sdcard/ui_c.xml"}
_DUMPED_TO_RE = re.compile(r"dumped to:?\s*(/\S+?\.xml)")
# 重试上限：噪声（null root node / could not get idle state）时等一拍再来，但最多这么多轮，
# 避免设备真坏时无限重试。`read(retries=…)` 只允许调小，不允许超过这个值。
RETRY_LIMIT = 4


def _dedupe(items) -> list:
    seen, out = set(), []
    for it in items:
        if it and it not in seen:
            seen.add(it)
            out.append(it)
    return out


class DumpUnavailable(RuntimeError):
    """三种读法都拿不到可用 UI 树。带每种读法的原始输出，供门禁点名原因。"""

    def __init__(self, readings: list[dict], attempts: int):
        self.readings = readings
        self.attempts = attempts
        super().__init__(self.report())

    def report(self) -> str:
        lines = [f"could not read a usable a11y tree after {self.attempts} attempt(s); "
                 f"{len(self.readings)} strategy reading(s):"]
        for r in self.readings:
            paths = ",".join(r.get("paths", [])) or "(none)"
            lines.append(
                f"  [{r['strategy']}] status={r['status']} paths={paths} bytes={r['bytes']} "
                f"parse_error={r.get('parse_error', '')!r} output={r['output_snippet']!r}")
        return "\n".join(lines)


class DumpResult:
    """一次多策略读取的结果：胜出的读法 + 解析出的节点 + 每种读法的读数。"""

    def __init__(self, strategy: str, xml: str, nodes: list[dict], readings: list[dict],
                 attempts: int):
        self.strategy = strategy
        self.xml = xml
        self.nodes = nodes
        self.readings = readings
        self.attempts = attempts

    def ok(self) -> bool:
        return bool(self.nodes)

    def failure(self) -> DumpUnavailable:
        return DumpUnavailable(self.readings, self.attempts)

    def explain(self) -> str:
        """一行可贴进 FAIL 的原因；读成功了也给出胜出读法与节点数（读数而非形容词）。"""
        if self.ok():
            return f"read via {self.strategy}: {len(self.nodes)} nodes"
        return f"unreadable: {' | '.join(r['strategy'] + '=' + r['status'] for r in self.readings)}"


def _decode(data) -> str:
    if data is None:
        return ""
    if isinstance(data, bytes):
        return data.decode("utf-8", errors="replace")
    return data


def _exec_out(cmd: str, timeout: int = 90) -> str:
    """`adb exec-out …` 取原始字节：text=True 时子进程会对非法 UTF-8 抛，所以手动解码替换坏字节。"""
    return _decode(devhost.run(cmd, timeout, text=False).stdout)


def _shell(cmd: str, timeout: int = 90) -> str:
    return _decode(devhost.run(cmd, timeout).stdout)


def _reading(strategy: str, output: str, status: str, parse_error: str = "",
             paths: list | None = None) -> dict:
    return {
        "strategy": strategy,
        "status": status,
        "parse_error": parse_error,
        "paths": list(paths or []),
        "bytes": len(output.encode("utf-8", errors="replace")),
        "output_snippet": output[:240],
    }


def _noise_status(raw: str) -> str:
    """把 uiautomator 的两句噪音点成状态名；没有噪音回空串。"""
    low = raw.lower()
    if "null root node" in low:
        return "null-root"
    if "could not get idle" in low:
        return "no-idle-state"
    return ""


def _dump_raw(compressed: bool, path: str = "") -> str:
    """跑一次 `uiautomator dump`，回 **stdout + stderr**。

    **判据不是这两样**（story A-302）：devbox 上 dump 把
    `ERROR: null root node returned by UiTestAutomationBridge.` 打到 stderr、stdout 空，而设备上
    那个文件是有效的 —— 旧实现只看 stdout，于是一律判 no-xml。这里只用它们**找落点**（`dumped to:`
    行）和在失败时点名噪音，判定以读回的文件能不能解析为准。
    """
    flag = "--compressed " if compressed else ""
    cmd = f"adb shell uiautomator dump {flag}{path}".rstrip()
    proc = devhost.run(cmd, 90)
    out = _decode(getattr(proc, "stdout", ""))
    err = _decode(getattr(proc, "stderr", ""))
    return (out + ("\n" if out and err else "") + err).strip()


def _classify_file_failure(raw: str, statuses: list[tuple[str, str]]) -> str:
    """文件读法全失败时，给一个能点名原因的状态：截断 > 噪音 > 读不出 XML。"""
    per_file = [st for _, st in statuses]
    if "truncated" in per_file:
        return "truncated"
    noise = _noise_status(raw)
    if noise:
        return noise
    if "no-xml" in per_file:
        return "no-xml"
    return "empty"


def _try_exec_out_tty() -> tuple[dict, str]:
    proc = devhost.run("adb exec-out uiautomator dump /dev/tty", 90, text=False)
    out = _decode(getattr(proc, "stdout", ""))
    err = _decode(getattr(proc, "stderr", ""))
    xml, status = ui_xml.extract_xml(out)
    if status != "ok":
        status = _noise_status(out + "\n" + err) or status
    combined = out if not err else (out + "\n" + err)
    return _reading("exec-out-tty", combined, status, paths=["/dev/tty"]), xml


def _try_file_cat(compressed: bool) -> tuple[dict, str]:
    """落地文件读法：先按 ROM 默认落点 dump，再按显式路径 dump；读回哪个候选有树就用哪个。

    路径以前写死 `/sdcard/ui.xml`（=dump 未必写的地方），devbox 上就出现过「dump 写了文件、
    读法去 cat 另一个路径」的错位。候选来自 dump 自己报的 `dumped to:` 行 + AOSP 默认
    `/sdcard/window_dump.xml` + 历史路径。
    """
    name = "compressed" if compressed else "file-cat"
    legacy = _LEGACY_PATHS[compressed]
    attempts: list[tuple[list[str], str, list[tuple[str, str]]]] = []
    for path in ("", legacy):  # 先 ROM 默认落点，再显式路径
        # 先删：失败/上一屏的 dump 会把旧 XML 留在盘上，直接 cat 会读到另一屏（device_ui 记过的坑）。
        _shell("adb shell rm -f " + " ".join(_dedupe([DUMP_DEFAULT, legacy])))
        raw = _dump_raw(compressed, path)
        cands = _dedupe(_DUMPED_TO_RE.findall(raw) + ([path] if path else [])
                        + [DUMP_DEFAULT, legacy])
        statuses: list[tuple[str, str]] = []
        for p in cands:
            out = _exec_out(f"adb exec-out cat {p}")
            xml, st = ui_xml.extract_xml(out)
            statuses.append((p, st))
            if st == "ok":
                merged = (raw + "\n" + out) if raw else out
                return _reading(name, merged, "ok",
                                paths=[q for q, _ in statuses]), xml
        attempts.append((cands, raw, statuses))
    raw_all = "\n".join(r for _, r, _ in attempts if r).strip()
    all_statuses = [s for _, _, ss in attempts for s in ss]
    status = _classify_file_failure(raw_all, all_statuses)
    file_note = "; ".join(f"{p}={st}" for p, st in all_statuses)
    snippet = f"{raw_all} {file_note}".strip() if raw_all else file_note
    paths_tried = _dedupe(p for _, _, ss in attempts for p, _ in ss)
    return _reading(name, snippet, status, paths=paths_tried), ""


_STRATEGIES = (
    ("exec-out-tty", _try_exec_out_tty),
    ("file-cat", lambda: _try_file_cat(False)),
    ("compressed", lambda: _try_file_cat(True)),
)


def read(retries: int = 2, pause: float = 0.8) -> DumpResult:
    """依次用每种读法试，返回**第一种**解析出完整树的读数；全失败也不抛。

    重试 `retries` 轮（上限 `RETRY_LIMIT`）：Compose 界面在动画 / IME 上滑时 `uiautomator` 会答
    「could not get idle state」，devbox 还会在文件有效的同时答「null root node」；一次失败不等于
    控件不在屏幕。上一次读数全是这两类噪音时，等待翻倍再试（稳定等待），但轮数是**有界的**。
    """
    attempts = min(max(1, retries), RETRY_LIMIT)
    readings: list[dict] = []
    for attempt in range(attempts):
        for name, fn in _STRATEGIES:
            try:
                reading, xml = fn()
            except Exception as exc:  # noqa: BLE001 —— 传输层异常也要进读数，不能吞
                reading = _reading(name, "", "transport-error", f"{type(exc).__name__}: {exc}")
                xml = ""
            readings.append(reading)
            nodes = ui_xml.parse_nodes(xml) if reading["status"] == "ok" else []
            if reading["status"] == "ok" and not nodes:
                reading["parse_error"] = reading.get("parse_error") or "well-formed but 0 nodes"
            if nodes:
                return DumpResult(name, xml, nodes, readings, attempt + 1)
        if attempt + 1 < attempts:
            noisy = any(r["status"] in ("no-idle-state", "null-root")
                        for r in readings[-len(_STRATEGIES):])
            time.sleep(pause * (2 if noisy else 1))
    return DumpResult("", "", [], readings, attempts)


def read_or_fail(retries: int = 2, pause: float = 0.8) -> DumpResult:
    """同 `read()`，但读不出可用树时抛 `DumpUnavailable`（点名每种读法）。"""
    res = read(retries, pause)
    if not res.ok():
        raise res.failure()
    return res


def read_nodes(retries: int = 2, pause: float = 0.8) -> list[dict]:
    """给旧调用点的兼容入口：读不出返回 []（但 `explain_last()` 能说清为什么）。"""
    res = read(retries, pause)
    _LAST.clear()
    _LAST.append(res)
    return res.nodes


_LAST: list[DumpResult] = []


def explain_last() -> str:
    """最近一次 `read_nodes()`/`read()` 的读数摘要（读不出时门禁据此点名原因）。"""
    if not _LAST:
        return "no dump read yet"
    return _LAST[-1].explain()


def report_last() -> str:
    """最近一次读取失败的完整报告（每种读法的原始输出片段），成功了给一行读数。"""
    if not _LAST:
        return "no dump read yet"
    res = _LAST[-1]
    return res.explain() if res.ok() else res.failure().report()
