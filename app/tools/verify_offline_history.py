#!/usr/bin/env python3
"""Prove a chat still renders with the network cut — history comes from the Room cache.

What this guards: chat history used to live only in memory and `seedHistory()` was a single
`since_seq=0` REST call. Kill the process and open a chat offline and you got an empty screen
even though every row was already on disk.

Sequence (one process on the emulator host, same reason as the other verify scripts):

  1. open the chat online and let it seed
  2. read the Room cache row count for that profile
  3. cut the device's network and CONFIRM it is really cut — if the device still has
     connectivity the run cannot prove anything, so it reports NOT-VERIFIED instead of PASS
  4. force-stop, relaunch, open the same chat
  5. assert the screen shows cached messages and not the empty-state text
  6. restore the network

    python3 verify_offline_history.py --profile uiprobe [--expect "dup probe"]
"""

import argparse
import re
import subprocess
import sys
import time

PKG = "cd.hermes.hermeslink"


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


def find(xml, *, text=None, cls=None, not_cls=None, max_w=None):
    for m in re.finditer(r"<node[^>]*>", xml):
        n = m.group(0)
        if text is not None and f'text="{text}"' not in n:
            continue
        if cls is not None and f'class="{cls}"' not in n:
            continue
        if not_cls is not None and f'class="{not_cls}"' in n:
            continue
        b = re.search(r'bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', n)
        if not b:
            continue
        if max_w is not None and int(b.group(3)) - int(b.group(1)) > max_w:
            continue
        return center(n)
    return None


def db(query):
    return sh(
        "shell", 'run-as ' + PKG + ' sqlite3 databases/hermeslink.db "' + query + '"'
    ).stdout.strip().replace("\r", "").replace("\n", " ")


def open_chat(profile):
    """Bring the app forward and land on `profile`'s chat.

    Does NOT blind-back out of the app: the app cold-starts on the contact list, so pressing
    Back there exits to the launcher and the profile row can never be found (that is exactly
    how the first run of this script failed). Check "already in the chat" first, then tap.
    """
    sh("shell", "am", "start", "-n", PKG + "/.MainActivity")
    time.sleep(2)
    for _ in range(3):
        xml = dump()
        if f'text="Message {profile}"' in xml:
            return True  # already on the right chat
        pt = find(xml, text=profile, not_cls="android.widget.EditText")
        if pt:
            sh("shell", "input", "tap", str(pt[0]), str(pt[1]))
            time.sleep(3)
            return True
        sh("shell", "input", "keyevent", "4")  # from a chat back to the list
        time.sleep(1)
        sh("shell", "am", "start", "-n", PKG + "/.MainActivity")
        time.sleep(1)
    return False


def network_up() -> bool:
    """Is there an active default network?

    Deliberately NOT an ICMP ping: this emulator drops ICMP even with a healthy link
    (measured: `ping 8.8.8.8` reports 100% loss while the default network is 102 and the
    gateway answers), so a ping-based check would call the network "down" while it is up and
    silently turn this test into a no-op.
    """
    out = sh("shell", "dumpsys", "connectivity").stdout
    for line in out.splitlines():
        if "Active default network:" in line and "NetworkAgentInfo" not in line:
            tail = line.split("Active default network:", 1)[1].strip()
            return bool(tail) and tail.lower() != "none"
    return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", default="uiprobe")
    ap.add_argument("--expect", default="")
    args = ap.parse_args()

    t0 = time.time()
    results = []

    def check(label, ok, detail=""):
        results.append(ok)
        print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}")

    try:
        # ---- 1. seed online --------------------------------------------------------
        if not open_chat(args.profile):
            print(f"FAIL  could not open the {args.profile} chat")
            return 1
        time.sleep(2)
        cached = db(f"SELECT count(*) FROM messages WHERE profile='{args.profile}';")
        check("Room cache holds rows for this chat", cached.isdigit() and int(cached) > 0, f"rows={cached}")
        if not cached.isdigit() or int(cached) == 0:
            return 1

        # ---- 2. cut the network, and make sure it is actually cut -------------------
        sh("shell", "svc", "wifi", "disable")
        sh("shell", "svc", "data", "disable")
        sh("shell", "settings", "put", "global", "airplane_mode_on", "1")
        time.sleep(3)
        if network_up():
            print("NOT-VERIFIED  device still has connectivity — this run cannot prove offline rendering")
            return 2
        check("device network is really down", True)

        # ---- 3. relaunch and open the chat offline ----------------------------------
        sh("shell", "am", "force-stop", PKG)
        time.sleep(1)
        sh("shell", "am", "start", "-n", PKG + "/.MainActivity")
        time.sleep(4)
        if not open_chat(args.profile):
            print("FAIL  could not open the chat after relaunch")
            return 1
        time.sleep(4)

        xml = dump()
        texts = re.findall(r'text="([^"]{2,200})"', xml)
        empty_state = [t for t in texts if "No messages yet" in t]
        check("no empty-state on screen", not empty_state, str(empty_state))
        if args.expect:
            check(f"cached message visible ({args.expect!r})", any(args.expect in t for t in texts))
        else:
            # Any node bubble is enough: the cache round-trip is what is under test.
            body = [t for t in texts if t not in (args.profile, "Send", "Chats")]
            check("cached message visible", len(body) > 0, f"{len(body)} text nodes")
        print(f"[{time.time()-t0:.0f}s] screen texts: {texts[:6]}")
    finally:
        sh("shell", "settings", "put", "global", "airplane_mode_on", "0")
        sh("shell", "svc", "wifi", "enable")
        sh("shell", "svc", "data", "enable")
        time.sleep(2)
        print("  network restored:", "yes" if network_up() else "NO — check the device")

    ok = all(results) and bool(results)
    print("RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
