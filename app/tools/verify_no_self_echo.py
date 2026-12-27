#!/usr/bin/env python3
"""Self-echo regression: the device that pressed send must NOT receive its own message back.

Before the client_id fix the gateway broadcast an app's send to every app client including the
sender, so the phone rendered the message twice (socket copy + its own outbox row) until the
POST returned. This sends one message and counts the token's bubbles each second: a healthy run
never exceeds 1.
"""
import re
import subprocess
import sys
import time

TOKEN = "echoNoSelf1"


def sh(*a):
    return subprocess.run(["adb"] + list(a), capture_output=True, text=True)


def dump():
    sh("shell", "uiautomator", "dump", "/sdcard/es.xml")
    for _ in range(3):
        out = sh("shell", "cat", "/sdcard/es.xml").stdout.replace("\r", "")
        if "<node" in out:
            return out
        time.sleep(1)
    return ""


def center(node):
    b = re.search(r'bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', node)
    return (int(b.group(1)) + int(b.group(3))) // 2, (int(b.group(2)) + int(b.group(4))) // 2 if b else None


def main() -> int:
    xml = dump()
    m = re.search(r'text="default"[^>]*bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', xml)
    if m is not None:
        sh("shell", "input", "tap", *map(str, center(m.group(0))))
        time.sleep(3)
    xml = dump()
    field = [n.group(0) for n in re.finditer(r"<node[^>]*>", xml) if "EditText" in n.group(0)]
    pt = center(field[0])
    if pt is None:
        print("FAIL: composer has no bounds")
        return 1
    sh("shell", "input", "tap", *map(str, pt))
    time.sleep(1)
    # Confirm focus/typing landed before sending — a stale tap here silently sends nothing.
    sh("shell", "input", "text", TOKEN)
    time.sleep(1)
    xml = dump()
    field = [n.group(0) for n in re.finditer(r"<node[^>]*>", xml) if "EditText" in n.group(0)]
    tm = re.search(r'text="([^"]*)"', field[0])
    typed = tm.group(1) if tm else ""
    print("field bounds:", field[0][:60])
    print("composer holds:", repr(typed))
    if TOKEN not in typed:
        print("FAIL: typing did not land; aborting rather than measuring nothing")
        return 1
    for n in re.finditer(r"<node[^>]*>", xml):
        s = n.group(0)
        if 'content-desc="Send"' in s and "EditText" not in s:
            b = re.search(r'bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', s)
            if b and int(b.group(3)) - int(b.group(1)) < 200:
                sh("shell", "input", "tap", *map(str, ((int(b.group(1)) + int(b.group(3))) // 2,
                                                      (int(b.group(2)) + int(b.group(4))) // 2)))
                break
    worst = 0
    for i in range(8):
        time.sleep(1)
        n = len(re.findall('text="%s"' % TOKEN, dump()))
        worst = max(worst, n)
        print("t+%ds: bubbles=%d" % (i + 1, n))
    print("RESULT:", "PASS (no self-echo)" if worst <= 1 else "FAIL (duplicate bubble seen)")
    return 0 if worst <= 1 else 1


if __name__ == "__main__":
    sys.exit(main())