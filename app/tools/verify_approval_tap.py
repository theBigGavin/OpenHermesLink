#!/usr/bin/env python3
"""Tap the approval card's 允许一次 button on the emulator and verify the resolved state.

The card arrives by push, so the chat only needs to be open; we scroll to the bottom to be
sure the newest row is on screen, then tap by label (labels are the reliable anchor, not
coordinates — see android-emulator-verification).
"""
import re
import subprocess
import sys
import time


def sh(*a):
    return subprocess.run(["adb"] + list(a), capture_output=True, text=True)


def dump():
    sh("shell", "uiautomator", "dump", "/sdcard/d.xml")
    for _ in range(3):
        out = sh("shell", "cat", "/sdcard/d.xml").stdout.replace("\r", "")
        if "<node" in out:
            return out
        time.sleep(1)
    return ""


def main() -> int:
    for _ in range(2):
        sh("shell", "input", "swipe", "540", "1500", "540", "2200", "300")
        time.sleep(1)
    xml = dump()
    cards = re.findall(r'text="[^"]*rm -rf[^"]*"', xml)
    print("cards visible:", len(cards))
    m = re.search(r'text="允许一次"[^>]*bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', xml)
    if not m:
        print("NO BUTTON; tail:", re.findall(r'text="([^"]{2,30})"', xml)[-10:])
        return 1
    x1, y1, x2, y2 = map(int, m.groups())
    sh("shell", "input", "tap", str((x1 + x2) // 2), str((y1 + y2) // 2))
    print("tapped 允许一次")
    time.sleep(3)
    xml = dump()
    resolved = [t for t in re.findall(r'text="([^"]{2,40})"', xml)
                if "已处理" in t or "Resolved" in t]
    print("resolved state on screen:", resolved)
    return 0


if __name__ == "__main__":
    sys.exit(main())