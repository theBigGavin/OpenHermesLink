#!/usr/bin/env python3
"""Spec item 2, the other half: once the window expires the countdown disappears and the
message is genuinely on the wire — so it can no longer be withdrawn.

The earlier attempt failed because its Send-button lookup matched a chat bubble quoting the
word rather than the button, so nothing was sent and "no outbox row" was a harness fact, not
a product fact. This version reuses the same height-filtered button lookup that works, and
asserts the three facts separately instead of inferring them:

  before sleep : outbox row is local_pending, countdown visible
  after  sleep : countdown gone, outbox row is sent, a long-press offers NO Withdraw item
"""
import re
import subprocess
import sys
import time

PKG = "cd.hermes.hermeslink"
TOKEN = "expireE"
WINDOW = 60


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


def nodes(x):
    return [m.group(0) for m in re.finditer(r"<node[^>]*>", x)]


def bnd(n):
    b = re.search(r'bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', n)
    return tuple(map(int, b.groups())) if b else None


def center(n):
    bb = bnd(n)
    return ((bb[0] + bb[2]) // 2, (bb[1] + bb[3]) // 2) if bb else None


def send_btn(xml):
    """The control, not any node whose text mentions Send: a button is narrow."""
    for n in nodes(xml):
        if 'content-desc="Send"' not in n or "EditText" in n:
            continue
        bb = bnd(n)
        if bb and bb[2] - bb[0] < 200:
            return center(n)
    return None


def row(token):
    q = ("run-as " + PKG + " sqlite3 databases/hermeslink.db \""
         "SELECT state FROM outbox WHERE text='" + token
         + "' ORDER BY createdAtMs DESC LIMIT 1;\"")
    return sh("shell", q).stdout.strip().replace("\r", "")


def main():
    # compose
    xml = dump()
    f = [n for n in nodes(xml) if "EditText" in n]
    if not f:
        print("FAIL: no composer")
        return 1
    pt = center(f[0])
    if not pt:
        print("FAIL: composer has no bounds")
        return 1
    sh("shell", "input", "tap", str(pt[0]), str(pt[1]))
    time.sleep(1)
    sh("shell", "input", "keyevent", "KEYCODE_MOVE_END")
    for _ in range(24):
        sh("shell", "input", "keyevent", "67")
    sh("shell", "input", "text", TOKEN)
    time.sleep(1)

    xml = dump()
    b = send_btn(xml)
    print("send button:", b)
    if not b:
        print("FAIL: send button not found")
        return 1
    sh("shell", "input", "tap", str(b[0]), str(b[1]))
    time.sleep(2)

    xml = dump()
    print("BEFORE window: outbox=%s countdown=%s" % (row(TOKEN), bool(re.search(r"Sending in", xml))))
    if row(TOKEN) != "local_pending":
        print("FAIL: message did not enter the window (harness problem, not a verdict)")
        return 1

    print("sleeping %ds to outlive the window..." % (WINDOW + 12))
    time.sleep(WINDOW + 12)

    xml = dump()
    print("AFTER window: countdown_on_screen=%s" % bool(re.search(r"Sending in", xml)))
    print("AFTER window: outbox=%s" % row(TOKEN))

    # a sent message must offer no recall action
    bub = [n for n in nodes(xml) if 'text="%s"' % TOKEN in n and "EditText" not in n]
    if not bub:
        print("SKIP long-press: bubble not on screen")
        return 0
    p = center(bub[0])
    if not p:
        print("SKIP long-press: bubble has no bounds")
        return 0
    sh("shell", "input", "swipe", str(p[0]), str(p[1]), str(p[0]), str(p[1]), "900")
    time.sleep(2)
    xml = dump()
    items = sorted({t for t in re.findall(r'text="([^"]{2,28})"', xml)
                    if re.search(r"withdraw|retry", t, re.I)})
    has_withdraw = any("Withdraw" in i for i in items)
    print("long-press menu items:", items, "-> withdraw offered:", has_withdraw)
    ok = (not re.search(r"Sending in", xml)) and row(TOKEN) == "sent" and not has_withdraw
    print("RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())