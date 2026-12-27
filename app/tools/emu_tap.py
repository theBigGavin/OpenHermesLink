#!/usr/bin/env python3
"""Tap / read the HermesLink app by TEXT, over adb — no coordinates to guess.

    python3 app/tools/emu_tap.py dump                 # list text-bearing nodes with centres
    python3 app/tools/emu_tap.py tap "简体中文"        # tap the node whose text matches
    python3 app/tools/emu_tap.py text                 # print all visible text, one per line
    python3 app/tools/emu_tap.py shot /tmp/x.png      # screencap to a local file

Coordinates drift between builds (a new row moves everything), so the UI is addressed by
label instead of pixels. The app token is never printed: dumps are scrubbed with the value
from the gateway env file.
"""

from __future__ import annotations

import html
import re
import os
import subprocess
import sys
from pathlib import Path

HOST = os.environ.get("ADB_HOST", "user@host")
ENV = Path("/home/user/.hermes/hermeslink-gw.env")
REMOTE = "export PATH=$HOME/android-sdk/platform-tools:$PATH;"


def secret() -> str:
    for line in ENV.read_text().splitlines():
        if line.startswith("HERMESLINK_APP_TOKEN="):
            return line.split("=", 1)[1].strip()
    return ""


def ssh(script: str, timeout: int = 120) -> str:
    res = subprocess.run(
        ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no", HOST, f"{REMOTE} {script}"],
        capture_output=True, text=True, timeout=timeout,
    )
    return (res.stdout + res.stderr).replace(secret(), "<REDACTED>")


def nodes() -> list[tuple[str, str, int, int]]:
    xml = ssh("adb shell uiautomator dump /sdcard/t.xml >/dev/null 2>&1; adb shell cat /sdcard/t.xml")
    out = []
    for m in re.finditer(r"<node[^>]*>", xml):
        tag = m.group(0)
        text = re.search(r'text="([^"]*)"', tag)
        desc = re.search(r'content-desc="([^"]*)"', tag)
        bounds = re.search(r'bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', tag)
        if not bounds:
            continue
        # uiautomator escapes entities ("Save &amp; test"), so unescape before matching
        label = html.unescape((text.group(1) if text else "") or (desc.group(1) if desc else ""))
        x1, y1, x2, y2 = map(int, bounds.groups())
        out.append((label, tag, (x1 + x2) // 2, (y1 + y2) // 2))
    return out


def main() -> int:
    # Piping into `head`/`tail` closes stdout early; a traceback there is noise, not a bug.
    try:
        return _main()
    except BrokenPipeError:
        return 0


def _main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    cmd = sys.argv[1]

    if cmd == "dump":
        for label, tag, cx, cy in nodes():
            if label.strip():
                kind = "EditText" if "EditText" in tag else ("Button" if "Button" in tag else "")
                print(f"{cx:4d},{cy:4d}  {kind:8s} {label[:50]!r}")
        return 0

    if cmd == "text":
        for label, _tag, _cx, _cy in nodes():
            if label.strip():
                print(label[:80].replace("\n", " "))
        return 0

    if cmd == "tap":
        want = " ".join(sys.argv[2:])
        for label, _tag, cx, cy in nodes():
            if label.strip() == want or want in label:
                print(f"tap {want!r} at {cx},{cy}")
                ssh(f"adb shell input tap {cx} {cy}")
                return 0
        print(f"no node matching {want!r}")
        return 1

    if cmd == "shot":
        target = sys.argv[2] if len(sys.argv) > 2 else "/tmp/shot.png"
        subprocess.run(
            ["ssh", "-o", "BatchMode=yes", HOST, f"{REMOTE} adb exec-out screencap -p > /tmp/_shot.png"],
            check=False, timeout=120,
        )
        subprocess.run(
            ["scp", "-o", "BatchMode=yes", f"{HOST}:/tmp/_shot.png", target],
            check=False, timeout=120,
        )
        print(f"saved {target} ({Path(target).stat().st_size} bytes)" if Path(target).exists() else "capture failed")
        return 0

    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
