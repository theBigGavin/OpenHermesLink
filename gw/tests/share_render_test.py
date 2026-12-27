"""Unit checks for the share-page render helpers (report §13-① A/C + §9-3 parity).

Run: .venv/bin/python gw/tests/share_render_test.py

The share page used to render text only. These assert the quote header, the deleted placeholder and
the multi-attachment rendering that the Android client already has — the point of a share link is
that it looks like what the user saw.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from hermeslink_gateway.app import _share_quote, _attachments_html  # noqa: E402
from hermeslink_gateway.markdown import preview  # noqa: E402

FAILS = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(f"{'PASS' if cond else 'FAIL'}  {name}{(' — ' + detail) if detail else ''}")
    if not cond:
        FAILS.append(name)


def main() -> int:
    print("[1] quote header names the parent and shows an excerpt")
    rows = [
        {"seq": 1, "msg_id": "app-1", "direction": "app", "text": "你好", "meta": None},
        {"seq": 2, "msg_id": "n-abc", "direction": "node", "text": "答复", "reply_to": "app-1", "meta": None},
    ]
    out = _share_quote(rows[1], rows, "default")
    check("parent is '你' (app)", '<span class="who">你</span>' in out, out)
    check("excerpt is the parent text", "你好" in out, out)
    check("excerpt is not the reply text", "答复" not in out, out)

    print("[2] seq:<n> anchor resolves an id-less agent row")
    rows2 = [
        {"seq": 10, "msg_id": None, "direction": "node", "text": "原文", "meta": None},
        {"seq": 11, "msg_id": "n-x", "direction": "node", "text": "回复", "reply_to": "seq:10", "meta": None},
    ]
    out = _share_quote(rows2[1], rows2, "default")
    check("seq anchor resolves", '<span class="who">default</span>' in out and "原文" in out, out)

    print("[3] deleted parent shows the placeholder")
    rows3 = [
        {"seq": 1, "msg_id": "app-1", "direction": "app", "text": "已删", "meta": {"deleted": True}},
        {"seq": 2, "msg_id": "n-x", "direction": "node", "text": "回复", "reply_to": "app-1", "meta": None},
    ]
    out = _share_quote(rows3[1], rows3, "default")
    check("deleted placeholder", "这条消息已删除" in out, out)

    print("[4] parent outside the share is omitted (no dangling header)")
    out = _share_quote(rows2[1], [rows2[1]], "default")
    check("omitted", out == "", repr(out))

    print("[5] attachments split pictures from files")
    atts = [
        {"media_id": "m1", "uri": "/m/m1", "mime": "image/png", "name": "a.png", "size": 100},
        {"media_id": "m2", "uri": "/m/m2", "mime": "application/pdf", "name": "b.pdf", "size": 2048},
    ]
    out = _attachments_html(atts)
    check("image in a grid", "class='imgs'" in out and "src='/m/m1'" in out, out)
    check("file is a link row", "b.pdf" in out and "href='/m/m2'" in out, out)
    check("size formatted", "2.0 KB" in out, out)

    print("[6] preview flattens markdown for the quote excerpt")
    check("markup stripped", preview("**粗** [链](https://x.com)") == "粗 链", preview("**粗** [链](https://x.com)"))

    print(f"\n{'✅ ALL PASS' if not FAILS else '❌ FAILURES: ' + ', '.join(FAILS)}")
    return 0 if not FAILS else 1


if __name__ == "__main__":
    raise SystemExit(main())
