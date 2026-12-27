#!/usr/bin/env python3
"""Device check for the withdraw UI (report §9-1): send, pull it back inside the window, expect a
snackbar and the text back in the composer.

Runs as ONE process on the emulator host — a driver that crosses ssh per step burns the 10s undo
window before the long-press lands, which is exactly how the earlier attempt "failed".

    scp app/tools/verify_withdraw_text.py <user>@<tailscale-ip>:/tmp/wv.py
    ssh <user>@<tailscale-ip> 'export PATH=$HOME/android-sdk/platform-tools:$PATH; python3 /tmp/wv.py'
"""

import subprocess
import sys
import time

sys.path.insert(0, "/tmp")
import emu_ui as U  # noqa: E402  (shipped next to this script on the device host)


def tap_text(needle: str, contains: bool = False, field: str = "text") -> bool:
    return U.tap(needle, contains=contains, field=field)


def long_press(needle: str) -> bool:
    node = U.find(needle)
    if node is None:
        return False
    x, y = node["center"]
    subprocess.run(["adb", "shell", "input", "swipe", str(x), str(y), str(x), str(y), "800"])
    time.sleep(0.6)
    return True


def main() -> int:
    results = []

    def check(label, ok, detail=""):
        results.append(ok)
        print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)

    caption = f"withdraw ui probe {int(time.time())}"

    # Start from a known-good chat: a leftover chat whose node is gone cannot send at all.
    subprocess.run(["adb", "shell", "am", "force-stop", "cd.hermes.hermeslink"])
    subprocess.run(["adb", "shell", "am", "start", "-n", "cd.hermes.hermeslink/.MainActivity"])
    time.sleep(7)
    tap_text("Chats")
    time.sleep(1.5)
    tap_text("uiprobe")
    time.sleep(2.0)
    print("opened:", U.texts()[:5], flush=True)

    # Compose and send, then pull it back immediately — every step is on this host, no ssh hop.
    tap_text("Message ", contains=True)
    time.sleep(0.4)
    subprocess.run(["adb", "shell", "input", "text", caption.replace(" ", "_")])
    time.sleep(0.5)
    # The send control only has a content-description, not text.
    tap_text("Send", field="desc")
    time.sleep(0.6)

    rows = U.texts()
    check("the bubble is in its undo window", any("Sending in" in t for t in rows), str(rows[:8]))
    check("the row exposes 立即发送", any(t == "Send now" for t in rows), str(rows[:8]))

    pressed = long_press(caption.replace(" ", "_"))
    check("long-press opens the row menu", pressed and any(t == "Withdraw" for t in U.texts()),
          str(U.texts()[:8]))

    if any(t == "Withdraw" for t in U.texts()):
        tap_text("Withdraw")
        time.sleep(1.0)
        rows = U.texts()
        check("a snackbar confirms the withdraw",
              any("withdrawn" in t.lower() for t in rows), str(rows[:10]))
        check("the caption is back in the composer",
              any(caption.replace(" ", "_") in t for t in rows), str(rows[:10]))
        check("no send-failure banner appeared",
              not any("Send failed" in t for t in rows), str(rows[:10]))

    ok = all(results)
    print("\n", "✅ WITHDRAW UI OK" if ok else "❌ FAILURES ABOVE")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
