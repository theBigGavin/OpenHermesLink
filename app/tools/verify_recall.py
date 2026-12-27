#!/usr/bin/env python3
"""Drive the withdraw flow on the emulator in ONE process (no per-step ssh round trip).

Each adb call costs ~200-400ms over ssh; a 60s undo window does not survive a script that
pays a round trip per tap. Everything here runs locally on the remote host, so the whole
send -> long-press -> withdraw sequence lands well inside the window.

Coordinates are re-read from a fresh uiautomator dump before every tap: the soft keyboard
moving the input row invalidated the previous reading, and a stale coordinate silently taps
empty space (which is what made an earlier run "send" nothing at all).
"""
import re
import subprocess
import sys
import time

PKG = "cd.hermes.hermeslink"
TOKEN = "withdrawB"
ADB = ["adb"]


def sh(*args, **kw):
    return subprocess.run(ADB + list(args), capture_output=True, text=True, **kw)


def dump():
    """Returns the current window XML. Dumped twice for async state, per the skill's rule."""
    sh("shell", "uiautomator", "dump", "/sdcard/w.xml")
    for _ in range(2):
        out = sh("shell", "cat", "/sdcard/w.xml").stdout.replace("\r", "")
        if "<node" in out:
            return out
        time.sleep(1)
    return ""


def nodes(xml):
    for m in re.finditer(r"<node[^>]*>", xml):
        yield m.group(0)


def center(node):
    b = re.search(r'bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', node)
    if not b:
        return None
    x1, y1, x2, y2 = map(int, b.groups())
    return (x1 + x2) // 2, (y1 + y2) // 2


def find(xml, *, desc=None, text=None, exact_text=True, cls=None, not_cls=None, max_w=None):
    """First node matching the given attributes; returns its centre.

    `max_w` guards against the classic trap: a chat bubble quoting the word "Send" also
    carries content-desc="Send", so an unfiltered match taps the wrong thing entirely.
    """
    for n in nodes(xml):
        if desc is not None and f'content-desc="{desc}"' not in n:
            continue
        if text is not None:
            if exact_text:
                if f'text="{text}"' not in n:
                    continue
            elif text not in n:
                continue
        if cls is not None and f'class="{cls}"' not in n:
            continue
        if not_cls is not None and f'class="{not_cls}"' in n:
            continue
        b = re.search(r'bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', n)
        if not b:
            continue
        w = int(b.group(3)) - int(b.group(1))
        if max_w is not None and w > max_w:
            continue
        return center(n)
    return None


def tap(pt, label):
    if not pt:
        print(f"FAIL: no coordinates for {label}")
        return False
    print(f"tap {label} at {pt}")
    sh("shell", "input", "tap", str(pt[0]), str(pt[1]))
    return True


def outbox_state(token):
    q = (
        "run-as " + PKG + " sqlite3 databases/hermeslink.db "
        '"SELECT state,text FROM outbox WHERE text=\'' + token + "\' ORDER BY createdAtMs DESC LIMIT 1;"
    )
    return sh("shell", q).stdout.strip()


def main():
    xml = dump()

    # --- send ---------------------------------------------------------------
    # The text is already in the box from a previous step; close the IME first so the
    # Send button is actually on screen instead of hidden behind the keyboard.
    sh("shell", "input", "keyevent", "111")
    time.sleep(2)
    xml = dump()
    if not tap(find(xml, desc="Send", max_w=200), "send"):
        return 1
    time.sleep(2)

    xml = dump()
    bubble = find(xml, text=TOKEN, not_cls="android.widget.EditText")
    print("bubble at", bubble)
    if not bubble:
        print("FAIL: no bubble after send")
        print([t for t in re.findall(r'text="([^"]{1,30})"', xml)][:12])
        return 1

    # --- long-press opens the recall menu ----------------------------------
    sh("shell", "input", "swipe", str(bubble[0]), str(bubble[1]),
       str(bubble[0]), str(bubble[1]), "900")
    time.sleep(2)
    xml = dump()
    labels = sorted(set(re.findall(r'text="([^"]{2,28})"', xml)))
    print("MENU ITEMS:", [l for l in labels if re.search(r"withdraw|retry", l, re.I)])
    if not any(re.search(r"withdraw", l, re.I) for l in labels):
        print("FAIL: long-press did not open the recall menu")
        return 1

    if not tap(find(xml, text="Withdraw", exact_text=True), "withdraw"):
        return 1
    time.sleep(2)

    # --- assert ------------------------------------------------------------
    xml = dump()
    labels = set(re.findall(r'text="([^"]{2,60})"', xml))
    placeholder = [l for l in labels if re.search(r"withdrew a message|撤回", l, re.I)]
    again = [l for l in labels if re.search(r"edit again|重新编辑", l, re.I)]
    print("AFTER: placeholder=", placeholder, "reedit=", again)
    print("OUTBOX:", outbox_state(TOKEN))
    ok = bool(placeholder) and bool(again)
    print("RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())