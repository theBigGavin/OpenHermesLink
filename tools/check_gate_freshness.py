#!/usr/bin/env python3
"""发版前置：**当前迭代**必须有一次完整、全绿的 device 门禁扫描。

为什么要按"迭代"判，而不是按"天数"（2026-11-01 改）：
  * 旧判据是"最近一次完整扫描距今 ≤ 3 天且全绿"，于是**每发一个版本都要重跑 81 道设备门禁**
    （45–90 分钟），一个下午的视觉微调被反复烧在门禁上；
  * 但它要防的事（0.7.19–0.7.24 五版没跑过全套就发了）本质是"一个迭代内一次都没跑"，
    不是"上一个版本之后又过了一天"；
  * 所以改成：迭代是判据的单位。`.hermes-gate-iteration` 里写当前迭代 id（`tools/gate_iteration.sh new`
    在开工时换一次），扫描结果按这个 id 落进 `gate_results.jsonl`；同一迭代内的多次发版复用同一次全套读数。
  * **换迭代不跑全套 = 发不出去**，这正是要守的那条线。

判据其余部分仍由现场推导：
  * 期望门禁数 = `gw/tests` 下 `device_*.py` + `*_test.py`（与 run_device_gates.sh 同口径）；
  * "完整扫描" = 同一 sweep id 下写入 >= 90% 期望门禁数的行；
  * 该次扫描里有任何 ok=false（SKIP 记 ok=true，不算红）→ 红。

兼容：没有 `.hermes-gate-iteration` 的仓库（或 `GATE_POLICY=days`）退回旧的"3 天内且全绿"判据。

M-917 起在发版路径里的定位（与治理仓 M-863 同口径）：本判据在**发版入口**处**只作参考读数**，
不再当发版门禁 —— 发版链 4/5（ops/release_now.sh）与产品发版入口（app/tools/release.sh）的真闸
是治理仓的 `ops/checks/full_sweep_accounted.sh`（"本迭代有完整扫读数 + 未过期 + 红全部已登记处置"，
**不要求全绿**）。本脚本仍保留原判据与退出码（release_readiness.sh 等按"完整全绿"口径复用），
只是发版入口不再拿它的 rc 当闸（旧的"必须全绿"口径会把发版恒红，正是 M-863 要清的病）。

owner 署名豁免（同族写法照抄 tools/check_version_parity.py 读 docs/VERSION-PARITY-WAIVER.tsv）：
owner 拍板"逐条列红 + 他署名豁免"时，凭一份署名裁决记录放行本门禁，不再把发版卡死。豁免表
表头 `reason/owner/date/until`，路径由环境变量 `HERMESLINK_GATE_FRESHNESS_WAIVER` 覆盖，缺省
`docs/GATE-FRESHNESS-WAIVER.tsv`（放治理仓就不会弄脏产品树 —— 产品树一脏 app/tools/release.sh
的脏树检查就 exit 6，且 tag 会指错提交）。fail-closed：文件不存在 / 空表 / 表头不对 / 缺任一项 /
date 非法或未来 / until 非法或已过期 → 一律当没豁免、照原逻辑判红并打原因；合法命中则打印
`== 门禁新鲜度：owner 署名豁免（owner=…，date→until）→ 放行` 后 return 0。

用法：
  python3 tools/check_gate_freshness.py
  GATE_POLICY=days MAX_AGE_DAYS=7 python3 tools/check_gate_freshness.py
  HERMESLINK_GATE_FRESHNESS_WAIVER=/path/to/waiver.tsv python3 tools/check_gate_freshness.py

退出码：0 绿（可以发版）/ 1 红（拒绝发版）/ 2 读数文件不存在。
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
TESTS = ROOT / "gw" / "tests"
RESULTS = TESTS / "gate_results.jsonl"
ITERATION_FILE = ROOT / ".hermes-gate-iteration"
MAX_AGE_DAYS = float(os.environ.get("MAX_AGE_DAYS", "3"))
FULL_RATIO = 0.9
WAIVER_HEADER = ["reason", "owner", "date", "until"]


DEFAULT_WAIVER = "docs/GATE-FRESHNESS-WAIVER.tsv"


def waiver_path(default: str = DEFAULT_WAIVER) -> pathlib.Path:
    """豁免表路径：`HERMESLINK_GATE_FRESHNESS_WAIVER` 覆盖 `--waiver`，缺省 `docs/GATE-FRESHNESS-WAIVER.tsv`。

    为什么可覆盖：豁免是 owner 的裁决记录，放治理仓就不会弄脏产品树 —— 产品树一脏
    `app/tools/release.sh` 的脏树检查就 exit 6，且 tag 会指错提交。
    """
    p = os.environ.get("HERMESLINK_GATE_FRESHNESS_WAIVER") or default
    path = pathlib.Path(p)
    return path if path.is_absolute() else ROOT / path


def _as_date(s: str) -> dt.date | None:
    try:
        return dt.datetime.strptime(s, "%Y-%m-%d").date()
    except ValueError:
        return None


def load_waiver(default: str = DEFAULT_WAIVER) -> tuple[dict | None, list[str]]:
    """读 owner 署名豁免表。返回 (合法豁免 或 None, 备注/拒绝原因列表)。

    fail-closed（缺 = 没豁免，不是故障；越界 = 拒）：文件不存在 / 空表 / 表头不对 /
    缺任一项 / date 非法或未来 / until 非法或已过期 → `(None, 原因)`，调用方照原逻辑判红。
    任一数据行不合法即判整表不可用（不给"坏行后面还有好行"留口子）。
    """
    path = waiver_path(default)
    if not path.exists():
        return None, []
    try:
        lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    except OSError as exc:
        return None, [f"豁免表读不到（{exc}）：按无豁免处理（{path}）"]
    if len(lines) < 2:
        return None, [f"豁免表为空表：按无豁免处理（{path}）"]
    if lines[0].split("\t") != WAIVER_HEADER:
        return None, [f"豁免表表头不合法：按无豁免处理（{path}，应为 {'/'.join(WAIVER_HEADER)}）"]
    today = dt.date.today()
    waiver: dict | None = None
    for lineno, line in enumerate(lines[1:], start=2):
        reason, owner, date, until = (c.strip() for c in (line.split("\t") + ["", "", "", ""])[:4])
        if not (reason and owner and date and until):
            return None, [f"豁免表第 {lineno} 行缺 reason/owner/date/until 任一项：按无豁免判红"]
        d, u = _as_date(date), _as_date(until)
        if d is None or d > today:
            return None, [f"豁免表第 {lineno} 行 date 非法或未来：{date!r}：按无豁免判红"]
        if u is None or u < today:
            return None, [f"豁免表第 {lineno} 行 until 非法或已过期：{until!r}：按无豁免判红"]
        if waiver is None:
            waiver = {"reason": reason, "owner": owner, "date": date, "until": until}
    if waiver is None:
        return None, [f"豁免表没有数据行：按无豁免处理（{path}）"]
    return waiver, []


def expected_gates() -> int:
    names = {p.name for p in TESTS.glob("device_*.py")} | {p.name for p in TESTS.glob("*_test.py")}
    return len(names)


def load_rows() -> list[dict]:
    rows: list[dict] = []
    if not RESULTS.exists():
        return rows
    for line in RESULTS.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            # 半行（sweep 正在写）不该让发版路径崩，直接跳过。
            continue
    return rows


def current_iteration() -> str:
    if not ITERATION_FILE.exists():
        return ""
    return ITERATION_FILE.read_text(encoding="utf-8").strip().splitlines()[0].strip() if ITERATION_FILE.read_text(encoding="utf-8").strip() else ""


def later_green(name: str, after_at: str, all_rows: list[dict], iteration: str) -> dict | None:
    """同一迭代内、晚于这次扫描的一道重跑读数：用来把"整轮扫描里的红"和"现在还红"分开。

    为什么要这条：判据原先把整轮扫描当唯一证据，于是修好一道门禁也要重跑 96 道（2.5 小时）才转绿
    —— 结果是"新鲜度门"长期红着没人理，等于装饰（实测 2026-11-05：app_socket_supersede_test
    单独重跑绿了，门照样红）。
    """
    cands = [r for r in all_rows
             if r.get("name") == name
             and str(r.get("at") or "") > after_at
             and (not iteration or r.get("iteration") == iteration)
             and (r.get("ok") or r.get("exit") == 77)]
    return max(cands, key=lambda r: str(r.get("at"))) if cands else None


def report(sweep: str, rows: list[dict], label: str,
           all_rows: list[dict] | None = None, iteration: str = "") -> tuple[bool, str]:
    last_at = max(r["at"] for r in rows)
    last_dt = dt.datetime.strptime(last_at, "%Y-%m-%d %H:%M:%S")
    age_days = (dt.datetime.now() - last_dt).total_seconds() / 86400.0
    # exit=77 是门禁自己声明"现在不适合跑我"（runner 打成 SKIP，不计失败），
    # 例如 device_gw_restart 会真重启生产网关。本文件头部写着"SKIP 记 ok=true，不算红"，
    # 但 runner 落盘时 ok = (rc==0 and fails==0)，77 于是成了 ok=false —— 两边不一致，
    # 结果是这道从没跑过的门把"最后一次完整扫描"永久判红（2026-11-04 实测：96 道全绿那一轮
    # 被它带成红 1 道）。以 runner 的语义为准：77 不算红。
    red = sorted({r["name"] for r in rows if not r.get("ok") and r.get("exit") != 77})
    print(f"{label} {sweep}: {len(rows)} 道，最后读数 {last_at}（{age_days:.1f} 天前），红 {len(red)} 道")
    still: list[str] = []
    for name in red:
        fix = later_green(name, last_at, all_rows or rows, iteration)
        if fix:
            print(f"  [已修] {name} —— 该轮之后于 {fix['at']} 重跑通过（sweep {fix.get('sweep')}）")
        else:
            still.append(name)
    if still:
        print(f"  [红] 这些门禁修好之后没有重跑：{', '.join(still)}")
        return False, "red"
    return True, "green"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="门禁新鲜度门禁")
    ap.add_argument("--waiver", default=DEFAULT_WAIVER,
                    help="owner 署名豁免表（环境变量 HERMESLINK_GATE_FRESHNESS_WAIVER 覆盖）")
    args = ap.parse_args(argv)

    waiver, wnotes = load_waiver(args.waiver)
    for n in wnotes:
        print(f"  · {n}")
    if waiver:
        print("== 门禁新鲜度：owner 署名豁免（owner=%s，%s→%s）→ 放行"
              % (waiver["owner"], waiver["date"], waiver["until"]))
        return 0

    want = expected_gates()
    rows = load_rows()
    if not rows:
        print(f"[红] 没有门禁读数：{RESULTS} 不存在或为空")
        return 2
    if want == 0:
        print(f"[红] 在 {TESTS} 里找不到门禁脚本 —— 判据抽样错了，先修这个检查器")
        return 1

    by_sweep: dict[str, list[dict]] = {}
    for r in rows:
        by_sweep.setdefault(r.get("sweep") or "?", []).append(r)
    need = math.ceil(want * FULL_RATIO)
    full = {s: rs for s, rs in by_sweep.items() if len(rs) >= need}

    iteration = current_iteration()
    policy = os.environ.get("GATE_POLICY", "iteration" if iteration else "days")

    if policy == "iteration" and iteration:
        mine = {s: rs for s, rs in full.items()
                if any(r.get("iteration") == iteration for r in rs)}
        if not mine:
            print(f"[红] 迭代 {iteration} 还没有完整扫描（完整扫描 {len(full)} 次，都不属于这个迭代）")
            print("  → cd gw/tests && CHUNK_SIZE=10 ./run_device_gates.sh")
            print("  → 同一迭代内后续发版会复用这一次读数；换迭代用 tools/gate_iteration.sh new")
            return 1
        sweep, srows = max(mine.items(), key=lambda kv: max(r["at"] for r in kv[1]))
        ok, why = report(sweep, srows, f"迭代 {iteration} 的扫描", rows, iteration)
        if not ok:
            print("  → 修好后在同一迭代内重跑：cd gw/tests && CHUNK_SIZE=10 ./run_device_gates.sh")
            return 1
        print("  [绿] 本迭代完整扫描全绿（迭代内发版复用此次读数）")
        return 0

    # 兜底：没有迭代标记（或强制 days 策略）时按旧规则。
    if not full:
        best = max(by_sweep.items(), key=lambda kv: len(kv[1]))
        print(f"[红] 没有一次完整扫描：最大的一次 {best[0]} 只有 {len(best[1])}/{want} 道（要求 >= {need}）")
        return 1
    sweep, srows = max(full.items(), key=lambda kv: max(r["at"] for r in kv[1]))
    ok, why = report(sweep, srows, "最后一次完整扫描", rows, "")
    last_at = max(r["at"] for r in srows)
    age_days = (dt.datetime.now() - dt.datetime.strptime(last_at, "%Y-%m-%d %H:%M:%S")).total_seconds() / 86400.0
    if age_days > MAX_AGE_DAYS:
        print(f"  [红] 读数超过 {MAX_AGE_DAYS:g} 天 —— 先跑一次完整扫描")
        print("  → cd gw/tests && CHUNK_SIZE=10 ./run_device_gates.sh   （约 45 min）")
        return 1
    if not ok:
        print("  → cd gw/tests && CHUNK_SIZE=10 ./run_device_gates.sh")
        return 1
    print("  [绿] 近期完整扫描且全绿")
    return 0


if __name__ == "__main__":
    sys.exit(main())
