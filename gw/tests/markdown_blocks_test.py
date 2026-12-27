"""服务端块树判据（M-429·阶段一）。

Run: .venv/bin/python gw/tests/markdown_blocks_test.py

判据不是"没崩"，是"服务端解析出的块树，与两端共用的构件夹具
（tools/markdown_fixtures/constructs.json）逐构件逐字段一致"：把这个夹具喂
`hermeslink_gateway.markdown_blocks.parse`，缺哪个构件、块落成别的类型、表格列宽口径不对，
哪条就红并点名该构件的 id。

夹具在 M-427 升到 v2（强一致）：期望形状是 `expect.parse.{blocks,spans}`，行内样式是
`styles[]`，表格另带 `column_units`/`column_widths`。本判据把块树归一化成同一形状后，用共享的
比较器 `tools/markdown_fixtures/parity.py:first_divergence` 逐字段比对并点名**首个分歧点**。
块树用 span 存行内、渲染器用原文 text 存行内，所以行内构件比对 `spans`、块构件比对 `blocks`
（列宽用三端同一把尺子 `markdown.table_column_widths` 换算，不另写公式）。

列宽口径（CJK=2 单位）另外单列断言，因为它同时是 M-427 强一致判据的比对基准。
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "gw"))
sys.path.insert(0, str(ROOT / "tools/markdown_fixtures"))

from hermeslink_gateway import markdown_blocks as mb  # noqa: E402
from hermeslink_gateway import markdown as md  # noqa: E402
import parity  # noqa: E402

FIXTURE = ROOT / "tools/markdown_fixtures" / "constructs.json"
CONTRACT = ROOT / "protocol" / "markdown_blocks.json"

FAILS = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(f"{'PASS' if cond else 'FAIL'}  {name}{(' — ' + detail) if detail else ''}")
    if not cond:
        FAILS.append(name)


def spans_of(blocks):
    """块树里所有内联 span，展平成一个列表。"""
    out = []
    for b in blocks:
        for s in b.get("spans", []):
            out.append(s)
        for item in b.get("items", []):
            out.extend(item.get("spans", []))
        for cell in b.get("header", []):
            out.extend(cell.get("spans", []))
        for row in b.get("rows", []):
            for cell in row:
                out.extend(cell.get("spans", []))
    return out


def find_block(blocks, btype: str):
    for b in blocks:
        if b.get("type") == btype:
            return b
    return None


def _span_text(spans) -> str:
    return "".join(s.get("text", "") for s in spans)


def _norm_spans(spans):
    """块树的 span → 夹具 span：显式布尔样式折叠成 styles[]，link 原样带出。"""
    out = []
    for s in spans:
        span = {"text": s.get("text", ""),
                "styles": [k for k in ("bold", "italic", "code", "strike") if s.get(k) is True]}
        if s.get("link") is not None:
            span["link"] = s["link"]
        out.append(span)
    return out


def _norm_block(b):
    """块树的一块 → 夹具 block（渲染器口径：行内折成纯文本 text）。"""
    t = b["type"]
    if t in ("paragraph", "quote"):
        return {"type": t, "text": _span_text(b["spans"])}
    if t == "heading":
        return {"type": "heading", "level": b["level"], "text": _span_text(b["spans"])}
    if t == "code":
        return {"type": "code", "lang": b["lang"], "text": b["code"]}
    if t in ("bullet", "ordered"):
        return {"type": t, "items": [_span_text(i["spans"]) for i in b["items"]]}
    if t == "task":
        return {"type": "task",
                "items": [{"text": _span_text(i["spans"]), "done": i["done"]} for i in b["items"]]}
    if t == "image":
        return {"type": "image", "alt": b["alt"], "url": b["url"]}
    if t == "rule":
        return {"type": "rule"}
    if t == "table":
        header = [_span_text(c["spans"]) for c in b["header"]]
        rows = [[_span_text(c["spans"]) for c in row] for row in b["rows"]]
        return {"type": "table", "header": header, "rows": rows,
                "column_units": b["col_widths"],
                "column_widths": md.table_column_widths(header, rows)}
    return {"type": t}


def main() -> int:
    constructs = json.loads(FIXTURE.read_text())["constructs"]

    print(f"[1] 逐构件对齐共享夹具（{len(constructs)} 个）")
    for c in constructs:
        cid, kind, src = c["id"], c["kind"], c["input"]
        # 夹具 v2（M-427）：canonical 结构在 expect.parse（块序列 + inline spans），
        # 不再是 v1 的 expect.block / expect.spans 平铺键。
        want = c["expect"]["parse"]
        if kind == "inline":
            div = parity.first_divergence(want["spans"], _norm_spans(mb.parse_inline(src)), "spans")
        else:
            div = parity.first_divergence(want["blocks"], [_norm_block(b) for b in mb.parse(src)], "blocks")
        check(f"{cid}: {kind} 构件与夹具逐字段一致", div is None, div or "")

    print("[2] 表格列宽单位口径 CJK=2")
    block = find_block(mb.parse("| 指标 | 值 |\n| --- | --- |\n| 企业 | 142 |"), "table")
    # 列0: 指标=4 企业=4 → 4；列1: 值=2 142=3 → 3
    check("col_widths = [4,3]", block["col_widths"] == [4, 3], str(block["col_widths"]))
    check("cellUnits CJK=2", mb._cell_units("指标") == 4 and mb._cell_units("ab") == 2)
    # 列数按 max(header, rows)，缺格按 0、底数 1
    wide = find_block(mb.parse("| a | b | c |\n| --- | --- | --- |\n| 1 |"), "table")
    check("列数取 max，缺格底数 1", wide["col_widths"] == [1, 1, 1], str(wide["col_widths"]))

    print("[3] 混合任务列表规则（先任务项，再普通项 done=false）")
    mixed = mb.parse("- 普通\n- [x] 做完")
    check("落成 task 块", mixed[0]["type"] == "task", json.dumps(mixed, ensure_ascii=False))
    check("任务项在前", [i["done"] for i in mixed[0]["items"]] == [True, False], str(mixed[0]["items"]))

    print("[4] 空文本与缺失")
    check("空串 → []", mb.parse("") == [])
    check("block_tree('') → None", mb.block_tree("") is None)
    check("block_tree(None) → None", mb.block_tree(None) is None)

    print("[5] 块树符合 protocol/markdown_blocks.json 契约")
    contract = json.loads(CONTRACT.read_text())
    kinds = set(contract["block"]["kinds"].keys())
    span_fields = set(contract["span"]["fields"].keys())
    sample = mb.parse("# h\n\npara **b**\n\n- a\n- b\n\n- [x] t\n\n1. one\n\n> q\n\n```py\nx\n```\n\n| a | b |\n| --- | --- |\n| 1 | 2 |\n\n![x](http://e/a.png)\n\n---")
    check("类型都在契约 kinds 内", all(b["type"] in kinds for b in sample),
          str([b["type"] for b in sample]))
    check("span 字段都在契约内", all(set(s) <= span_fields for s in spans_of(sample)),
          str([s for s in spans_of(sample) if not set(s) <= span_fields]))
    check("所有类型都被样例覆盖", {b["type"] for b in sample} == kinds,
          str(kinds - {b["type"] for b in sample}))

    print(f"\n{'✅ ALL PASS' if not FAILS else '❌ FAILURES: ' + ', '.join(FAILS)}")
    return 0 if not FAILS else 1


if __name__ == "__main__":
    raise SystemExit(main())
