#!/usr/bin/env python3
"""Tap 「Edit again」 and assert the withdrawn text lands back in the composer.

The trap this avoids: a message the *user* sent can contain the literal words 「Edit again」
or 「You withdrew a message」, and those paragraphs are indistinguishable from the real
control by text alone. The real control is a short clickable label; a quoted paragraph is
tall and not clickable. Filter on height and clickability, never on text alone.

Same rule as the earlier runs: dump -> compute -> tap, all in one process, because the
keyboard moving the input row invalidates any coordinate captured earlier.
"""
import re
import subprocess
import sys
import time


def sh(*a):
    return subprocess.run(["adb"] + list(a), capture_output=True, text=True)


def dump():
    sh("shell", "uiautomator", "dump", "/sdcard/w.xml")
    for _ in range(3):
        out = sh("shell", "cat", "/sdcard/w.xml").stdout.replace("\r", "")
        if "<node" in out:
            return out
        time.sleep(1)
    return ""


def nodes(xml):
    return [m.group(0) for m in re.finditer(r"<node[^>]*>", xml)]


def bounds(n):
    b = re.search(r'bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', n)
    return tuple(map(int, b.groups())) if b else None


def main():
    xml = dump()
    want = sys.argv[1] if len(sys.argv) > 1 else "Edit again"
    expect = sys.argv[2] if len(sys.argv) > 2 else None

    cands = []
    for n in nodes(xml):
        if 'text="%s"' % want not in n:
            continue
        bb = bounds(n)
        if not bb:
            continue
        x1, y1, x2, y2 = bb
        clickable = (re.search(r'clickable="(\w+)"', n) or [None, "?"])[1]
        cands.append(((x1 + x2) // 2, (y1 + y2) // 2, y2 - y1, clickable))

    print("candidates:", cands)
    real = [c for c in cands if c[2] < 80 and c[3] == "true"] or \
           [c for c in cands if c[2] < 80]
    if not real:
        print("FAIL: no short label matching %r" % want)
        return 1
    pt = real[0][:2]
    print("tapping", pt)
    sh("shell", "input", "tap", str(pt[0]), str(pt[1]))
    time.sleep(2)

    xml = dump()
    field = [n for n in nodes(xml) if "android.widget.EditText" in n]
    if not field:
        print("FAIL: no composer")
        return 1
    m = re.search(r'text="([^"]*)"', field[0])
    val = m.group(1) if m else ""
    print("composer value:", repr(val))

    if expect is not None:
        ok = val.strip() == expect
        print("expected:", repr(expect))
        print("RESULT:", "PASS" if ok else "FAIL")
        return 0 if ok else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())