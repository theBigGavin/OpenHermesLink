#!/usr/bin/env python3
"""End-to-end recall verification, run as ONE process on the emulator host.

Why one process: every adb call over ssh costs ~300ms, and the undo window is 60s. A script
that pays a round trip per tap burns the window and then reports a silent no-op that looks
exactly like a product bug. Here each adb call is local to the emulator host (~200ms), so the
whole send -> long-press -> withdraw sequence lands well inside the window.

Why it re-reads coordinates before every tap: the soft keyboard moves the input row, so a
coordinate captured before the keyboard opened silently taps empty space. An earlier run
"sent" nothing at all for exactly this reason.

Three independent witnesses are asserted, because any one alone can lie:
  1. the menu opened (Withdraw appears only after the long-press),
  2. the post-withdraw placeholder is on screen,
  3. the app's own outbox row reads `local_withdrawn` — the screen can only show an absence,
     while the store shows the state the withdrawal actually wrote.
"""
import re
import subprocess
import sys
import time

PKG = "cd.hermes.hermeslink"
TOKEN = "recallC"
H = 1080  # used only to sanity-check we are on the chat screen


def sh(*a):
    return subprocess.run(["adb"] + list(a), capture_output=True, text=True)


def dump():
    """Window XML. Dumped twice: one dump right after a state change can catch a spinner."""
    sh("shell", "uiautomator", "dump", "/sdcard/w.xml")
    for _ in range(3):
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


def find(xml, *, text=None, desc=None, cls=None, not_cls=None, max_w=None):
    for m in re.finditer(r"<node[^>]*>", xml):
        n = m.group(0)
        if text is not None and f'text="{text}"' not in n:
            continue
        if desc is not None and f'content-desc="{desc}"' not in n:
            continue
        if cls is not None and f'class="{cls}"' not in n:
            continue
        if not_cls is not None and f'class="{not_cls}"' in n:
            continue
        b = re.search(r'bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', n)
        if not b:
            continue
        # A chat bubble quoting the word "Send" also carries content-desc="Send", so an
        # unfiltered match taps a message instead of the button.
        if max_w is not None and int(b.group(3)) - int(b.group(1)) > max_w:
            continue
        return center(n)
    return None


def tap(pt, label):
    if not pt:
        print(f"  FAIL: no coordinates for {label}")
        return False
    print(f"  tap {label} {pt}")
    sh("shell", "input", "tap", str(pt[0]), str(pt[1]))
    return True


def outbox(token):
    q = ("run-as " + PKG + " sqlite3 databases/hermeslink.db \""
         "SELECT state||' attempts='||attemptCount FROM outbox WHERE text='" + token
         + "' ORDER BY createdAtMs DESC LIMIT 1;\"")
    return sh("shell", q).stdout.strip().replace("\r", "")


def labels(xml):
    return sorted(set(re.findall(r'text="([^"]{2,60})"', xml)))


def main():
    t0 = time.time()

    # ---- 1. focus the composer and type -----------------------------------
    xml = dump()
    field = find(xml, cls="android.widget.EditText")
    if not tap(field, "composer"):
        return 1
    time.sleep(1)
    sh("shell", "input", "text", TOKEN)
    time.sleep(1)

    # ---- 2. send, using the button's coordinates with the keyboard UP ------
    xml = dump()
    if not tap(find(xml, desc="Send", max_w=200), "send"):
        return 1
    time.sleep(2)

    # ---- 3. locate the fresh bubble (scroll to the bottom first) ----------
    for _ in range(3):
        sh("shell", "input", "swipe", "540", "1500", "540", "2200", "300")
        time.sleep(1)
    xml = dump()
    bubble = find(xml, text=TOKEN, not_cls="android.widget.EditText")
    print(f"[{time.time()-t0:.0f}s] bubble={bubble} outbox={outbox(TOKEN)}")
    if not bubble:
        print("  FAIL: no bubble; screen had:", labels(xml)[:14])
        return 1

    # the countdown proves the row is still withdrawable at this instant
    print("  countdown visible:", bool(re.search(r"Sending in \d+ s", xml)))

    # ---- 4. long-press -> recall menu ------------------------------------
    sh("shell", "input", "swipe", str(bubble[0]), str(bubble[1]),
       str(bubble[0]), str(bubble[1]), "900")
    time.sleep(2)
    xml = dump()
    item = find(xml, text="Withdraw")
    print(f"[{time.time()-t0:.0f}s] menu Withdraw={item}")
    if not item:
        print("  FAIL: long-press did not open the menu; screen had:", labels(xml)[:16])
        return 1

    # ---- 5. withdraw -------------------------------------------------------
    sh("shell", "input", "tap", str(item[0]), str(item[1]))
    time.sleep(2)

    # ---- 6. assert all three witnesses ------------------------------------
    xml = dump()
    ls = labels(xml)
    placeholder = [l for l in ls if re.search(r"withdrew|撤回", l, re.I)]
    again = [l for l in ls if re.search(r"edit again|重新编辑", l, re.I)]
    state = outbox(TOKEN)
    print(f"[{time.time()-t0:.0f}s] placeholder={placeholder} reedit={again}")
    print(f"[{time.time()-t0:.0f}s] outbox={state}")

    ok = bool(placeholder) and bool(again) and "local_withdrawn" in state
    print("RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())