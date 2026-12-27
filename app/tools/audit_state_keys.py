#!/usr/bin/env python3
"""List every in-memory map that is keyed by a chat identity, and flag mixed keys.

Why this exists
---------------
The (node, profile) migration was done commit by commit, and each commit missed a map that was
read and written under different keys. Those miss silently: a map written with `profile` and read
with `"$node/$profile"` never yields a hit, so the feature simply does not appear (typing indicator,
withdraw, handoff progress) — or worse, two nodes' `default` share one entry (stream drafts,
desktop threads).

A key is one of:
  pair  — the expression names the node as well ("$node/$profile", convKey(a, b), hkey/mkey/pkey)
  bare  — the expression is a profile name alone (`profile`, `msg.profile`, `chatId`)
  other — a variable the script cannot classify (review by hand)

Usage: python3 tools/audit_state_keys.py [appRoot] [--strict]
       --strict exits 1 when any map mixes pair and bare keys (for wiring into release.sh once
       the known backlog below is empty).
"""
import glob
import os
import re
import sys
from pathlib import Path

APP = Path(sys.argv[1] if len(sys.argv) > 1 else ".")
STRICT = "--strict" in sys.argv[2:]

# Maps that are knowingly still profile-keyed. Empty: the desktop `threads` migration (the last
# entry) landed on 2026-10-27, so release.sh now runs this with --strict.
KNOWN: set = set()


def strip_comment(line: str) -> str:
    """Drop a trailing `//` comment so a doc line mentioning `typing[profile]` is not a site.

    Quote-aware: `http://` and "a//b" survive.
    """
    out = []
    quote = None
    i = 0
    while i < len(line):
        ch = line[i]
        if quote:
            if ch == quote and line[i - 1] != "\\":
                quote = None
        elif ch in "\"'":
            quote = ch
        elif ch == "/" and i + 1 < len(line) and line[i + 1] == "/":
            return "".join(out)
        out.append(ch)
        i += 1
    return "".join(out)

DECL = re.compile(r"\b(?:val|var)\s+(\w+)[^=\n]*=\s*[^\n]*?(?:mutableStateMapOf|mutableMapOf|ConcurrentHashMap)\b")
ACC = re.compile(r"\b(\w+)\s*\[\s*([^\]\n]{1,80})\s*\]")

rows = []
for path in sorted(glob.glob(str(APP / "**/*.kt"), recursive=True)):
    if "/test/" in path or "/build/" in path:
        continue
    lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    names = {m.group(1) for m in (DECL.search(l) for l in lines) if m}
    for name in sorted(names):
        sites = []
        in_block = False
        for i, raw in enumerate(lines, 1):
            stripped = raw.strip()
            # KDoc/block comments mention maps by name; they are not access sites.
            if in_block or stripped.startswith("/*") or stripped.startswith("*"):
                in_block = "*/" not in stripped
                continue
            line = strip_comment(raw)
            for m in ACC.finditer(line):
                if m.group(1) != name:
                    continue
                key = m.group(2).strip()
                if "$node" in key or "convKey" in key or re.search(r"\b(hkey|mkey|pkey)\b", key) or "it.node" in key:
                    sites.append((i, "pair"))
                elif re.fullmatch(r"profile|\w+\.profile|chatId|chat_id", key):
                    sites.append((i, "bare"))
                elif re.fullmatch(r"key|\w+Key", key):
                    sites.append((i, "other"))
        if not sites:
            continue
        bare = [i for i, k in sites if k == "bare"]
        pair = [i for i, k in sites if k == "pair"]
        flag = "MIXED" if bare and pair else ("BARE" if bare else "pair")
        rows.append((os.path.basename(path), name, len(bare), len(pair), flag, bare[:8]))

bad = 0
for f, name, nb, np_, flag, lines_ in sorted(rows, key=lambda r: (r[4] == "pair", r[0], r[1])):
    if flag == "pair":
        continue
    known = f + ":" + name in KNOWN
    bad += 0 if known else 1
    print("{:<22} {:<18} bare={:<2} pair={:<2} {:<6} {}{}  lines={}".format(
        f, name, nb, np_, flag, "", "(known backlog)" if known else "", lines_))

print("\nmaps with a chat key: {}   to fix: {}".format(len(rows), bad))
if STRICT and bad:
    sys.exit(1)
