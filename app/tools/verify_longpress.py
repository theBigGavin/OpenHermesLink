#!/usr/bin/env python3
"""Is the pending bubble's long-press broken, or is the injected gesture wrong?

`input swipe x y x y 800` opened the row menu on a *sent* bubble in earlier manual runs but not on a
*pending* one, so the two are compared here with a real press (`input motionevent DOWN/UP` with a
hold), which is what a finger actually produces.

    ssh <user>@<tailscale-ip> 'export PATH=$HOME/android-sdk/platform-tools:$PATH; python3 /tmp/lp.py'
"""

import os
import subprocess
import sys
import time

sys.path.insert(0, "/tmp")
import emu_ui as U  # noqa: E402


def hold(node, ms=900):
    x, y = node["center"]
    subprocess.run(["adb", "shell", "input", "motionevent", "DOWN", str(x), str(y)])
    time.sleep(ms / 1000.0)
    subprocess.run(["adb", "shell", "input", "motionevent", "UP", str(x), str(y)])
    time.sleep(0.8)


def main() -> int:
    results = []

    def check(label, ok, detail=""):
        results.append(ok)
        print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)

    # 1) baseline: a confirmed bubble
    node = U.find("bubble_probe_1")
    if node is None:
        print("no confirmed bubble on screen:", U.texts()[:8])
        return 1
    hold(node)
    rows = U.texts()
    check("a CONFIRMED bubble opens the row menu on a real hold",
          any(t in ("Reply", "Copy text") for t in rows), str(rows[:8]))
    subprocess.run(["adb", "shell", "input", "keyevent", "4"])  # close the menu
    time.sleep(0.8)

    # 2) the pending bubble: send, then hold it inside the window
    U.tap("Message ", contains=True)
    time.sleep(0.4)
    caption = f"pending_hold_{int(time.time())}"
    subprocess.run(["adb", "shell", "input", "text", caption])
    time.sleep(0.4)
    U.tap("Send", field="desc")
    time.sleep(0.5)
    rows = U.texts()
    check("the new row is pending", any("Sending in" in t for t in rows), str(rows[:8]))
    pending = U.find(caption)
    if pending is None:
        print("pending bubble not found:", U.texts()[:10])
        return 1
    hold(pending)
    rows = U.texts()
    check("a PENDING bubble opens the row menu on a real hold",
          any(t == "Withdraw" for t in rows), str(rows[:10]))

    if any(t == "Withdraw" for t in rows):
        U.tap("Withdraw")
        time.sleep(1.2)
        rows = U.texts()
        check("snackbar confirms the withdraw",
              any("withdrawn" in t.lower() for t in rows), str(rows[:10]))
        check("the caption is back in the composer", any(caption in t for t in rows), str(rows[:10]))

    ok = all(results)
    print("\n", "✅ LONG-PRESS OK" if ok else "❌ FAILURES ABOVE")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
