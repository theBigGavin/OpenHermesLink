#!/usr/bin/env python3
"""界面夹具依赖表：哪道设备门禁靠哪句界面文案定位。

为什么要它（2026-11-01，一次 81 道扫描里 20+ 道"假红"的复盘）：
R6 把设置改成"列表 + 二级页"之后，**门禁还是按旧布局写**（首屏就是配对表单、设备列表在设置页里），
于是 `device_list 3/18`、`device_nav 2/11`、通知类全红 —— 屏幕上写着"未配置"，看着像产品崩了。
根因不是产品，而是**改界面的那一次没有同一批改夹具**；而"哪些门禁依赖这个界面"当时没有任何地方写着。

用法：
    python3 tools/gate_fixture_map.py            # 打印依赖表 + 可疑的过时字面量
    python3 tools/gate_fixture_map.py --check    # 有可疑项时退出码 1（可接进发版前）

判据：
  * 门禁里出现的、与 `res/values*/strings.xml` 里某条文案**完全相同**的字面量 → 记为"依赖这句文案"；
  * 反过来：门禁里像界面文案（含空格或中文）却**在两端资源里都找不到**的字面量 → 可疑（大概率是改过文案没改夹具）。
    这一类只警告：门禁也大量匹配非 UI 文本（节点名、JSON 字段），一刀切会天天红。
"""
from __future__ import annotations

import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RES = ROOT / "app" / "app" / "src" / "main" / "res"
TESTS = ROOT / "gw" / "tests"

# 门禁里常见、但不是界面文案的字面量（协议字段、节点名、占位符）。
NOT_UI = {
    "default", "syslog", "main", "ada", "null", "true", "false", "ok", "FAIL", "PASS",
    "utf-8", "application/json", "Bearer", "GET", "POST", "DELETE", "PUT",
}


def resource_literals() -> set[str]:
    """界面文案的真源集合：资源文件 **加上** 客户端源码里写死的字面量。

    只查 strings.xml 会误报：配对表单那几句（`Server URL` / `Pairing code`）在
    `SettingsScreen.kt` 里是写死的，资源里没有。
    """
    out: set[str] = set()
    for src in (ROOT / "app" / "app" / "src" / "main" / "java").rglob("*.kt"):
        try:
            out |= {m.group(2) for m in re.finditer(r'(["\'])([^"\'\n]{3,})\1',
                                                   src.read_text(encoding="utf-8", errors="replace"))}
        except OSError:
            continue
    for path in RES.glob("values*/strings.xml"):
        try:
            tree = ET.parse(path)
        except ET.ParseError:
            continue
        for node in tree.getroot():
            text = (node.text or "").strip()
            if not text:
                continue
            # %1$s 这类占位符去掉，方便与门禁里的实际文案对上。
            out.add(re.sub(r"%\d*\$?[sd]", "", text).strip())
    return out


# 只认"按界面文案定位"的调用形式：点按 / 滚动到 / 等文案 / 按标签点输入框。
# 全量字符串字面量里绝大多数是协议字段与断言描述，拿来判断夹具过时只会 81/81 全红。
ANCHOR_CALLS = (
    re.compile(r'ui\(\s*"tap[^"]*"\s*,\s*"([^"]+)"'),
    re.compile(r'ui\(\s*"desc[^"]*"\s*,\s*"([^"]+)"'),
    re.compile(r'scroll_until\(\s*"([^"]+)"'),
    re.compile(r'wait_for_text\(\s*"([^"]+)"'),
    re.compile(r'tap_field_below\(\s*"([^"]+)"'),
    re.compile(r'has\(\s*"([^"]+)"'),
)
# tap_any([...]) 是"试几个标签，点中第一个"的写法（多语言兜底），同样是按界面文案定位。
# 不认它的话 device_nav 这类门禁在依赖表里整个缺席 —— 恰恰是最容易跟着界面一起腐坏的那道。
ANCHOR_LIST_CALLS = (
    re.compile(r'tap_any\(\s*\[([^\]]+)\]', re.S),
)
LIST_ITEM = re.compile(r'"([^"]+)"')


def literals_in(path: Path) -> set[str]:
    """门禁用来定位界面的文案（不是它引用过的所有字符串）。"""
    src = path.read_text(encoding="utf-8", errors="replace")
    out: set[str] = set()
    for rx in ANCHOR_CALLS:
        out |= {m.group(1).strip() for m in rx.finditer(src)}
    for rx in ANCHOR_LIST_CALLS:
        for m in rx.finditer(src):
            out |= {i.strip() for i in LIST_ITEM.findall(m.group(1))}
    return {t for t in out if len(t) >= 3}


def looks_like_ui(text: str) -> bool:
    if text in NOT_UI or "/" in text or "=" in text or text.startswith("http"):
        return False
    has_cjk = any("\u4e00" <= ch <= "\u9fff" for ch in text)
    has_space = " " in text
    return has_cjk or has_space


def known_hit(anchor: str, known_raw: set[str]) -> bool:
    """精确相等，或任一方是另一方的子串（界面文案带后缀/占位符是常态）。

    M-1335 起提为模块函数：`gw/tests/ui_staleness.py`（门禁运行时的「判据过时 vs 产品红」
    分流）复用同一判定，文案集合口径只此一份——两处各写一份迟早分叉（同「口径只此一份」铁律）。
    """
    if anchor in known_raw:
        return True
    return any(anchor in lit or lit in anchor for lit in known_raw if len(lit) >= 3)


def strict_hit(anchor: str, known_raw: set[str]) -> bool:
    """「这句定位文案是否仍是当前 app 的界面文案」——过时分流侧的收紧版（M-1335）。

    与 known_hit 的区别只在反向子串方向：依赖表拿宽松版最多「多一条映射」，误命中无害；
    分流拿它会把过时判据读成在位（实测洞：app 字面量里的 `raw` 命中 "Quimba Drawer Header"），
    等于漏判过时——正是本单要治的病。反向只认 ≥8 字符的长句（带后缀/占位符的 app 文案），
    短片段不算命中。ui_staleness 与 smoke_set_check 共用这一份，口径不各写各的。
    """
    if anchor in known_raw:
        return True
    if any(anchor in lit for lit in known_raw):
        return True
    return any(lit in anchor for lit in known_raw if len(lit) >= 8)


def smoke_set_check(path: Path, known_raw: set[str]) -> int:
    """冒烟集（发版门禁）的**静态**过时读数（M-1335 标题口径「一道判据」）：

    对冒烟集 tsv 里每道门禁，提取它按界面文案定位的锚点（literals_in + looks_like_ui，
    与依赖表同一口径），逐句对照当前 app 文案集合（resource_literals）：
      * 锚点**全部**已不在当前 app 源 → 「判据疑似过时」点名（功能删/改名后这道冒烟门禁
        恒红却没人能分辨；release_gate_is_smoke 据此该报过时、不得计入产品 red 证据）；
      * 还有锚点在 app 源里 → 正常判（真回归照红，判据不放宽）；部分消失只警告不判红
        （门禁也匹配协议字段之外的旧文案，一刀切会天天红，与依赖表的「只警告」口径一致）。

    exit：有过时 → 1；没有 → 0。tsv 列：判据名 \\t 覆盖什么 \\t 目标秒数（`#` 行为注释）。
    """
    rows = [l for l in path.read_text(encoding="utf-8").splitlines()
            if l.strip() and not l.lstrip().startswith("#")]
    gate_names = [r.split("\t")[0].strip() for r in rows if r.split("\t")[0].strip()]
    stale: list[tuple[str, list[str]]] = []
    partial: list[tuple[str, list[str]]] = []
    ok = 0
    missing = []
    for name in gate_names:
        f = TESTS / name
        if not f.is_file():
            missing.append(name)
            continue
        ui_lits = {l for l in literals_in(f) if looks_like_ui(l)}
        if not ui_lits:
            ok += 1
            continue
        gone = sorted(l for l in ui_lits if not strict_hit(l, known_raw))
        if len(gone) == len(ui_lits):
            stale.append((name, gone))
        elif gone:
            partial.append((name, gone))
        else:
            ok += 1
    print(f"== 冒烟集 UI 文案过时读数（{path}） ==")
    for name, gone in stale:
        print(f"  STALE  {name} — 全部 {len(gone)} 句定位文案都已不在当前 app 源："
              f"{'；'.join(gone[:6])}{' …' if len(gone) > 6 else ''}"
              "（判据疑似过时：功能已删/改名，请同步删/改本判据；不计产品 red）")
    for name, gone in partial:
        print(f"  warn   {name} — 部分文案不在 app 源（可能残留旧匹配，不判红）：{'; '.join(gone[:4])}")
    for name in missing:
        print(f"  warn   {name} — 冒烟集列了它但 gw/tests 下没有这个文件")
    print(f"reading: 冒烟集 {len(gate_names)} 道 ｜ 判据疑似过时 {len(stale)} ｜ 全文案在位 {ok} "
          f"｜ 部分可疑 {len(partial)} ｜ 缺文件 {len(missing)}")
    return 1 if stale else 0


def main(argv: list[str]) -> int:
    known_raw = resource_literals()
    known = known_raw

    if "--smoke-set" in argv:  # M-1335：冒烟集每道引用的 UI 文案 vs 当前 app 源
        i = argv.index("--smoke-set")
        p: Path | None = None
        if i + 1 < len(argv) and not argv[i + 1].startswith("--"):
            p = Path(argv[i + 1])
        if p is None:
            for cand in (ROOT / "ops" / "docs" / "smoke-set.tsv",
                         ROOT.parent / "hermeslink-infra" / "ops" / "docs" / "smoke-set.tsv",
                         Path.home() / "hermes_space" / "hermeslink-infra" / "ops" / "docs" / "smoke-set.tsv"):
                if cand.is_file():
                    p = cand
                    break
        if p is None or not p.is_file():
            print("smoke-set.tsv 未找到：用 --smoke-set <路径> 指定（读不到冒烟集不判红，rc=2）")
            return 2
        return smoke_set_check(p, known_raw)

    gates = sorted(list(TESTS.glob("device_*.py")) + list(TESTS.glob("*_test.py")))
    mapping: dict[str, list[str]] = {}
    suspects: dict[str, list[str]] = {}
    for gate in gates:
        lits = literals_in(gate)
        used = sorted(l for l in lits if known_hit(l, known_raw))
        if used:
            mapping[gate.name] = used
        stale = sorted(l for l in lits if looks_like_ui(l) and not known_hit(l, known_raw))
        if stale:
            suspects[gate.name] = stale

    print("== 界面夹具依赖表（门禁 → 它依赖的界面文案） ==")
    for gate, used in mapping.items():
        print(f"  {gate}: {'; '.join(used[:6])}{' …' if len(used) > 6 else ''}")
    if suspects:
        print("\n== 可疑：门禁里像界面文案、但两端资源里都没有（先怀疑夹具过时） ==")
        for gate, lits in suspects.items():
            print(f"  {gate}: {'; '.join(lits[:6])}{' …' if len(lits) > 6 else ''}")
    print(f"\ngates={len(gates)} 有映射={len(mapping)} 可疑={len(suspects)}")
    if "--check" in argv and suspects:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
