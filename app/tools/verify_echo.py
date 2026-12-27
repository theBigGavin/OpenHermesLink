#!/usr/bin/env python3
"""Send one message from the emulator and watch for the self-echo double-bubble.

The gateway echoes an app's own message back to every app client (that is what makes a send
from the phone show up on a tablet). The sender must swallow its own echo; this counts how
many bubbles carry the token each second, so a duplicate is a count > 1, not a feeling.
"""
import re
import subprocess
import sys
import time

TOKEN = "echoWatch1"


def sh(*a):
    return subprocess.run(["adb"] + list(a), capture_output=True, text=True)


def dump():
    sh("shell", "uiautomator", "dump", "/sdcard/ec.xml")
    for _ in range(3):
        out = sh("shell", "cat", "/sdcard/ec.xml").stdout.replace("\r", "")
        if "<node" in out:
            return out
        time.sleep(1)
    return ""


def center(bb):
    return (bb[0] + bb[2]) // 2, (bb[1] + bb[3]) // 2


def bounds_of(node):
    m = re.search(r'bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', node)
    return tuple(map(int, m.groups())) if m else None


def main() -> int:
    xml = dump()
    m = re.search(r'text="default"[^>]*bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', xml)
    if m:
        sh("shell", "input", "tap", *map(str, center(tuple(map(int, m.groups())))))
        time.sleep(3)
    xml = dump()
    field = [n.group(0) for n in re.finditer(r"<node[^>]*>", xml) if "EditText" in n.group(0)]
    sh("shell", "input", "tap", *map(str, center(bounds_of(field[0]))))
    time.sleep(1)
    sh("shell", "input", "keyevent", "KEYCODE_MOVE_END")
    for _ in range(24):
        sh("shell", "input", "keyevent", "67")
    sh("shell", "input", "text", TOKEN)
    time.sleep(1)
    xml = dump()
    for n in re.finditer(r"<node[^>]*>", xml):
        s = n.group(0)
        if 'content-desc="Send"' in s and "EditText" not in s:
            bb = bounds_of(s)
            if bb and bb[2] - bb[0] < 200:
                sh("shell", "input", "tap", *map(str, center(bb)))
                break
    for i in range(8):
        time.sleep(1)
        xml = dump()
        n = len(re.findall('text="%s"' % TOKEN, xml))
        cd = re.findall(r"text=" + r'"Sending in [0-9]+ s"', xml)
        print("t+%ds: bubbles=%d countdown=%s" % (i + 1, n, cd))
    return 0


if __name__ == "__main__":
    sys.exit(main())