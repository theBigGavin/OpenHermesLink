"""Unit checks for the share-page Markdown renderer.

Run: .venv/bin/python gw/tests/markdown_render_test.py

These assert the same behaviours the Android client's MarkdownTest covers, because the point of the
renderer is that a shared link looks like what the user saw in the chat.
"""

import importlib.util
import sys
from pathlib import Path

# Load the markdown module directly. It is a pure-string module; importing the package
# (hermeslink_gateway/__init__.py) drags in app.py + aiohttp for no reason, which made this
# renderer test need a full gateway venv. Same file, same behaviour, no web framework.
_MD_PATH = Path(__file__).resolve().parents[1] / "hermeslink_gateway" / "markdown.py"
_spec = importlib.util.spec_from_file_location("hermeslink_gateway.markdown", _MD_PATH)
_md = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = _md
_spec.loader.exec_module(_md)
render, message_html = _md.render, _md.message_html

# M-427: the shared cross-end fixture oracle (tools/markdown_fixtures/parity.py).
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "markdown_fixtures"))
import parity  # noqa: E402

FAILS = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(f"{'PASS' if cond else 'FAIL'}  {name}{(' — ' + detail) if detail else ''}")
    if not cond:
        FAILS.append(name)


def main() -> int:
    print("[1] headings / paragraphs")
    out = render("# 报告\n\n第一行\n第二行")
    check("h1 rendered", "<h1>报告</h1>" in out, out)
    check("lines joined into one paragraph", "<p>第一行 第二行</p>" in out, out)

    print("[2] lists")
    out = render("- 一\n- 二")
    check("bullets", out.count("<li>") == 2 and "<ul>" in out, out)
    out = render("1. 一\n2. 二")
    check("numbered", out.count("<li>") == 2 and "<ol>" in out, out)

    print("[3] table")
    src = "| 指标 | 值 |\n| --- | --- |\n| 企业 | 142 |\n| 吨数 | 91,253 |"
    out = render(src)
    check("thead cells", out.count("<th>") == 2, out)
    check("rows", out.count("<tr>") == 3, out)  # 1 header row + 2 body rows
    check("no raw pipes left", "| 指标 |" not in out, out)

    print("[4] fence with language, collapse for long code")
    out = render("```bash\nls -la\n**not bold**\n```")
    check("code block", '<div class="code">' in out and "<pre>" in out, out)
    check("language label", ">bash<" in out, out)
    check("markers inside code stay literal", "**not bold**" in out, out)
    long_code = "```python\n" + "\n".join(f"line{i}" for i in range(12)) + "\n```"
    out = render(long_code)
    check("long code collapses", "<details>" in out and "共 12 行" in out, out)

    print("[5] inline styles")
    out = render("**粗** *斜* `code` ~~删~~ [链](https://example.com)")
    check("bold", "<strong>粗</strong>" in out, out)
    check("italic", "<em>斜</em>" in out, out)
    check("code", "<code>code</code>" in out, out)
    check("strike", "<del>删</del>" in out, out)
    check("link", '<a href="https://example.com"' in out, out)

    print("[6] escaping / injection")
    out = render("<script>alert(1)</script> **x**")
    check("html escaped", "&lt;script&gt;" in out and "<script>" not in out, out)
    out = render("[x](javascript:alert(1))")
    check("javascript: not linked", "<a href=\"javascript" not in out, out)

    print("[7] quote and rule")
    out = render("> 引用\n\n---")
    check("blockquote", "<blockquote>" in out, out)
    check("rule", "<hr>" in out, out)

    print("[8] app messages stay verbatim")
    out = message_html("app", "**不该加粗**\n第二行")
    check("no <strong>", "<strong>" not in out, out)
    check("keeps line break", "<br>" in out, out)
    out = message_html("node", "**该加粗**")
    check("node message rendered", "<strong>该加粗</strong>" in out, out)

    print("[8b] a ```markdown fence is rendered, not shown as code")
    wrapped = "```markdown\n## 标题\n\n| a | b |\n| --- | --- |\n| 1 | 2 |\n```"
    out = render(wrapped)
    check("heading rendered", "<h2>标题</h2>" in out, out)
    check("table rendered", "<table>" in out, out)
    check("no code box", 'class="code"' not in out, out)

    print("[9] unterminated fence keeps the text")
    out = render("```\nline one\nline two")
    check("content kept", "line one" in out and "line two" in out, out)

    print("[10] bare URLs linkify (report §13-②)")
    out = render("见 https://example.com/a_b?x=1")
    check("https autolinked", '<a href="https://example.com/a_b?x=1"' in out, out)
    out = render("见 www.example.com 就行")
    check("www gets https", '<a href="https://www.example.com"' in out, out)
    out = render("见 https://example.com/path。完")
    check("chinese full stop stops the URL", '<a href="https://example.com/path"' in out, out)
    check("full stop stays text", "。完" in out, out)
    out = render("`https://example.com` 是代码")
    check(
        "code span URL not linked",
        "<code>https://example.com</code>" in out and '<a href="https://example.com"' not in out,
        out,
    )
    out = render("[链](https://example.com) 和 https://other.com")
    check("markdown link not double-wrapped", out.count('<a href="https://example.com"') == 1, out)
    check("bare url not double-wrapped", out.count('<a href="https://other.com"') == 1, out)
    out = message_html("app", "见 https://example.com **不加粗**")
    check("app bare URL linked", '<a href="https://example.com"' in out, out)
    check("app markdown stays verbatim", "**不加粗**" in out and "<strong>" not in out, out)

    # M-427: strong cross-end consistency. The shared fixture encodes the canonical parse
    # structure; the gateway renderer must reproduce it field by field (blocks + inline spans +
    # table column widths). Red readings name the first divergent leaf.
    print("[11] 跨端夹具强一致（M-427 · 与 Android/macOS 同一份 constructs.json）")
    constructs = parity.load_constructs()
    eq = 0
    for c in constructs:
        div = parity.compare_construct(c, _md.structure, _md.structure_spans)
        if div is None:
            eq += 1
        check(f"fixture {c['id']}", div is None, div or "")
    for c in constructs:
        if c["id"].startswith("table"):
            st = _md.structure(c["input"])[0]
            print(f"      widths {c['id']}: units={st['column_units']} widths={st['column_widths']}")
    print(f"      gateway fixture equal: {eq}/{len(constructs)}")

    print(f"\n{'✅ ALL PASS' if not FAILS else '❌ FAILURES: ' + ', '.join(FAILS)}")
    return 0 if not FAILS else 1


if __name__ == "__main__":
    raise SystemExit(main())
