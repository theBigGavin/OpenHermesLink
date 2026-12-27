#!/usr/bin/env python3
"""设计 token 门禁：界面里的间距/尺寸字面量不许再增长。

为什么要有它：设置页「关于」四行各写 `padding(vertical = 6/10/14.dp)`，实测行高
45/45/60/53dp，而同一页的目录行是 token 的 48dp —— 页面上什么都没坏，就是看着"不齐"。
这类问题不会一次修完（ApprovalCards / MarkdownUi / ChatScreen 里还有几十处），所以先立门槛：
以当前计数为基线，**新增即失败**，逐页收敛时下调基线。

判据（只数真正影响布局的那些）：
  * `padding(.. N.dp ..)`、`Spacer(Modifier.height/width(N.dp))`、
    `Arrangement.spacedBy(N.dp)`、`widthIn/heightIn(.. N.dp ..)`
  * 1–4dp 的细线/微调不计（分隔线、边框、角标内缩），它们不是版式节奏
  * `Ux.*` / `Tokens.*` 之外的字面量才算

用法：
  tools/check_spacing_tokens.py            # 对比基线，退出码 1 = 有文件增长
  tools/check_spacing_tokens.py --update   # 收敛后下调基线（只允许变小）
"""
from __future__ import annotations

import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
SRC = ROOT / "app/src/main/java/cd/hermes/hermeslink"
BASELINE = ROOT / "tools/spacing-baseline.json"

# padding / Spacer / spacedBy / widthIn / heightIn 里出现的 dp 字面量
PATTERN = re.compile(
    r"(?:padding|Spacer\s*\(\s*Modifier\.(?:height|width)|spacedBy|widthIn|heightIn)\s*\([^)]*?"
    r"(?<![\w.])(\d+(?:\.\d+)?)\.dp"
)
# 细线与微调：不计入版式节奏
IGNORE = {1.0, 1.5, 2.0, 3.0, 4.0}


def count() -> dict[str, int]:
    out: dict[str, int] = {}
    for path in SRC.rglob("*.kt"):
        n = 0
        for line in path.read_text().splitlines():
            code = line.split("//")[0]
            for m in PATTERN.finditer(code):
                if float(m.group(1)) not in IGNORE:
                    n += 1
        if n:
            out[str(path.relative_to(ROOT))] = n
    return dict(sorted(out.items()))


def main() -> int:
    current = count()
    if "--update" in sys.argv:
        if not BASELINE.exists():
            BASELINE.write_text(json.dumps(current, indent=2, ensure_ascii=False) + "\n")
            print(f"基线首次建立：{sum(current.values())} 处 / {len(current)} 个文件")
            return 0
        old = json.loads(BASELINE.read_text())
        worse = {k: (old.get(k, 0), v) for k, v in current.items() if v > old.get(k, 0)}
        if worse:
            for k, (a, b) in worse.items():
                print(f"  ✗ {k}: {a} → {b}（本工具只允许下调基线）")
            return 1
        BASELINE.write_text(json.dumps(current, indent=2, ensure_ascii=False) + "\n")
        print(f"基线已更新：{sum(current.values())} 处 / {len(current)} 个文件")
        return 0

    base = json.loads(BASELINE.read_text()) if BASELINE.exists() else {}
    worse, better = {}, {}
    for k, v in current.items():
        b = base.get(k, 0)
        if v > b:
            worse[k] = (b, v)
        elif v < b:
            better[k] = (b, v)
    for k, (b, v) in better.items():
        print(f"  ↓ {k}: {b} → {v}（可以把基线降下来：--update）")
    if worse:
        for k, (b, v) in worse.items():
            print(f"  ✗ {k}: {b} → {v} 处间距字面量")
        print(f"token 门禁未通过：{len(worse)} 个文件新增了字面量（用 Ux.spaceXs/Sm/Md/Lg 或 heightIn(min = Ux.rowCompact)）")
        return 1
    total = sum(current.values())
    print(f"token 门禁通过：{total} 处间距字面量，与基线一致（{len(current)} 个文件）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
