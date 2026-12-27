#!/usr/bin/env python3
"""把 bob 原型打成单文件网页小程序。

网关的网页小程序端点只下发 `<web_apps_dir>/<slug>/index.html`（不服务同目录的 css/js），
所以原型必须以单文件发布。源文件仍拆成 html + css，便于本地编辑；这个脚本负责内联。

    .venv/bin/python tools/bob_proto_build.py
    → miniapps/web/bobproto/index.html   （手机打开 https://gateway.example.com/miniapp/bobproto/）
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "docs" / "bob-prototype"
OUT = ROOT / "miniapps" / "web" / "bobproto" / "index.html"


def main() -> int:
    html = (SRC / "index.html").read_text()
    css = (SRC / "proto.css").read_text()
    # 内联样式，并去掉原来的 <link>
    html = re.sub(r'<link rel="stylesheet" href="proto.css">', f"<style>\n{css}\n</style>", html)

    # 手机上不需要 392dp 的固定壳：按视口缩放居中 + 底部场景切换条
    html = html.replace(
        '<div class="phone" id="phone">',
        '<div style="display:flex;justify-content:center;padding:0 0 44px">'
        '<div class="phone" id="phone" style="transform-origin:top center;zoom:var(--zoom,1)">',
    )
    bar = """
<div id="sw" style="position:fixed;left:0;right:0;bottom:0;display:flex;gap:6px;padding:8px;
  background:#111;z-index:200;font:12px sans-serif">
  <a href="?scene=idle"    style="color:#9fe08a;text-decoration:none;padding:4px 8px;border:1px solid #333;border-radius:6px">常驻灯</a>
  <a href="?scene=hold"    style="color:#9fe08a;text-decoration:none;padding:4px 8px;border:1px solid #333;border-radius:6px">长按环</a>
  <a href="?scene=handoff" style="color:#9fe08a;text-decoration:none;padding:4px 8px;border:1px solid #333;border-radius:6px">交接</a>
  <a href="?scene=suggest" style="color:#9fe08a;text-decoration:none;padding:4px 8px;border:1px solid #333;border-radius:6px">建议</a>
  <a href="?scene=fan"     style="color:#9fe08a;text-decoration:none;padding:4px 8px;border:1px solid #333;border-radius:6px">扇出</a>
  <a href="?scene=dock"    style="color:#9fe08a;text-decoration:none;padding:4px 8px;border:1px solid #333;border-radius:6px">最低态</a>
</div>
"""
    html = html.replace("</body>", bar + "</body>")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(html)
    print(f"{OUT} · {len(html)} chars")
    return 0


if __name__ == "__main__":
    sys.exit(main())
