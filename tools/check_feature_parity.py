#!/usr/bin/env python3
"""多端特性对齐门禁：读 docs/FEATURES.tsv，逐行核对 Android / macOS 两端的代码锚点，
并对声明的行核对 macOS 侧**行为测试锚点**与两端**行为/状态锚点**。

为什么要有它：owner 2026-11-11 定「docs/FEATURES.tsv 是唯一真源；新特性落地时 android/mac
两列必须都有代码锚点，或有 owner 签的 waiver（理由 + 日期）」。两端谁落了谁没落，只能靠
代码锚点核对 —— 口头自律每次都漏（见 M-0）。

为什么还要测试锚点（M5-2）：0.7.93 mac 小程序只有浮窗、没有整页（`MiniAppSessionModel.Mode.full`
无渲染者），但本门禁判绿 —— 因为 mac 锚点只核「这个符号存在」。符号一直在，行为一直缺。
所以带 `mac_test_anchor` 的行，除代码符号外还要核**测试符号在测试目录里真实存在**：
测试锚点缺失、指向非测试目录、文件不存在、或符号找不到 → FAIL（不许静默跳过）。

为什么还要两端行为锚点（W-300）：只核「特性符号存在」会漏掉**同一特性两端行为不一致**。
实例：mac `Updater.check()` 失败时只写 `lastError`、不切 phase，UI 渲染成「已是最新」，
而 Android 同场景落 `FAILED` 态带文案 —— 两端 `Updater`/`AppUpdate` 锚点都在，门禁全绿。
所以 `behavior_anchor` 列要求**两端各给一个行为/状态符号**（语义要能对上，例如 Android 的
`Status` 态机 ↔ mac 的 `Phase` 态机），任一端缺失/符号找不到即 FAIL。两端语义确实不同
（不是漏做）的行写成 owner 签的 waiver，不许编造一个假锚点。

为什么还要 Android 侧行为测试锚点（A-367）：`mac_test_anchor` 只钉 mac 半边。markdown 的
事故是**两端**都有的（缺构件退化成普通段落），只核 mac 测试会漏掉 Android 侧同样的洞。
`android_test_anchor` 列与 `mac_test_anchor` 同格式（`文件:测试符号`，可逗号/分号分隔多
条），只对登记在 `ANDROID_TEST_ANCHOR_REQUIRED` 的特性强制；列不存在的老表不核（向后兼容）。

锚点写法：`文件:符号名`，符号名必须是文件里真实存在的标识符（删掉符号这一行就变红），
不许写行号（会漂）。`mac_test_anchor` / `android_test_anchor` 可写多条，用逗号/分号分隔
（多条都要存在）。`behavior_anchor` 一格写两端，格式
`android=<文件>:<符号>;mac=<文件>:<符号>`，两端都要有。waiver 非空时必须写成
`理由 | YYYY-MM-DD`，缺任一项即判红。

用法：
    python3 tools/check_feature_parity.py                    # 默认本仓
    python3 tools/check_feature_parity.py --root <仓根> --features docs/FEATURES.tsv
退出码：fails=0 → 0；有缺口 → 1；表读不到 → 4。
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

DEFAULT_ROOT = Path(__file__).resolve().parent.parent
WAIVER_RE = re.compile(r"^(?P<reason>.+?)\s*\|\s*(?P<date>\d{4}-\d{2}-\d{2})$")
# 测试锚点必须落在测试目录里（路径含 `Tests/` 或 `tests/` 段），否则「行为可断言」无从谈起。
TEST_PATH_RE = re.compile(r"(^|/)[Tt]ests?/")
# 这些特性必须带 `mac_test_anchor`（行为/状态测试判据：缺则 FAIL）。名单只收**真出过
# 「符号在、行为缺」事故**的特性，不是给所有特性加负担：
#   - miniapp_multi_session（M5-2：0.7.93 mac 整页分支无渲染者，符号 `MiniAppFloat` 一直在）；
#   - app_update（M-380：更新检查失败静默成「已是最新」，`Updater`/`Phase` 一直在）；
#   - markdown（M-384：mac markdown 覆盖不全 —— 任务列表/图片/裸 URL 都退化成普通段落，
#     `MdBlock` 符号一直在、behavior_anchor 也绿，所以必须再绑一条**构件夹具行为测试**
#     锚点：删/改 `testMarkdownConstructFixture` 即 FAIL）。
# 注意：`behavior_anchor`（两端状态符号）只核**符号存在**，救不了这一类 —— 撤掉 M-380 的
# `setPhase(.failed, …)` 后 `Phase` 仍在、门禁照绿。所以这些必须再绑一条**真正的行为测试**
# 锚点：删测试或改名即 FAIL，行为回归进不了门。
TEST_ANCHOR_REQUIRED = frozenset({"miniapp_multi_session", "app_update", "markdown"})
# Android 侧行为测试锚点（A-367）：`mac_test_anchor` 只钉 mac 半边，markdown 的洞两端都有，
# Android 侧要用同一份构件夹具的测试锚点对上。只对登记在此的特性强制；列不存在的老表不核
# （向后兼容，同 behavior_anchor 的处理）。
ANDROID_TEST_ANCHOR_REQUIRED = frozenset({"markdown"})
# `behavior_anchor` 一格写两端，固定这两侧；两侧都必须给（除非整行有合法 waiver）。
BEHAVIOR_SIDES = ("android", "mac")


def parse_anchor(cell: str) -> tuple[str, str] | None:
    """把 `文件:符号名` 拆成 (路径, 符号)；格式不对返回 None。"""
    if ":" not in cell:
        return None
    path, _, sym = cell.partition(":")
    path, sym = path.strip(), sym.strip()
    if not path or not sym:
        return None
    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", sym) is None:
        return None
    return path, sym


def split_anchors(cell: str) -> list[str]:
    """测试锚点一格可写多条（逗号/分号分隔）。"""
    return [p.strip() for p in re.split(r"[,;]", cell) if p.strip()]


def is_test_path(path: str) -> bool:
    return TEST_PATH_RE.search(path) is not None


def symbol_present(root: Path, path: str, sym: str) -> bool:
    try:
        text = (root / path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return re.search(r"\b" + re.escape(sym) + r"\b", text) is not None


def check_side(root: Path, cell: str, label: str) -> tuple[bool, str]:
    """返回 (该侧是否缺，原因)。双侧都不缺时原因为空。"""
    if not cell:
        return True, f"缺 {label}"
    parsed = parse_anchor(cell)
    if parsed is None:
        return True, f"{label} 锚点格式不合法（要写 `文件:符号名`）：{cell}"
    path, sym = parsed
    if not (root / path).exists():
        return True, f"{label} 锚点文件不存在：{path}"
    if not symbol_present(root, path, sym):
        return True, f"{label} 锚点符号找不到：{path}:{sym}"
    return False, ""


def check_test_anchor(root: Path, cell: str, side: str = "mac") -> tuple[bool, str]:
    """核某一端的**行为测试锚点**：每条都必须落在测试目录、文件存在、符号存在。
    返回 (是否缺/坏, 原因)。格非空但全坏时原因为具体坏法。"""
    bad: list[str] = []
    for raw in split_anchors(cell):
        parsed = parse_anchor(raw)
        if parsed is None:
            bad.append(f"{side} 测试锚点格式不合法（要写 `文件:测试符号`）：{raw}")
            continue
        path, sym = parsed
        if not is_test_path(path):
            bad.append(f"{side} 测试锚点不在测试目录：{path}")
        elif not (root / path).exists():
            bad.append(f"{side} 测试锚点文件不存在：{path}")
        elif not symbol_present(root, path, sym):
            bad.append(f"{side} 测试锚点符号找不到：{path}:{sym}")
    if bad:
        return True, "; ".join(bad)
    return False, ""


def parse_behavior_cell(cell: str) -> tuple[dict[str, tuple[str, str]] | None, str]:
    """把 `android=<文件>:<符号>;mac=<文件>:<符号>` 拆成 {侧: (路径, 符号)}。

    返回 (解析结果, 错误原因)；解析结果 None 时错误原因非空。侧别只认 android/mac，
    重复侧别、缺 `=`、锚点格式不对都算错。
    """
    parsed: dict[str, tuple[str, str]] = {}
    parts = split_anchors(cell)
    if not parts:
        return None, "缺 behavior 锚点"
    for raw in parts:
        if "=" not in raw:
            return None, f"behavior 锚点格式不合法（要写 `android=<文件>:<符号>;mac=<文件>:<符号>`）：{raw}"
        side, _, anchor = raw.partition("=")
        side = side.strip().lower()
        if side not in BEHAVIOR_SIDES:
            return None, f"behavior 锚点侧别只认 {'/'.join(BEHAVIOR_SIDES)}：{raw}"
        if side in parsed:
            return None, f"behavior 锚点重复了侧别 {side}：{raw}"
        a = parse_anchor(anchor.strip())
        if a is None:
            return None, f"behavior 锚点格式不合法（要写 `文件:符号名`）：{raw}"
        parsed[side] = a
    return parsed, ""


def check_behavior_anchor(root: Path, cell: str) -> tuple[bool, str]:
    """核两端行为/状态锚点：两端都要给，且每条文件存在、符号存在。
    返回 (是否缺/坏, 原因)。"""
    parsed, err = parse_behavior_cell(cell)
    if parsed is None:
        return True, err
    absent = [s for s in BEHAVIOR_SIDES if s not in parsed]
    if absent:
        return True, f"behavior 锚点缺 {'/'.join(absent)} 端（两端都要给）"
    bad: list[str] = []
    for side in BEHAVIOR_SIDES:
        path, sym = parsed[side]
        if not (root / path).exists():
            bad.append(f"{side} behavior 锚点文件不存在：{path}")
        elif not symbol_present(root, path, sym):
            bad.append(f"{side} behavior 锚点符号找不到：{path}:{sym}")
    if bad:
        return True, "; ".join(bad)
    return False, ""


def valid_waiver(cell: str) -> bool:
    m = WAIVER_RE.match(cell.strip())
    return bool(m and m.group("reason").strip())


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="多端特性对齐门禁")
    ap.add_argument("--root", default=str(DEFAULT_ROOT), help="产品仓根（默认脚本所在仓）")
    ap.add_argument("--features", default="docs/FEATURES.tsv", help="特性登记表路径")
    args = ap.parse_args(argv)

    root = Path(args.root).resolve()
    features = Path(args.features)
    if not features.is_absolute():
        features = root / features

    try:
        lines = features.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        print(f"读不到特性登记表：{features}（{exc}）", file=sys.stderr)
        return 4

    rows = [ln.split("\t") for ln in lines if ln.strip() and not ln.lstrip().startswith("#")]
    if not rows:
        print(f"特性登记表是空的：{features}", file=sys.stderr)
        return 4

    header = [c.strip() for c in rows[0]]
    if header[:3] == ["feature", "android_anchor", "mac_anchor"]:
        cols = {name: i for i, name in enumerate(header)}
        rows = rows[1:]
    else:
        # 兼容无表头的老表：按传统列序读，测试锚点列不存在 → 视为全缺。
        cols = {"feature": 0, "android_anchor": 1, "mac_anchor": 2, "waiver": 3}

    def cell(cells: list[str], name: str) -> str:
        i = cols.get(name, -1)
        return cells[i].strip() if 0 <= i < len(cells) else ""

    fails = 0
    for cells in rows:
        feature = cell(cells, "feature")
        android = cell(cells, "android_anchor")
        mac = cell(cells, "mac_anchor")
        waiver = cell(cells, "waiver")
        mac_test = cell(cells, "mac_test_anchor")
        android_test = cell(cells, "android_test_anchor")
        behavior = cell(cells, "behavior_anchor")
        # 行为锚点列在表头里才核（老表/无该列的合成夹具 → 视为不适用，保持向后兼容）。
        has_behavior_col = "behavior_anchor" in cols
        # 同上：android 测试锚点列在表头里才核。
        has_android_test_col = "android_test_anchor" in cols

        if waiver and not valid_waiver(waiver):
            fails += 1
            print(f"FAIL  {feature} — waiver 不合法（要写 `理由 | YYYY-MM-DD`）：{waiver}")
            continue

        a_missing, a_why = check_side(root, android, "android")
        m_missing, m_why = check_side(root, mac, "mac")

        if mac_test:
            t_missing, t_why = check_test_anchor(root, mac_test, "mac")
        elif feature in TEST_ANCHOR_REQUIRED:
            t_missing, t_why = True, "缺 mac 测试锚点"
        else:
            t_missing, t_why = False, ""

        if has_android_test_col and android_test:
            at_missing, at_why = check_test_anchor(root, android_test, "android")
        elif has_android_test_col and feature in ANDROID_TEST_ANCHOR_REQUIRED:
            at_missing, at_why = True, "缺 android 测试锚点"
        else:
            at_missing, at_why = False, ""

        if has_behavior_col:
            b_missing, b_why = check_behavior_anchor(root, behavior)
        else:
            b_missing, b_why = False, ""

        if (a_missing or m_missing or t_missing or at_missing or b_missing) and not waiver:
            fails += 1
            reasons = "; ".join(w for w in (a_why, m_why, t_why, at_why, b_why) if w)
            print(f"FAIL  {feature} — {reasons}")
        else:
            note = "" if not waiver else f" [waiver: {waiver}]"
            test_note = f" test={mac_test or '—'}" if mac_test else ""
            android_test_note = f" android_test={android_test or '—'}" if has_android_test_col else ""
            behavior_note = f" behavior={behavior or '—'}" if has_behavior_col else ""
            print(f"PASS  {feature} — android={android or '—'} mac={mac or '—'}"
                  f"{test_note}{android_test_note}{behavior_note}{note}")

    print(f"fails={fails}")
    return 0 if fails == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
