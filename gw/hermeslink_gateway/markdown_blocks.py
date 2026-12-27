"""Markdown → 块树（服务端一次解析的产物，M-429 阶段一）。

为什么要有这一步：现在有三处 markdown 实现 —— Android `shared/.../Markdown.kt`、macOS
`macos/.../Markdown.swift`、分享页 `gw/hermeslink_gateway/markdown.py`。owner 拍板把**解析口径
收敛到服务端一份**，客户端只做绘制（M-430 消费）。本模块是那份唯一的解析器：把一条 agent 消息
的原始文本解析成与 `MdBlock` 逐类型对齐的块树，随消息下发（放进 `meta.blocks`，见
`protocol/markdown_blocks.json`）。

口径**照抄** `Markdown.kt` 的 `parseMarkdown` / `parseInline`（块顺序、混合任务列表规则、
裸 URL 优先于内联样式、URL 尾部标点回吐……）。正则复用 `markdown.py` 里那一套（分享页渲染器
与客户端同源），避免两份正则各自漂移。表格列宽按 CJK=2 单位的自然宽度给出（`col_widths`），
与 Android `MarkdownUi.kt` 的 `cellUnits` 同口径。

解析永不抛异常、永不丢文本：认不出的整段落成 paragraph，与 `MdBlock` 的承诺一致。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

# 块正则与分享页渲染器共用（两者都镜像 Markdown.kt）。表格列宽单位口径见模块头。
from .markdown import (
    _BARE_URL,
    _BULLET,
    _FENCE,
    _HEADING,
    _IMAGE_ONLY,
    _NUMBERED,
    _TABLE_DIVIDER,
    _TASK,
    _URL_TRAILING,
)

Header = Dict[str, Any]
Block = Dict[str, Any]
Span = Dict[str, Any]


def parse_inline(src: str) -> List[Span]:
    """`Markdown.kt` 的 `parseInline`：裸 URL 最先，其次 code，再 bold/strike/italic/link。

    只保留为真的样式键（false/None 省略），块树更小、比对更直接。
    """
    spans: List[Span] = []
    buf: List[str] = []
    i = 0
    n = len(src)

    def flush() -> None:
        if buf:
            spans.append({"text": "".join(buf)})
            buf.clear()

    def styled(text: str, **style: Any) -> None:
        span: Span = {"text": text}
        span.update(style)
        spans.append(span)

    while i < n:
        c = src[i]
        # 裸 URL 胜过一切内联标记：URL 里含 `_` `*` `:` `/` `?`，否则会被样式分支切碎。
        # `match(src, i)` 把匹配钉在 i，URL 不会越位吞掉前面已进缓冲的字符。code span 里的
        # URL 安全：它不以反引号开头，下面的 ` 分支先把它整个吃掉。
        # M-590：URL 只可能以 `h`(http)`w`(www) 起头，其余字符直接跳过 —— 省掉每个字符一次
        # regex 调用（60 KB 正文 ~几万次）。只加前导判定，命中集合不变、输出逐字节相同。
        if c == "h" or c == "w":
            url = _BARE_URL.match(src, i)
        else:
            url = None
        if url is not None:
            flush()
            raw = url.group(0)
            trimmed = raw.rstrip(_URL_TRAILING)
            href = "https://" + trimmed if raw.startswith("www.") else trimmed
            styled(trimmed, link=href)
            i += len(trimmed)
            continue

        if c == "`":
            end = src.find("`", i + 1)
            if end > i:
                flush()
                styled(src[i + 1:end], code=True)
                i = end + 1
            else:
                buf.append(c)
                i += 1
        # M-590：`**`/`__`/`~~` 都以上面的字符起头，先用一次字符判定把它们挡在 regex/`startswith`
        # 之外（60 KB 正文每条 ~6 万次 `startswith`）。命中集合与分支顺序不变，输出逐字节相同。
        elif c in "*_~":
            if src.startswith("~~", i):
                end = src.find("~~", i + 2)
                if end > i + 1:
                    flush()
                    styled(src[i + 2:end], strike=True)
                    i = end + 2
                else:
                    buf.append("~~")
                    i += 2
            elif src.startswith("**", i) or src.startswith("__", i):
                marker = src[i:i + 2]
                end = src.find(marker, i + 2)
                if end > i + 1:
                    flush()
                    styled(src[i + 2:end], bold=True)
                    i = end + 2
                else:
                    buf.append(marker)
                    i += 2
            elif c == "*" or c == "_":
                end = src.find(c, i + 1)
                if end > i + 1:
                    flush()
                    styled(src[i + 1:end], italic=True)
                    i = end + 1
                else:
                    buf.append(c)
                    i += 1
            else:
                buf.append(c)
                i += 1
        elif c == "[":
            close = src.find("]", i + 1)
            open_paren = src.find("(", close) if close > 0 else -1
            end = src.find(")", open_paren) if open_paren == close + 1 else -1
            if close > i and open_paren > 0 and end > open_paren:
                flush()
                styled(src[i + 1:close], link=src[open_paren + 1:end])
                i = end + 1
            else:
                buf.append(c)
                i += 1
        else:
            buf.append(c)
            i += 1

    flush()
    return spans


def _plain(spans: List[Span]) -> str:
    return "".join(s.get("text", "") for s in spans)


def _cell_units(cell: str) -> int:
    """CJK 字形算 2 单位，其余算 1；与 Android MarkdownUi.kt 的 cellUnits 逐字一致。"""
    units = 0
    for ch in cell:
        units += 2 if ord(ch) > 0x2E80 else 1
    return units


def _split_row(line: str) -> List[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def _col_widths(header: List[List[Span]], rows: List[List[List[Span]]]) -> List[int]:
    """每列自然宽度（CJK=2 单位）。列数 = max(header, 各行)，底数 1。"""
    columns = max([len(header)] + [len(r) for r in rows]) if (header or rows) else 0
    if columns == 0:
        return []
    widest = [1] * columns
    for cells in [header] + rows:
        for c in range(columns):
            if c < len(cells):
                units = _cell_units(_plain(cells[c]))
                if units > widest[c]:
                    widest[c] = units
    return widest


def _items(spans_list: List[List[Span]]) -> List[Header]:
    return [{"spans": s} for s in spans_list]


def parse(src: str) -> List[Block]:
    """把一条消息的原始文本解析成块树。空串返回 []；永不抛异常。"""
    if not src:
        return []
    lines = src.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out: List[Block] = []
    para: List[str] = []
    i = 0

    def flush_para() -> None:
        joined = " ".join(s.strip() for s in para if s.strip())
        para.clear()
        if not joined:
            return
        image = _IMAGE_ONLY.match(joined)
        if image is not None:
            out.append({"type": "image", "alt": image.group(1), "url": image.group(2)})
        else:
            out.append({"type": "paragraph", "spans": parse_inline(joined)})

    while i < len(lines):
        line = lines[i]
        stripped = line.strip()

        fence = _FENCE.match(line)
        if fence is not None:
            flush_para()
            lang = fence.group(1).strip()
            body: List[str] = []
            i += 1
            while i < len(lines) and _FENCE.match(lines[i]) is None:
                body.append(lines[i])
                i += 1
            i += 1  # 收尾围栏，或缺失时越过末尾
            out.append({"type": "code", "lang": lang, "code": "\n".join(body)})
            continue

        if not stripped:
            flush_para()
            i += 1
            continue

        heading = _HEADING.match(line)
        if heading is not None:
            flush_para()
            out.append({
                "type": "heading",
                "level": len(heading.group(1)),
                "spans": parse_inline(heading.group(2)),
            })
            i += 1
            continue

        if stripped in ("---", "***", "___"):
            flush_para()
            out.append({"type": "rule"})
            i += 1
            continue

        if stripped.startswith(">"):
            flush_para()
            quoted: List[str] = []
            while i < len(lines) and lines[i].strip().startswith(">"):
                quoted.append(lines[i].strip().removeprefix(">").strip())
                i += 1
            out.append({"type": "quote", "spans": parse_inline("\n".join(quoted).strip())})
            continue

        if (
            stripped.startswith("|")
            and i + 1 < len(lines)
            and "|" in lines[i + 1]
            and _TABLE_DIVIDER.match(lines[i + 1])
        ):
            flush_para()
            header_cells = [parse_inline(c) for c in _split_row(lines[i])]
            i += 2
            row_cells: List[List[List[Span]]] = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                row_cells.append([parse_inline(c) for c in _split_row(lines[i])])
                i += 1
            out.append({
                "type": "table",
                "header": [{"spans": s} for s in header_cells],
                "rows": [[{"spans": s} for s in row] for row in row_cells],
                "col_widths": _col_widths(header_cells, row_cells),
            })
            continue

        if _BULLET.match(line):
            flush_para()
            items: List[List[Span]] = []
            tasks: List[Header] = []
            while i < len(lines) and _BULLET.match(lines[i]):
                body = _BULLET.match(lines[i]).group(1)
                task = _TASK.match(lines[i])
                if task is not None:
                    tasks.append({
                        "spans": parse_inline(task.group(2)),
                        "done": task.group(1).lower() == "x",
                    })
                else:
                    items.append(parse_inline(body))
                i += 1
            # 混合列表按任务列表处理：勾选框是更强的信号，拆成两块会打乱 agent 写的行序
            # （与 Markdown.kt 同规则：先任务项、再把普通项 done=false 追加）。
            if tasks:
                tasks.extend({"spans": s, "done": False} for s in items)
                out.append({"type": "task", "items": tasks})
            else:
                out.append({"type": "bullet", "items": _items(items)})
            continue

        if _NUMBERED.match(line):
            flush_para()
            items = []
            while i < len(lines) and _NUMBERED.match(lines[i]):
                items.append(parse_inline(_NUMBERED.match(lines[i]).group(2)))
                i += 1
            out.append({"type": "ordered", "items": _items(items)})
            continue

        para.append(line)
        i += 1

    flush_para()
    return out


def block_tree(text: Optional[str]) -> Optional[List[Block]]:
    """给一条 agent 消息文本算出 `meta.blocks` 值。

    空文本 → None（不写 meta.blocks，保持老客户端行为）；否则返回块树（可能是空列表，
    例如纯媒体消息的空 text 早已被 None 覆盖）。
    """
    if not text:
        return None
    return parse(text)


def with_blocks(meta: Optional[Dict[str, Any]], text: Optional[str]) -> Optional[Dict[str, Any]]:
    """把块树并进既有 meta，返回新 meta（不原地改）。

    * 无块树 → 原样返回 meta（None 保持 None）——缺字段＝老客户端行为。
    * 有块树 → 复制既有键并在其上新增 blocks，绝不覆盖消息既有的卡片/审批键。
    """
    blocks = block_tree(text)
    if not blocks:
        return meta
    merged: Dict[str, Any] = dict(meta or {})
    merged["blocks"] = blocks
    return merged
