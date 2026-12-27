#!/usr/bin/env python3
"""Prove that a message still inside its undo window survives a process death unsent.

The bug this guards: `resumeOnStart()` used to move every `LOCAL_PENDING` row straight to
`SENDING` and dispatch it. Force-stopping the app (routine on Android: task swipe, low-memory
kill, OS update) therefore **sent** messages the user could still have withdrawn, and the
window was gone the moment the row left that state — the opposite of what AGENTS §11.10
promises.

Sequence, all from one process on the emulator host (an ssh round trip per adb call costs
~300ms, and the window is only 60s):

  1. type a token in the composer and tap Send
  2. read the outbox: the row must be `local_pending`
  3. `am force-stop` — the process dies with the row still in its window
  4. relaunch the activity, which runs `initOutbox()` → `resumeOnStart()`
  5. assert the row is *still* `local_pending` and that nothing reached `messages`
     (that table only gets a row after a successful POST)

Exit 0 = PASS. Cleanup always force-stops the app and deletes the probe row.
"""
import re
import subprocess
import sys
import time

PKG = "cd.hermes.hermeslink"
TOKEN = "coldstartD"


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
        # A bubble quoting "Send" also carries that content-desc; the real button is short.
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


def db(query):
    return sh(
        "shell",
        'run-as ' + PKG + ' sqlite3 databases/hermeslink.db "' + query + '"',
    ).stdout.strip().replace("\r", "").replace("\n", " ")


def main():
    t0 = time.time()
    ok = False
    try:
        # ---- 1. compose + send ------------------------------------------------
        xml = dump()
        if not tap(find(xml, cls="android.widget.EditText"), "composer"):
            return 1
        time.sleep(1)
        sh("shell", "input", "text", TOKEN)
        time.sleep(1)
        xml = dump()
        if not tap(find(xml, desc="Send", max_w=200), "send"):
            return 1
        time.sleep(2)

        # ---- 2. the row is inside its window ----------------------------------
        before = db(
            "SELECT state FROM outbox WHERE text='" + TOKEN + "' ORDER BY createdAtMs DESC LIMIT 1;"
        )
        print(f"[{time.time()-t0:.0f}s] outbox before kill: {before!r}")
        if before != "local_pending":
            print("  FAIL: the message was not buffered (window off, or send failed)")
            return 1

        # ---- 3. kill the process ----------------------------------------------
        sh("shell", "am", "force-stop", PKG)
        time.sleep(2)
        killed = db(
            "SELECT state FROM outbox WHERE text='" + TOKEN + "' ORDER BY createdAtMs DESC LIMIT 1;"
        )
        print(f"[{time.time()-t0:.0f}s] outbox while dead: {killed!r}")

        # ---- 4. relaunch: this runs initOutbox() -> resumeOnStart() -----------
        sh("shell", "am", "start", "-n", PKG + "/.MainActivity")
        time.sleep(6)

        # ---- 5. the invariant -------------------------------------------------
        after = db(
            "SELECT state FROM outbox WHERE text='" + TOKEN + "' ORDER BY createdAtMs DESC LIMIT 1;"
        )
        reached = db("SELECT count(*) FROM messages WHERE text='" + TOKEN + "';")
        print(f"[{time.time()-t0:.0f}s] outbox after relaunch: {after!r}, message rows: {reached!r}")

        still_pending = after == "local_pending"
        never_sent = reached == "0"
        print("  " + ("PASS" if still_pending else "FAIL") + ": row still local_pending after cold start")
        print("  " + ("PASS" if never_sent else "FAIL") + ": nothing reached the gateway/messages table")
        ok = still_pending and never_sent
        print("RESULT:", "PASS" if ok else "FAIL")
        return 0 if ok else 1
    finally:
        # Cleanup: stop the app so the row can be deleted without a live writer.
        sh("shell", "am", "force-stop", PKG)
        time.sleep(1)
        print("  cleanup:", db("DELETE FROM outbox WHERE text='" + TOKEN + "';") or "row deleted")


if __name__ == "__main__":
    sys.exit(main())
