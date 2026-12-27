#!/usr/bin/env python3
"""判据过时分流（M-1335）：门禁找不到预期 UI 节点时，区分「产品坏」与「判据过时」。

为什么有它：设备门禁大量按界面文案找节点（device_nav 的 TABS、device_list 的 Settings、
device_adaptive 的 New conversation…）。删功能/改文案的那一次没同一批改夹具，判据就**恒红**，
而红色读数长得和产品回归一模一样——release_gate_is_smoke 只判「冒烟集每道 passed」，
没人能分辨「产品坏」还是「判据过时」，发版被误报挡死（2026-11-01 R6 后一次扫描 20+ 道假红，
AGENTS §1 铁律 6 同一根因的运行时版本）。

分流口径（能红能绿自证，判据不放宽）：
  * 锚点文案（同一控件的多语言候选句算一组）里**至少一句**还在当前 app UI 源
    （tools/gate_fixture_map.resource_literals：客户端 Kotlin 字面量 + strings.xml）
    → 屏幕却找不到 → **产品红**，照旧 FAIL；
  * 整组候选句都已不在当前 app 源 → 功能已删/改名，判据本身过时 → **前置不成立**，
    按 runner 既有 SKIP(77) 口径交回（device_first_run M-1336 / M-471 同口径），
    并点名「哪道判据、哪句文案、请同步删/改」——不得计入产品 red 证据；
  * 失败断言有一句文案仍在 app 源却找不到节点 → 整道仍按红（一条真回归不被过时邻居洗掉）。

用法（门禁侧）：check/断言失败处把候选文案组交给 `finalize`，收尾退出码由它给：

    import ui_staleness
    ...
    return ui_staleness.finalize("device_nav", results, failed_groups)   # 0 | 1 | 77

用法（runner/排查侧）：
    python3 gw/tests/ui_staleness.py --gate gw/tests/device_nav.py   # 该门禁锚点是否已全消失
    python3 gw/tests/ui_staleness.py --selftest                      # 分流逻辑夹具自证
"""
from __future__ import annotations

import sys
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent  # gw/tests/../.. = 被测树仓根，不硬编码主仓 checkout
sys.path.insert(0, str(ROOT / "tools"))
import gate_fixture_map as gfm  # noqa: E402  文案集合与命中判定共用同一份实现


@lru_cache(maxsize=1)
def app_literals() -> frozenset[str]:
    """当前 app UI 文案集合（与 gate_fixture_map 依赖表同一真源、同一口径）。"""
    return frozenset(gfm.resource_literals())


def label_present(label: str) -> bool:
    """这句定位文案是否仍在当前 app UI 源里 —— 直接复用 gate_fixture_map.strict_hit，
    口径只此一份（运行时分流与冒烟集静态读数问同一张表，迟早不分叉）。"""
    return gfm.strict_hit(label, set(app_literals()))


def group_gone(labels) -> bool:
    """True ⟺ 这组候选文案（同一控件的多语言/新旧叫法）**每一句**都已不在当前 app 源。

    只有整组消失才可能是「改名/删功能」；剩一句还在而屏幕没有，就是产品没渲染出来——真回归。
    """
    return bool(labels) and all(not label_present(str(l)) for l in labels)


def report_stale(gate: str, gone_groups) -> None:
    lines = []
    for grp in gone_groups:
        lines.append(" / ".join(str(x) for x in grp))
    print(f"SKIP  {gate}: 判据疑似过时 — 以下定位文案在当前 app UI 源里都已找不到："
          f"{'；'.join(lines)}", flush=True)
    print(f"      （功能可能已删/改名，判据需同步更新：删/改引用这些文案的断言；"
          f"按 SKIP(77) 前置不成立口径交回，不计产品 red 证据）", flush=True)


def finalize(gate: str, results, failed_groups) -> int:
    """收尾退出码分流：0 全过；77 失败全部可归因于「定位文案整组已从 app 消失」；否则 1。

    failed_groups：每条**失败**断言的候选文案组（tuple/list[str]）。None 表示该失败没有
    登记的锚点（不可归因）——按不放宽口径整道仍判红。
    """
    if all(results):
        return 0
    if not failed_groups or any(g is None for g in failed_groups):
        return 1
    gone = [g for g in failed_groups if group_gone(g)]
    if len(gone) == len(failed_groups):
        report_stale(gate, gone)
        return 77
    return 1


def gate_file_gone(path: Path) -> tuple[bool, list[str]]:
    """runner 兜底（M-1335「同类一次清干净」）：整道门禁的 UI 锚点是否**全部**已从 app 源消失。

    判据保守：文件里所有 looks_like_ui 的锚点都找不到对应 app 文案，才可能整道过时
    （它已不可能因产品而红——屏幕上永远等不到那些文案）。只要还有一句锚点在 app 源里，
    这道就有能力抓真回归，FAIL 必须照红。返回 (整道过时?, 消失的锚点)。
    """
    lits = {l for l in gfm.literals_in(path) if gfm.looks_like_ui(l)}
    if not lits:
        return False, []
    gone = sorted(l for l in lits if not label_present(l))
    return len(gone) == len(lits), gone


def _selftest() -> int:
    """分流逻辑自证：造一个临时 app 源 + 门禁锚点，验证「能红能绿能 SKIP」三态。

    app_literals 走真实 app 树不便造反例，这里直接测 group_gone/finalize 的判定核：
    用 app 源里**确定存在**的真实文案（如 New conversation）与**确定不存在**的假文案。
    """
    real = "New conversation"      # 客户端里活着的 UI 文案（device_adaptive 的锚点）
    fake = "Zyzzle Qwerty Panel"   # 任何 app 源里都没有的串
    assert label_present(real), "夹具失效：app 源里应能找到 New conversation"
    assert not label_present(fake), "夹具失效：假文案不应命中 app 源"

    rc = finalize("t_gate", [True, False], [("Zyzzle Qwerty Panel", "组字面面板")])
    assert rc == 77, f"整组文案已消失应 SKIP(77)，得 {rc}"
    rc = finalize("t_gate", [True, False], [(real, "新建会话")])
    assert rc == 1, f"文案还在 app 源而屏幕没有 = 产品红，应判 1，得 {rc}"
    rc = finalize("t_gate", [True, False], [(fake, "甲"), (real, "乙")])
    assert rc == 1, f"失败里只要有一条文案仍在 app 源就不得洗红（不放宽），得 {rc}"
    rc = finalize("t_gate", [True, False], [None])
    assert rc == 1, f"无锚点可归因的失败必须照红，得 {rc}"
    rc = finalize("t_gate", [True, True], [])
    assert rc == 0, f"全过应 0，得 {rc}"
    stale, gone = gate_file_gone(Path(__file__))
    assert not stale or gone, "本文件自身锚点判定自洽"
    print("PASS  ui_staleness selftest：三态分流（产品红 / 判据过时 SKIP(77) / 全过绿）均按口径")
    return 0


def main(argv: list[str]) -> int:
    if "--selftest" in argv:
        return _selftest()
    if "--gate" in argv:
        i = argv.index("--gate")
        if i + 1 >= len(argv):
            print("用法: --gate <gw/tests/xx.py>")
            return 2
        p = Path(argv[i + 1])
        if not p.is_absolute():
            p = ROOT / argv[i + 1]
        if not p.is_file():
            print(f"gate file 未找到: {p}")
            return 2
        stale, gone = gate_file_gone(p)
        if stale:
            report_stale(p.name, [gone])
            return 77
        print(f"PASS  {p.name}: 定位文案仍在当前 app UI 源（FAIL 时按产品红计）"
              f"（锚点={len(gfm.literals_in(p))}）")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
