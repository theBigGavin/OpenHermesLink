"""跨端 markdown 比较器的反向自检（M-427：判据能红能绿）。

「判据能不能红」与「真夹具此刻是不是绿」是两回事：真夹具会被实现补绿，只判「真表绿」证明不了
门禁抓得住漂移（repo 惯例：feature_parity_selftest.sh / pixel_probe 单测）。这里对
``parity.first_divergence`` 造合成输入——完全相等必 None，任一叶子不同必**点名**该叶子。

Run: python3 tools/markdown_fixtures/parity_selftest.py  → PASS/FAIL 逐条 + 退出码。
"""

from __future__ import annotations

import copy
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import parity  # noqa: E402

FAILS: list[str] = []


def check(name: str, cond: bool) -> None:
    print(f"{'PASS' if cond else 'FAIL'}  {name}")
    if not cond:
        FAILS.append(name)


def main() -> int:
    base = {
        "blocks": [
            {"type": "table", "header": ["指标", "真源"], "rows": [["请求数", "device_list"]],
             "column_units": [6, 11], "column_widths": ["56.0", "68.2"]},
        ]
    }

    check("相等 → None（不假红）", parity.first_divergence(base, copy.deepcopy(base)) is None)

    got = copy.deepcopy(base)
    got["blocks"][0]["column_widths"] = ["56.0", "60.0"]   # 参差：列宽第二列不同
    div = parity.first_divergence(base, got)
    check("列宽参差 → 点名 column_widths[1]", div is not None and "column_widths[1]" in div)

    got = copy.deepcopy(base)
    got["blocks"][0]["column_units"] = [6, 5]
    div = parity.first_divergence(base, got)
    check("列单位不同 → 点名 column_units[1]", div is not None and "column_units[1]" in div)

    got = copy.deepcopy(base)
    got["blocks"].append({"type": "rule"})                  # 多出一个块
    div = parity.first_divergence(base, got)
    check("块条数不同 → 点名 blocks.length", div is not None and "blocks.length" in div)

    got = copy.deepcopy(base)
    got["blocks"][0]["type"] = "paragraph"                  # 落成别的块
    div = parity.first_divergence(base, got)
    check("块类型不同 → 点名 type", div is not None and "type" in div)

    got = copy.deepcopy(base)
    del got["blocks"][0]["header"]                          # 少字段
    div = parity.first_divergence(base, got)
    check("缺字段 → 点名 header", div is not None and "header" in div)

    print(f"\n{'✅ ALL PASS' if not FAILS else '❌ FAILURES: ' + ', '.join(FAILS)}")
    return 0 if not FAILS else 1


if __name__ == "__main__":
    raise SystemExit(main())
