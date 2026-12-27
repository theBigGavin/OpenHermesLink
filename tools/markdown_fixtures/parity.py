"""Cross-end Markdown parity oracle (M-427).

The three renderers — Android ``shared/.../Markdown.kt``, macOS ``macos/.../Markdown.swift`` and the
gateway ``gw/hermeslink_gateway/markdown.py`` — all read ``constructs.json`` and must produce the
SAME normalized structure for the same input: block types and order, table header/rows/column widths,
and the inline spans (text + styles), field by field.

Each end asserts its own parse against ``expect.parse``; because every end equals the same
expectation, the ends equal each other. ``first_divergence`` names the first differing leaf so a red
reading points at the block / column / span instead of "output differs".

Pure stdlib; the only other thing an end needs is "a ``structure(text)`` and a
``structure_spans(text)`` function". The gateway renderer already exposes both.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, List, Optional

FIXTURE = Path(__file__).resolve().parent / "constructs.json"


def load_constructs(path: Optional[Path] = None) -> List[dict]:
    root = json.loads((path or FIXTURE).read_text(encoding="utf-8"))
    return root["constructs"]


def first_divergence(want: Any, got: Any, path: str = "parse") -> Optional[str]:
    """Return a one-line description of the first leaf where ``want`` and ``got`` differ.

    None means equal. Works on the block/span structure (dicts, lists, scalars) so the caller can
    print e.g. ``blocks[1].text: want="第一行 第二行" got="第一行\\n第二行"``.
    """
    if isinstance(want, dict) and isinstance(got, dict):
        for key in sorted(set(want) | set(got)):
            if key not in want:
                return f"{path}.{key}: 期望里没有这一项，实得多出 {got[key]!r}"
            if key not in got:
                return f"{path}.{key}: 期望 {want[key]!r}，实得缺项"
            div = first_divergence(want[key], got[key], f"{path}.{key}")
            if div:
                return div
        return None
    if isinstance(want, list) and isinstance(got, list):
        if len(want) != len(got):
            return f"{path}.length: 期望 {len(want)} 项，实得 {len(got)} 项（顺序/条数不一致）"
        for i, (w, g) in enumerate(zip(want, got)):
            div = first_divergence(w, g, f"{path}[{i}]")
            if div:
                return div
        return None
    if want != got:
        return f"{path}: 期望 {want!r}，实得 {got!r}"
    return None


def compare_construct(construct: dict, structure_fn, spans_fn) -> Optional[str]:
    """Compare one construct's renderer output to its canonical ``expect.parse``.

    Returns None when equal, else the first divergence (``<id> <path> ...``).
    """
    cid = construct.get("id", "?")
    kind = construct.get("kind", "")
    inp = construct.get("input", "")
    want = construct.get("expect", {}).get("parse", {})
    got: dict = {"blocks": structure_fn(inp)}
    if kind == "inline":
        got["spans"] = spans_fn(inp)
    div = first_divergence(want, got)
    return f"{cid} — {div}" if div else None


def run(renderer) -> List[str]:
    """Compare every construct for an end that exposes ``structure``/``structure_spans``.

    Returns the list of failure strings (empty = all equal).
    """
    failures: List[str] = []
    for c in load_constructs():
        div = compare_construct(c, renderer.structure, renderer.structure_spans)
        if div:
            failures.append(div)
    return failures


def _load_gateway_renderer():
    import importlib.util
    import sys

    repo = Path(__file__).resolve().parents[2]
    path = repo / "gw" / "hermeslink_gateway" / "markdown.py"
    spec = importlib.util.spec_from_file_location("hermeslink_markdown_parity", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def table_width_readings(structure_fn) -> List[str]:
    """每个含表格的构件一行「列宽读数」：units 与 widths 逐列列出（M-427 要求三端可并排比对）。"""
    out: List[str] = []
    for c in load_constructs():
        for b in structure_fn(c.get("input", "")):
            if b.get("type") == "table":
                out.append(f"列宽 {c['id']} units={b['column_units']} widths={b['column_widths']}")
    return out


def main() -> int:
    constructs = load_constructs()
    ok = 0
    fails: List[str] = []
    renderer = _load_gateway_renderer()
    for c in constructs:
        div = compare_construct(c, renderer.structure, renderer.structure_spans)
        if div:
            fails.append(div)
        else:
            ok += 1
    print(f"markdown_parity_gateway: {ok}/{len(constructs)} constructs equal")
    for line in table_width_readings(renderer.structure):
        print(line)
    for f in fails:
        print(f"  FAIL  {f}")
    return 0 if not fails else 1


if __name__ == "__main__":
    raise SystemExit(main())
