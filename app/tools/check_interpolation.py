#!/usr/bin/env python3
"""Refuse to ship a Kotlin string that meant to interpolate and does not.

Why this exists
---------------
A template written as DOLLAR-BRACE-QUOTE-DOLLAR-QUOTE-BRACE looks like interpolation and is not:
the inner `'$'` emits a literal dollar sign, so the runtime key is the eleven-character text
`${it.node}`. That shipped in commit dcf56cf (the (node, profile) read-cursor migration), where
it made every unread recount start from cursor 0 — the badge counted every agent message ever and
only cleared on a second open (owner, 2026-10-27: "已读又需要两次进入聊天窗口了").

The mistake is invisible in review (the line reads correctly) and compiles fine, so the only
reliable defence is a check: that escape inside a Kotlin source file is always either dead code
or a bug, never what the author wanted.

Usage: python3 tools/check_interpolation.py [appRoot]   (default: the cwd)
"""
import sys
from pathlib import Path

APP = Path(sys.argv[1] if len(sys.argv) > 1 else ".")
ROOTS = [APP / "app/src", APP / "shared/src"]   # desktop/ 已移出仓库（Compose 版 Legacy）
BAD = "${'$'}"

hits = []
for root in ROOTS:
    if not root.exists():
        continue
    for path in root.rglob("*.kt"):
        text = path.read_text(encoding="utf-8", errors="replace")
        for n, line in enumerate(text.splitlines(), 1):
            if BAD in line:
                hits.append((path.relative_to(APP), n, line.strip()[:110]))

if hits:
    for rel, n, line in hits:
        print("FAIL  {}:{}  {}".format(rel, n, line))
    print("\n{} escaped interpolation(s): write the template directly, "
          "without the quoted-dollar escape.".format(len(hits)))
    sys.exit(1)

print("PASS  no escaped interpolations in Kotlin sources")
