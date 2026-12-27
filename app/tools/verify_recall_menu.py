#!/usr/bin/env python3
"""Long-press the pending bubble and withdraw it — the second half of the recall flow.

Split from verify_recall.py only because the first half has already been run and the 60s
window is the scarce resource: this script starts at the long-press, re-reading the bubble
coordinates from a fresh dump (the row scrolls, so any coordinate from before the send is
wrong).

Asserts against three independent witnesses, because any one of them alone can lie:
  1. the menu opened (a DropdownMenu node exists after a 900ms zero-length swipe),
  2. the post-withdraw placeholder text is on screen,
  3. the app's own outbox row reads `local_withdrawn` — the screen only shows an absence,
     while the store shows the state the withdrawal actually wrote.
"""
import re
import subprocess
import sys
import time

PKG = "cd.hermes.hermeslink"
TOKEN = "withdrawB"


def sh(*a):
    return subprocess.run(["adb"] + list(a), capture_output=True, text=True)


def dump():
    sh("shell", "uiautomator", "dump", "/sdcard/w.xml")
    for _ in range(2):
        out = sh("shell", "cat", "/sdcard/w.xml").stdout.replace("\r", "")
        if "<node" in out:
            return out
        time.sleep(1)
    return ""


def center(node):
    b = re.search(r'bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', node)
    if not b:
        return None
    x1, y1, x2, y2 = map(int, b.groups())
    return (x1 + x2) // 2, (y1 + y2) // 2


def find(xml, *, text=None, desc=None, not_cls=None):
    for m in re.finditer(r"<node[^>]*>", xml):
        n = m.group(0)
        if text is not None and f'text="{text}"' not in n:
            continue
        if desc is not None and f'content-desc="{desc}"' not in n:
            continue
        if not_cls is not None and f'class="{not_cls}"' in n:
            continue
        c = center(n)
        if c:
            return c
    return None


def outbox(token):
    q = ("run-as " + PKG + " sqlite3 databases/hermeslink.db \""
         "SELECT state,attemptCount FROM outbox WHERE text='" + token
         + "' ORDER BY createdAtMs DESC LIMIT 1;\"")
    return sh("shell", q).stdout.strip()


def main():
    print("BEFORE outbox:", outbox(TOKEN))
    xml = dump()
    bubble = find(xml, text=TOKEN, not_cls="android.widget.EditText")
    print("bubble at", bubble)
    if not bubble:
        labels = sorted(set(re.findall(r'text="([^"]{1,32})"', xml)))
        print("screen texts:", labels[:14])
        return 1

    sh("shell", "input", "swipe", str(bubble[0]), str(bubble[1]),
       str(bubble[0]), str(bubble[1]), "900")
    time.sleep(2)

    xml = dump()
    items = sorted(set(re.findall(r'text="([^"]{2,28})"', xml)))
    print("MENU:", [i for i in items if re.search(r"withdraw|retry", i, re.I)])
    item = find(xml, text="Withdraw")
    if not item:
        print("FAIL: no Withdraw item — long-press did not open the menu")
        print("screen texts:", items[:16])
        return 1

    sh("shell", "input", "tap", str(item[0]), str(item[1]))
    time.sleep(2)

    xml = dump()
    labels = set(re.findall(r'text="([^"]{2,60})"', xml))
    placeholder = sorted(l for l in labels if re.search(r"withdrew|撤回", l, re.I))
    again = sorted(l for l in labels if re.search(r"edit again|重新编辑", l, re.I))
    state = outbox(TOKEN)
    print("AFTER screen: placeholder=", placeholder, " reedit=", again)
    print("AFTER outbox:", state)
    ok = bool(placeholder) and bool(again) and "local_withdrawn" in state
    print("RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())