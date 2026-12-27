#!/usr/bin/env python3
"""Device check for the four interactive card shapes (exec / model / slash-confirm / choice).

Prerequisite: `gw/tests/card_probe_node.py <profile>` is already running on the gateway host, so
three cards exist in that chat. This script only drives the emulator: open the chat, assert the
cards render with the right content, tap, and assert the immediate "decision sent" feedback
lands *before* any server round trip could plausibly finish.

    python3 verify_cards.py --profile uiprobe-card [--expect-prefix "applied"]

Exit 0 = PASS.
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


def find(xml, text):
    for m in re.finditer(r"<node[^>]*>", xml):
        n = m.group(0)
        if f'text="{text}"' in n:
            b = re.search(r'bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', n)
            if b:
                return center(n)
    return None


def visible_texts(xml):
    return re.findall(r'text="([^"]*)"', xml)


results = []


def check(label, ok, detail=""):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}")


def open_chat(profile):
    sh("shell", "am", "start", "-n", PKG + "/.MainActivity")
    time.sleep(2)
    for _ in range(3):
        xml = dump()
        if f'text="Message {profile}"' in xml:
            return True
        pt = find(xml, profile)
        if pt:
            sh("shell", "input", "tap", str(pt[0]), str(pt[1]))
            time.sleep(3)
            return True
        sh("shell", "keyevent", "4")
        time.sleep(1)
        sh("shell", "am", "start", "-n", PKG + "/.MainActivity")
        time.sleep(1)
    return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", default="uiprobe-card")
    ap.add_argument("--expect-prefix", default="applied")
    args = ap.parse_args()

    if not open_chat(args.profile):
        print(f"FAIL  could not open {args.profile}")
        return 1
    time.sleep(3)

    def scroll_up():
        # Content taller than the viewport: the exec card's title is above the fold when the
        # chat is scrolled to the newest card, so a single dump cannot see everything.
        sh("shell", "input", "swipe", "540", "700", "540", "1900", "250")
        time.sleep(1)

    def scroll_to_bottom():
        for _ in range(3):
            sh("shell", "input", "swipe", "540", "1900", "540", "700", "250")
            time.sleep(0.5)

    bottom = set(visible_texts(dump()))
    scroll_up()
    top = set(visible_texts(dump()))
    texts = bottom | top
    scroll_to_bottom()
    xml = dump()

    # ---- command (exec) card ------------------------------------------------
    check("exec card renders its title", "Command approval" in texts)
    check("exec card shows the command itself",
          any("rm -rf /var/tmp/build" in t for t in texts))
    check("exec card shows the reason",
          any("clean the build directory" in t for t in texts))
    check("exec card offers all four choices",
          {"Approve once", "Allow for session", "Always allow", "Deny"} <= texts,
          str(sorted(t for t in texts if t in {"Approve once", "Allow for session", "Always allow", "Deny"})))

    # ---- model card ---------------------------------------------------------
    check("model card renders", "Switch model" in texts)
    check("model card groups by provider", "LQ AI" in texts or any("LQ AI" in t for t in texts))
    check("model card lists models", "deepseek-pro" in texts)
    check("model card marks the current model", any(t.startswith("✓") and "deepseek-flash" in t for t in texts))

    # ---- slash confirm card -------------------------------------------------
    check("slash card renders", "Reload MCP servers?" in texts)
    check("slash card offers cancel", "Cancel" in texts)

    # ---- tap: immediate feedback, buttons gone ------------------------------
    tap = find(xml, "Approve once")
    if not tap:
        print("FAIL  no Approve once button to tap")
        return 1
    sh("shell", "input", "tap", str(tap[0]), str(tap[1]))
    # Deliberately short: this asserts the UI reacts on its own, not after the round trip.
    time.sleep(1.5)
    after = dump()
    after_texts = visible_texts(after)
    # Two cards offer a button called "Approve once" (exec + slash confirm), so "is the text
    # gone" would be ambiguous. What must drop is the *count* — this card's row disappears.
    before_n = len(re.findall(r'text="Approve once"', xml))
    after_n = len(re.findall(r'text="Approve once"', after))
    check("tap removes this card's buttons (not just disables them)",
          after_n < before_n, f"{before_n}→{after_n}")
    check("tap shows the chosen action", any(t.startswith("✓") and "Approve once" in t for t in after_texts),
          str([t for t in after_texts if t.startswith("✓")])[:120])
    check("tap shows the hand-over notice", "Decision sent to the agent" in after_texts)

    # ---- tap a model row ----------------------------------------------------
    row = find(after, "deepseek-pro")
    if row:
        sh("shell", "input", "tap", str(row[0]), str(row[1]))
        time.sleep(1.5)
        after2 = dump()
        t2 = visible_texts(after2)
        check("model tap also reports hand-over",
              sum(1 for t in t2 if t == "Decision sent to the agent") >= 2,
              f"count={sum(1 for t in t2 if t == 'Decision sent to the agent')}")
    else:
        check("model tap also reports hand-over", False, "deepseek-pro row not found after first tap")

    print("RESULT:", "PASS" if all(results) else "FAIL")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
