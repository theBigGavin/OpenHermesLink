"""Markdown → HTML for share pages.

Share pages used to print the raw message text in a ``white-space: pre-wrap`` div, so an agent reply
that the app renders as headings, lists, a table and code blocks arrived as literal ``**``, ``|---|``
and backticks. This mirrors the subset the Android client implements (Markdown.kt) so a shared link
looks like what the user saw in the chat:

    headings, paragraphs, bullet/numbered lists, task lists, quotes, fenced code, pipe tables,
    image-only paragraphs, inline bold / italic / code / strikethrough / links

Everything is HTML-escaped first; inline formatting is only applied to the escaped text, and links
and images are limited to http(s) so a message cannot inject markup or a javascript: URL.

M-427: the renderer is also a *parity* renderer. ``parse`` returns the same normalized block/inline
structure the mobile clients produce, and ``structure`` renders that to the canonical JSON shape the
shared fixture (``tools/markdown_fixtures/constructs.json``) asserts across Android, macOS and the
gateway. Table column widths use one formula everywhere: a CJK/wide glyph counts 2 units, a column's
width is its widest cell's units × 6.2, clamped to 56…260. See ``table_column_units``.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from typing import List, Optional, Sequence, Tuple, Union

_FENCE = re.compile(r"^\s*```(.*)$")
_HEADING = re.compile(r"^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$")
_BULLET = re.compile(r"^\s*[-*+]\s+(.*)$")
# `- [ ] todo` / `- [x] done`. Agents emit task lists constantly (plan → progress), and without a
# block of their own they rendered as bullets whose text began with a literal "[ ]" — the report's
# "self-improvement review / cron / internal run log 没有格式化". Mirrors Markdown.kt's TASK.
_TASK = re.compile(r"^\s*[-*+]\s+\[( |x|X)\]\s+(.*)$")
# A whole paragraph that is exactly one `![alt](url)` — a thumbnail, not text. Inline images stay
# text, matching the client. Mirrors Markdown.kt's IMAGE_ONLY.
_IMAGE_ONLY = re.compile(r"^\s*!\[([^\]]*)\]\(([^)\s]+)\)\s*$")
_HTTP_URL = re.compile(r"^https?://", re.I)
_NUMBERED = re.compile(r"^\s*(\d+)[.)]\s+(.*)$")
_TABLE_DIVIDER = re.compile(r"^\s*\|?[\s:|-]+\|[\s:|-]*$")
_LINK = re.compile(r"\[([^\]]+)\]\((https?://[^\s)]+)\)")
_CODE = re.compile(r"`([^`]+)`")
_BOLD = re.compile(r"\*\*(.+?)\*\*|__(.+?)__")
_STRIKE = re.compile(r"~~(.+?)~~")
_ITALIC = re.compile(r"(?<![\*_])\*([^*\n]+)\*(?!\*)|(?<![\*_])_([^_\n]+)_(?!_)")
# A bare URL — https://… / http://… / www.…. Printable ASCII only, so the Chinese a URL is often
# followed by stops the match; trailing punctuation is trimmed afterwards.
_BARE_URL = re.compile(r"(?:https?://|www\.)[\x21-\x7e]+")
_URL_TRAILING = ".,;:!?)]}\"'。，、；：！？）】》"

LONG_CODE_LINES = 8


# --------------------------------------------------------------------------------------
# Normalized parse structure (M-427). Same shape Android Markdown.kt and macOS Markdown.swift
# produce, so the three can be compared field by field.
# --------------------------------------------------------------------------------------

@dataclass
class Span:
    text: str
    bold: bool = False
    italic: bool = False
    code: bool = False
    strike: bool = False
    link: Optional[str] = None


@dataclass
class Paragraph:
    text: str
    type: str = "paragraph"


@dataclass
class Heading:
    level: int
    text: str
    type: str = "heading"


@dataclass
class Code:
    lang: str
    text: str
    type: str = "code"


@dataclass
class Quote:
    text: str
    type: str = "quote"


@dataclass
class Bullets:
    items: List[str]
    type: str = "bullet"


@dataclass
class Ordered:
    items: List[str]
    type: str = "ordered"


@dataclass
class Tasks:
    items: List[Tuple[bool, str]]
    type: str = "task"


@dataclass
class Table:
    header: List[str]
    rows: List[List[str]]
    type: str = "table"


@dataclass
class Rule:
    type: str = "rule"


@dataclass
class Image:
    alt: str
    url: str
    type: str = "image"


Block = Union[Paragraph, Heading, Code, Quote, Bullets, Ordered, Tasks, Table, Rule, Image]


def _bare_url_a(m: "re.Match[str]") -> str:
    """A bare URL becomes a link; trailing punctuation stays text, `www.` gets an https scheme."""
    raw = m.group(0)
    trimmed = raw.rstrip(_URL_TRAILING)
    href = "https://" + trimmed if raw.startswith("www.") else trimmed
    return f'<a href="{href}" rel="noopener noreferrer">{trimmed}</a>'


def linkify(text: str) -> str:
    """Bare-URL linkify for already-escaped verbatim text (the user's own messages).

    The user's words are not reinterpreted as Markdown, but a URL they typed should still open —
    that is link recognition, not formatting, so `**` and the rest stay literal.
    """
    return _BARE_URL.sub(_bare_url_a, text)


def preview(text: str, limit: int = 80) -> str:
    """One-line plain text for a quote header: inline markup stripped, whitespace collapsed."""
    if not text:
        return ""
    plain = _CODE.sub(r"\1", text)
    # An image-only line flattens to its alt text (or "image"), like Markdown.kt's markdownPreview.
    # Runs before the link pass: otherwise `[...](url)` is stripped first and a stray `!` is left.
    plain = _IMAGE_ONLY.sub(lambda m: m.group(1) or "image", plain)
    plain = _LINK.sub(r"\1", plain)
    plain = _BOLD.sub(lambda m: m.group(1) or m.group(2), plain)
    plain = _STRIKE.sub(r"\1", plain)
    plain = _ITALIC.sub(lambda m: m.group(1) or m.group(2), plain)
    plain = re.sub(r"^#{1,6}\s+", "", plain, flags=re.M)
    # Task markers are decoration, not content: `- [x] done` previews as "done".
    plain = re.sub(r"^\s*[-*+]\s+\[[ xX]\]\s*", "", plain, flags=re.M)
    plain = plain.replace("|", " ").replace(">", " ")
    collapsed = re.sub(r"\s+", " ", plain).strip()
    if not collapsed:
        return ""
    return collapsed if len(collapsed) <= limit else collapsed[: limit - 1].rstrip() + "…"


def inline_spans(text: str) -> List[Span]:
    """Inline runs for one piece of text, in order.

    Sequential scan mirroring Android ``parseInline``: code and `[text](url)` first, then bold /
    strikethrough / italic, and a bare URL beats every marker (a URL contains ``_``/``*``/``?``).
    Consecutive plain characters coalesce into one span, so all three renderers segment identically.
    """
    spans: List[Span] = []
    buf: List[str] = []

    def flush() -> None:
        if buf:
            spans.append(Span("".join(buf)))
            buf.clear()

    i = 0
    n = len(text)
    while i < n:
        m = _CODE.match(text, i)
        if m:  # `code`
            flush()
            spans.append(Span(m.group(1), code=True))
            i = m.end()
            continue
        m = _LINK.match(text, i)
        if m:  # [text](https://…)
            flush()
            spans.append(Span(m.group(1), link=m.group(2)))
            i = m.end()
            continue
        m = _BARE_URL.match(text, i)
        if m:
            flush()
            raw = m.group(0)
            trimmed = raw.rstrip(_URL_TRAILING)
            href = "https://" + trimmed if raw.startswith("www.") else trimmed
            spans.append(Span(trimmed, link=href))
            i += len(trimmed)
            continue
        if text.startswith("**", i) or text.startswith("__", i):
            marker = text[i : i + 2]
            end = text.find(marker, i + 2)
            if end > i + 1:
                flush()
                spans.append(Span(text[i + 2 : end], bold=True))
                i = end + 2
                continue
        if text.startswith("~~", i):
            end = text.find("~~", i + 2)
            if end > i + 1:
                flush()
                spans.append(Span(text[i + 2 : end], strike=True))
                i = end + 2
                continue
        c = text[i]
        if c in "*_":
            end = text.find(c, i + 1)
            if end > i + 1:
                flush()
                spans.append(Span(text[i + 1 : end], italic=True))
                i = end + 1
                continue
        buf.append(c)
        i += 1
    flush()
    return spans


def _span_html(span: Span) -> str:
    text = html.escape(span.text, quote=True)
    if span.code:
        return f"<code>{text}</code>"
    if span.link is not None:
        href = html.escape(span.link, quote=True)
        return f'<a href="{href}" rel="noopener noreferrer">{text}</a>'
    if span.bold:
        return f"<strong>{text}</strong>"
    if span.strike:
        return f"<del>{text}</del>"
    if span.italic:
        return f"<em>{text}</em>"
    return text


def inline_html(text: str) -> str:
    """Inline formatting for one piece of raw text (escaped per span)."""
    return "".join(_span_html(s) for s in inline_spans(text))


def _cell_units(cell: str) -> int:
    """Width units of one cell: a UTF-16 code unit > 0x2E80 (CJK/full-width) counts 2, else 1.

    Same口径 as Android ``MarkdownUi.kt:cellUnits`` (`ch.code > 0x2E80`) and macOS
    ``MdTableLayout.cellUnits`` (`utf16`). Iterating UTF-16 keeps astral chars identical across the
    three implementations.
    """
    units = 0
    raw = cell.encode("utf-16-le")
    for k in range(0, len(raw), 2):
        code = raw[k] | (raw[k + 1] << 8)
        units += 2 if code > 0x2E80 else 1
    return units


def table_column_units(header: Sequence[str], rows: Sequence[Sequence[str]]) -> List[int]:
    """Per-column width units: the widest cell in the whole table (header + rows)."""
    cols = max([len(header)] + [len(r) for r in rows]) if (header or rows) else 0
    widest = [1] * cols
    for cells in [list(header)] + [list(r) for r in rows]:
        for c in range(cols):
            units = _cell_units(cells[c]) if c < len(cells) else 0
            if units > widest[c]:
                widest[c] = units
    return widest


# units × 6.2, clamped 56…260, kept as integer tenths so all three languages compare exactly.
_UNIT_TENTHS = 62
_MIN_TENTHS = 560
_MAX_TENTHS = 2600


def table_column_widths_tenths(header: Sequence[str], rows: Sequence[Sequence[str]]) -> List[int]:
    return [min(max(u * _UNIT_TENTHS, _MIN_TENTHS), _MAX_TENTHS) for u in table_column_units(header, rows)]


def table_column_widths(header: Sequence[str], rows: Sequence[Sequence[str]]) -> List[str]:
    """列宽列表（一位小数，同一张表三端逐列相等）。"""
    return [f"{t // 10}.{t % 10}" for t in table_column_widths_tenths(header, rows)]


# --------------------------------------------------------------------------------------
# Block parse
# --------------------------------------------------------------------------------------

def _split_row(line: str) -> List[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def parse(text: str) -> List[Block]:
    """Parse one message body into the normalized block list. Never raises, never drops text."""
    if not text:
        return []
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out: List[Block] = []
    para: List[str] = []
    i = 0

    def flush_para() -> None:
        if para:
            joined = " ".join(s.strip() for s in para if s.strip())
            if joined:
                image = _IMAGE_ONLY.match(joined)
                # Only http(s): a markdown image must not become a `data:`/`javascript:` fetch.
                if image and _HTTP_URL.match(image.group(2)):
                    out.append(Image(alt=image.group(1), url=image.group(2)))
                else:
                    out.append(Paragraph(joined))
            para.clear()

    while i < len(lines):
        line = lines[i]
        stripped = line.strip()

        fence = _FENCE.match(line)
        if fence:
            flush_para()
            lang = fence.group(1).strip()
            body: List[str] = []
            i += 1
            while i < len(lines) and not _FENCE.match(lines[i]):
                body.append(lines[i])
                i += 1
            i += 1  # closing fence, or past the end when it is missing
            out.append(Code(lang=lang, text="\n".join(body)))
            continue

        if not stripped:
            flush_para()
            i += 1
            continue

        heading = _HEADING.match(line)
        if heading:
            flush_para()
            out.append(Heading(level=len(heading.group(1)), text=heading.group(2)))
            i += 1
            continue

        if stripped in ("---", "***", "___"):
            flush_para()
            out.append(Rule())
            i += 1
            continue

        if stripped.startswith(">"):
            flush_para()
            quoted: List[str] = []
            while i < len(lines) and lines[i].strip().startswith(">"):
                quoted.append(lines[i].strip().removeprefix(">").strip())
                i += 1
            # Newline-joined, like Markdown.kt / Markdown.swift (a quote is a multi-line block).
            out.append(Quote(text="\n".join(quoted)))
            continue

        if (
            stripped.startswith("|")
            and i + 1 < len(lines)
            and "|" in lines[i + 1]
            and _TABLE_DIVIDER.match(lines[i + 1])
        ):
            flush_para()
            header = _split_row(lines[i])
            i += 2
            rows: List[List[str]] = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append(_split_row(lines[i]))
                i += 1
            out.append(Table(header=header, rows=rows))
            continue

        if _BULLET.match(line):
            flush_para()
            items: List[str] = []
            tasks: List[Tuple[bool, str]] = []
            while i < len(lines):
                m = _BULLET.match(lines[i])
                if not m:
                    break
                task = _TASK.match(lines[i])
                if task:
                    tasks.append((task.group(1).lower() == "x", task.group(2)))
                else:
                    items.append(m.group(1))
                i += 1
            # A mixed list is a task list: the checkbox is the stronger signal. Non-task items keep
            # the client's口径 — they land after the checked/unchecked ones (Markdown.kt).
            if tasks:
                tasks.extend((False, x) for x in items)
                out.append(Tasks(items=tasks))
            else:
                out.append(Bullets(items=items))
            continue

        if _NUMBERED.match(line):
            flush_para()
            items = []
            while i < len(lines):
                m = _NUMBERED.match(lines[i])
                if not m:
                    break
                items.append(m.group(2))
                i += 1
            out.append(Ordered(items=items))
            continue

        para.append(line)
        i += 1

    flush_para()
    return out


# --------------------------------------------------------------------------------------
# HTML render
# --------------------------------------------------------------------------------------

def _inline(text: str) -> str:
    """Inline formatting for one raw line. Kept as the public-ish name the render tests use."""
    return inline_html(text)


def _render_code(block: Code) -> str:
    if block.lang.lower() in ("markdown", "md"):
        # Agents routinely wrap a whole markdown answer in a ```markdown fence. Showing that as a
        # code block buries exactly the formatting the user asked for, so its contents render.
        return render(block.text)
    code = html.escape(block.text)
    # No copy button: the share page stays a script-free read-only document.
    head = f'<div class="code-head"><span>{html.escape(block.lang) or "code"}</span></div>'
    n = block.text.count("\n") + 1 if block.text else 0
    if n > LONG_CODE_LINES:
        # Collapsed like the app: a pasted file must not take over the page.
        shown = html.escape("\n".join(block.text.split("\n")[:LONG_CODE_LINES]))
        return (
            f'<div class="code">{head}'
            f'<pre class="short">{shown}\n…</pre>'
            f'<details><summary>展开（共 {n} 行）</summary>'
            f"<pre>{code}</pre></details></div>"
        )
    return f'<div class="code">{head}<pre>{code}</pre></div>'


def _render_table(block: Table) -> str:
    cols = max([len(block.header)] + [len(r) for r in block.rows]) if (block.header or block.rows) else 0
    if not cols:
        return ""
    head_html = "".join(
        f"<th>{inline_html(block.header[c] if c < len(block.header) else '')}</th>"
        for c in range(cols)
    )
    body_html = ""
    for row in block.rows:
        body_html += "<tr>" + "".join(
            f"<td>{inline_html(row[c] if c < len(row) else '')}</td>" for c in range(cols)
        ) + "</tr>"
    return (
        f'<div class="table"><table><thead><tr>{head_html}</tr></thead>'
        f"<tbody>{body_html}</tbody></table></div>"
    )


def _blocks_to_html(blocks: Sequence[Block]) -> str:
    out: List[str] = []
    for block in blocks:
        if isinstance(block, Paragraph):
            out.append(f"<p>{inline_html(block.text)}</p>")
        elif isinstance(block, Heading):
            out.append(f"<h{block.level}>{inline_html(block.text)}</h{block.level}>")
        elif isinstance(block, Rule):
            out.append("<hr>")
        elif isinstance(block, Quote):
            out.append("<blockquote>" + inline_html(block.text) + "</blockquote>")
        elif isinstance(block, Code):
            out.append(_render_code(block))
        elif isinstance(block, Table):
            out.append(_render_table(block))
        elif isinstance(block, Bullets):
            out.append("<ul>" + "".join(f"<li>{inline_html(x)}</li>" for x in block.items) + "</ul>")
        elif isinstance(block, Ordered):
            out.append("<ol>" + "".join(f"<li>{inline_html(x)}</li>" for x in block.items) + "</ol>")
        elif isinstance(block, Tasks):
            lis = "".join(
                f'<li><span class="cb">{"☑" if done else "☐"}</span>{inline_html(label)}</li>'
                for done, label in block.items
            )
            out.append(f'<ul class="task">{lis}</ul>')
        elif isinstance(block, Image):
            out.append(
                f'<img class="md-img" src="{html.escape(block.url, quote=True)}" '
                f'alt="{html.escape(block.alt, quote=True)}">'
            )
    return "".join(out)


def render(text: str) -> str:
    """Render one message body to HTML. Never raises and never drops text."""
    if not text:
        return ""
    return _blocks_to_html(parse(text))


def structure(text: str) -> List[dict]:
    """Canonical block structure for the shared fixture (M-427). One dict per aggregated block."""
    out: List[dict] = []
    for block in parse(text):
        if isinstance(block, Paragraph):
            out.append({"type": "paragraph", "text": block.text})
        elif isinstance(block, Heading):
            out.append({"type": "heading", "level": block.level, "text": block.text})
        elif isinstance(block, Code):
            out.append({"type": "code", "lang": block.lang, "text": block.text})
        elif isinstance(block, Quote):
            out.append({"type": "quote", "text": block.text})
        elif isinstance(block, Bullets):
            out.append({"type": "bullet", "items": list(block.items)})
        elif isinstance(block, Ordered):
            out.append({"type": "ordered", "items": list(block.items)})
        elif isinstance(block, Tasks):
            out.append({"type": "task", "items": [{"text": t, "done": d} for d, t in block.items]})
        elif isinstance(block, Table):
            out.append({
                "type": "table",
                "header": list(block.header),
                "rows": [list(r) for r in block.rows],
                "column_units": table_column_units(block.header, block.rows),
                "column_widths": table_column_widths(block.header, block.rows),
            })
        elif isinstance(block, Rule):
            out.append({"type": "rule"})
        elif isinstance(block, Image):
            out.append({"type": "image", "alt": block.alt, "url": block.url})
    return out


def structure_spans(text: str) -> List[dict]:
    """Canonical inline span list for the shared fixture (M-427)."""
    out: List[dict] = []
    for sp in inline_spans(text):
        styles = [
            name
            for name, on in (("bold", sp.bold), ("italic", sp.italic), ("code", sp.code), ("strike", sp.strike))
            if on
        ]
        span: dict = {"text": sp.text, "styles": styles}
        if sp.link is not None:
            span["link"] = sp.link
        out.append(span)
    return out


def message_html(direction: str, text: Optional[str]) -> str:
    """One chat bubble: rendered body for agent messages, verbatim text for the user's own."""
    if not text:
        return ""
    side = "app" if direction == "app" else "node"
    # The user's own text is shown verbatim, matching the client: what a person typed must not be
    # reinterpreted as formatting.
    body = linkify(html.escape(text)).replace("\n", "<br>") if side == "app" else render(text)
    return f"<div class='m {side}'>{body}</div>"
