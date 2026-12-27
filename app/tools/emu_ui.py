#!/usr/bin/env python3
"""Tiny UI driver for the HermesLink verification scripts.

Every verify_* script used to re-implement "dump the tree, find the label, tap its centre", and
each one eventually hit the same two traps: tapping remembered pixels, and matching a label inside
a message bubble instead of the real control. This is the one copy of that logic, and it runs on
the emulator host (one process, no per-step adb round trip from the orchestrator).

The dump is parsed as XML (uiautomator emits well-formed XML); the previous regex version silently
matched nothing, which read as "the screen is empty" in every assertion.

    python3 emu_ui.py dump                     # every text/description on screen
    python3 emu_ui.py tap "Allow"              # exact text
    python3 emu_ui.py tap-contains "↓ 3"       # substring
    python3 emu_ui.py desc "New conversation"  # exact content-description
    python3 emu_ui.py back | home
    python3 emu_ui.py force-stop | start
    python3 emu_ui.py swipe-up
    python3 emu_ui.py has "Decision sent"      # prints yes/no
    python3 emu_ui.py foreground               # package that owns the focused window
    python3 emu_ui.py close-shade              # collapse a stale keyguard/shade over the App
"""

from __future__ import annotations

import os
import subprocess
import re
import sys
import time
import xml.etree.ElementTree as ET

PKG = "cd.hermes.hermeslink"

# ensure_ready() runs once per process: the CLI is one command per process, and a library caller
# (verify_*.py) reads the tree many times, so the wake/unlock round trip is paid at most once.
_ready_checked = False


def _run(cmd: list[str], timeout: int = 60) -> str:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout


def _screen_locked() -> bool:
    dw = _run(["adb", "shell", "dumpsys", "window"])
    return "mDreamingLockscreen=true" in dw or "mShowingLockscreen=true" in dw


def ensure_ready() -> None:
    """Wake the screen and dismiss a non-secure keyguard before reading or tapping.

    Device gates read the UI through uiautomator dumps, and a sleeping/locked emulator answers a
    dump with the keyguard or the notification shade, which every assertion then reads as "the App
    is wrong" — measured 2026-11-27: `device_attachment_save` read
    ['3G','16:27','Battery charging, 100 percent.','Bluetooth, On','Flashlight, Off'] instead of the
    chat it had just launched, and every screen-based assertion failed. `am start` from adb still
    lays the activity down UNDER the keyguard, so dismissing it reveals the App the gate already
    started. Both calls are idempotent: WAKEUP is a no-op when awake and `wm dismiss-keyguard` is a
    no-op when there is nothing to dismiss. This does NOT close the notification shade — gates such
    as `device_approval_shade` read the shade on purpose, so collapsing it here would fix one gate
    by breaking another.
    """
    global _ready_checked
    if _ready_checked:
        return
    _ready_checked = True
    if "mWakefulness=Awake" not in _run(["adb", "shell", "dumpsys", "power"]):
        _run(["adb", "shell", "input", "keyevent", "KEYCODE_WAKEUP"])
        time.sleep(0.4)
    if _screen_locked():
        _run(["adb", "shell", "wm", "dismiss-keyguard"])
        time.sleep(0.4)
        if _screen_locked():
            # Some AVD images only dismiss the keyguard from a MENU key (82).
            _run(["adb", "shell", "input", "keyevent", "82"])
            time.sleep(0.3)


def dump_xml(retries: int = 5) -> str:
    """uiautomator dump, retried (see the note in gw/tests/device_ui.dump_nodes).

    While a Compose screen animates (or the IME slides) uiautomator answers "could not get idle
    state" and writes nothing; one empty dump then reads as "the widget is not on screen".

    The file is deleted before every attempt, and a total failure returns "" instead of whatever was
    last on disk. A failed dump leaves the PREVIOUS dump in place, so returning it hands the caller
    another screen's contents — measured 2026-10-26: gates that never touched the notification shade
    reported quick-settings tiles ("Internet, T-Mobile, 3G", "Flashlight, Off") as "the screen", and
    every assertion on that text looked like a product bug. No dump is not an empty screen; it is
    "I could not read it", and the caller deserves to see that.
    """
    ensure_ready()
    for attempt in range(retries):
        _run(["adb", "shell", "rm", "-f", "/sdcard/ui.xml"])
        _run(["adb", "shell", "uiautomator", "dump", "/sdcard/ui.xml"])
        raw = _run(["adb", "shell", "cat", "/sdcard/ui.xml"])
        if raw.strip().startswith("<?xml"):
            return raw
        time.sleep(0.7)
    return ""


def _center(node) -> tuple[int, int]:
    bounds = node.attrib.get("bounds", "[0,0][0,0]")
    try:
        lhs, rhs = bounds.split("][")
        x1, y1 = (int(v) for v in lhs.strip("[").split(","))
        x2, y2 = (int(v) for v in rhs.strip("]").split(","))
        return (x1 + x2) // 2, (y1 + y2) // 2
    except Exception:
        return 0, 0


def nodes(xml: str | None = None) -> list[dict]:
    raw = xml if xml is not None else dump_xml()
    try:
        root = ET.fromstring(raw)
    except Exception:
        return []
    out = []
    for node in root.iter("node"):
        out.append({
            "text": node.attrib.get("text", ""),
            "desc": node.attrib.get("content-desc", ""),
            "center": _center(node),
        })
    return out


def find(needle: str, contains: bool = False, field: str = "text") -> dict | None:
    for n in nodes():
        value = n[field]
        if not value:
            continue
        if (needle in value) if contains else (value == needle):
            return n
    return None


def tap_checkable_near(needle: str, contains: bool = True, tolerance: int = 80, wait: float = 1.2) -> bool:
    """Tap the checkable control on the same row as `needle`.

    Compose's `Switch` exposes itself as `checkable="true"` with no text, and the row itself is not
    clickable — so tapping "to the right of the label" or the label both do nothing (measured: the
    quiet-hours switch stayed off through three different tap strategies). The checkable node is the
    control; find it by row instead of guessing pixels.
    """
    raw = dump_xml()
    try:
        root = ET.fromstring(raw)
    except Exception:
        return False
    label_cy = None
    for node in root.iter("node"):
        if node.attrib.get("text", "") and (needle in node.attrib["text"] if contains else needle == node.attrib["text"]):
            bounds = node.attrib.get("bounds", "")
            try:
                lhs, rhs = bounds.split("][")
                label_cy = (int(lhs.strip("[").split(",")[1]) + int(rhs.strip("]").split(",")[1])) // 2
            except Exception:
                return False
            break
    if label_cy is None:
        return False
    for node in root.iter("node"):
        if node.attrib.get("checkable") != "true":
            continue
        bounds = node.attrib.get("bounds", "")
        try:
            lhs, rhs = bounds.split("][")
            x1, y1 = (int(v) for v in lhs.strip("[").split(","))
            x2, y2 = (int(v) for v in rhs.strip("]").split(","))
        except Exception:
            continue
        cy = (y1 + y2) // 2
        if abs(cy - label_cy) <= tolerance:
            _run(["adb", "shell", "input", "tap", str((x1 + x2) // 2), str(cy)])
            time.sleep(wait)
            return True
    return False


def tap_row_right(needle: str, contains: bool = True, field: str = "text", inset: int = 60, wait: float = 1.2) -> bool:
    """Tap the right-hand end of the row whose label matches.

    A `Switch` has no text of its own, so `tap-contains "Quiet hours"` lands on the label and does
    nothing. This taps the same vertical centre, `inset` pixels in from the right edge — the place a
    Compose `Row { Text(...); Spacer; Switch }` puts its control.
    """
    raw = dump_xml()
    try:
        root = ET.fromstring(raw)
    except Exception:
        return False
    for node in root.iter("node"):
        value = node.attrib.get(field, "")
        if not value or ((needle not in value) if contains else (value != needle)):
            continue
        bounds = node.attrib.get("bounds", "")
        try:
            lhs, rhs = bounds.split("][")
            x2 = int(rhs.strip("]").split(",")[0])
            cy = (int(lhs.strip("[").split(",")[1]) + int(rhs.strip("]").split(",")[1])) // 2
        except Exception:
            return False
        # The control sits at the far right of the row, not after the label: measure the panel and
        # tap 60px in from its edge, which is where a trailing Switch lives on every row shape here.
        width = 1080
        try:
            size = _run(["adb", "shell", "wm", "size"]).strip().split(":")[-1].strip()
            width = int(size.split("x")[0])
        except Exception:
            pass
        _run(["adb", "shell", "input", "tap", str(width - inset), str(cy)])
        time.sleep(wait)
        return True
    return False


def tap_below(needle: str, dy: int = 40, contains: bool = True, field: str = "text", wait: float = 1.0) -> bool:
    """Tap `dy` pixels below the centre-ish of the label — i.e. inside the field under it.

    A Compose `OutlinedTextField`'s label sits on the border; tapping the label itself does not
    reliably focus the field, and a `type` that goes nowhere looks like a broken input path
    (measured: quiet-hours window stayed at its default while the gate typed).
    """
    raw = dump_xml()
    try:
        root = ET.fromstring(raw)
    except Exception:
        return False
    for node in root.iter("node"):
        value = node.attrib.get(field, "")
        if not value or ((needle not in value) if contains else (value != needle)):
            continue
        bounds = node.attrib.get("bounds", "")
        try:
            lhs, rhs = bounds.split("][")
            x1, y1 = (int(v) for v in lhs.strip("[").split(","))
            x2, y2 = (int(v) for v in rhs.strip("]").split(","))
        except Exception:
            return False
        _run(["adb", "shell", "input", "tap", str((x1 + x2) // 2), str(y2 + dy)])
        time.sleep(wait)
        return True
    return False


def _note(action: str, detail: str = "") -> None:
    """Append one input action to /tmp/emu_input.log when EMU_TRACE=1.

    Gates drive the device by a11y coordinates. When a tap lands on a system window (a heads-up
    notification's Reply button, the shade) the app's screen is replaced and every later assertion
    reads the wrong window — measured 2026-10-26: catchup_poll's "chat opens" saw quick-settings tiles
    and the IME focused on SystemUI's RemoteInputView. This log turns "the screen was the shade" into
    "this tap, at this coordinate, while this window was up".
    """
    if not os.environ.get("EMU_TRACE"):
        return
    dump = _run(["adb", "shell", "dumpsys", "window"])
    m = re.search(r"mCurrentFocus=Window\{\S+ \S+ ([^/}\s]+)", dump)
    try:
        with open("/tmp/emu_input.log", "a") as fh:
            fh.write(f"{time.strftime('%H:%M:%S')} {action} {detail} -> focus={m.group(1) if m else '?'}\n")
    except OSError:
        pass


def _focus_window() -> str:
    dump = _run(["adb", "shell", "dumpsys", "window"])
    m = re.search(r"mCurrentFocus=Window\{\S+ \S+ ([^/}\s]+)", dump)
    return m.group(1) if m else ""


def focused_package() -> str:
    """The package that owns the focused window ("" when unreadable).

    A gate can self-prove "the foreground is really our App" before asserting on the tree instead of
    assuming it: a stale keyguard/shade window is not "the widget is missing".
    """
    win = _focus_window()
    return win.split("/", 1)[0] if win else ""


def close_shade() -> bool:
    """Collapse a stale notification shade / quick settings so the App under it is readable.

    A gate that reads the App's tree is not reading the shade on purpose: a shade left by an earlier
    action (a heads-up notification, a prior gate, a stray swipe) sits ON TOP of the activity that
    `am start` just laid down, so every dump reads SystemUI tiles and every screen assertion looks
    like a product bug. Measured 2026-11-27: `device_attachment_save` on devbox read
    ['Internet, T-Mobile, 3G', 'Flashlight, Off'] instead of the chat it had just deep-linked into.
    Closing the shade only when it (or the status bar) owns focus keeps the App's state — no
    re-launch, so a deep link opened by the caller survives. A gate that drives the shade on purpose
    (`device_approval_shade`) never calls this.
    """
    def _shade_open() -> bool:
        return any(w in _focus_window() for w in ("NotificationShade", "StatusBar"))

    if not _shade_open():
        return True
    for _ in range(6):
        # `cmd statusbar collapse` is the measured-reliable close on this AVD (2026-11-28:
        # expanded shade → collapse → focus back to MainActivity). No bottom-to-top swipe:
        # on a gesture-nav device (navigation_mode=2) that gesture is the system "swipe up" and
        # opens the launcher app drawer, i.e. it replaces the App with a system surface instead
        # of closing the shade. BACK is the fallback for images where collapse is a no-op.
        _run(["adb", "shell", "cmd", "statusbar", "collapse"])
        time.sleep(0.4)
        if not _shade_open():
            return True
        _run(["adb", "shell", "input", "keyevent", "4"])
        time.sleep(0.4)
        if not _shade_open():
            return True
    return not _shade_open()


def _pkg_of(xml: str) -> str:
    m = re.search(r'<node[^>]*package="([^"]+)"', xml)
    return m.group(1) if m else ""


def _find_in(xml: str, needle: str, contains: bool, field: str) -> dict | None:
    for n in nodes(xml):
        value = n[field]
        if not value:
            continue
        if (needle in value) if contains else (value == needle):
            return n
    return None


def tap(needle: str, contains: bool = False, field: str = "text", wait: float = 1.6) -> bool:
    """Tap the node's centre, and — when the tap was meant for the App — make sure it landed there.

    A heads-up notification is drawn inside the NotificationShade window, so a banner covering a row
    silently swallows the tap: the shade takes focus (with its inline Reply field), and every later
    assertion reads SystemUI's window instead of the App's — measured 2026-10-26: catchup_poll tapped
    the chat row at (290, 528) and the next screen dump was quick-settings tiles. Recoverable: close
    the shade, bring the App back (its state is preserved), re-find the node and tap again.

    Only a tap whose node came from the App's own window is checked. A gate that drives the SHADE on
    purpose (the direct-reply field lives there) reads its node out of SystemUI's tree, and for those
    the shade taking focus is the point, not a hijack — checking them turned a green reply test red.
    """
    for attempt in range(3):
        xml = dump_xml()
        owner = _pkg_of(xml)
        n = _find_in(xml, needle, contains, field)
        if n is None:
            return False
        _run(["adb", "shell", "input", "tap", str(n["center"][0]), str(n["center"][1])])
        _note("tap", f"{needle!r} field={field} owner={owner} at {n['center']} attempt={attempt + 1}")
        time.sleep(wait)
        if owner != PKG:
            return True
        owner_now = _focus_window()
        if not any(win in owner_now for win in ("NotificationShade", "StatusBar")):
            return True
        if os.environ.get("EMU_TRACE"):
            _run(["adb", "shell", "screencap", "-p", "/sdcard/hijack.png"])
            _run(["adb", "pull", "/sdcard/hijack.png", "/tmp/hijack.png"])
            _note("hijack-screen", f"saved /tmp/hijack.png at {n['center']}")
        # Close the shade WITHOUT a bottom-to-top swipe: on a gesture-nav device (navigation_mode=2)
        # that swipe is the system "swipe up" and opens the launcher app drawer — it replaces the
        # App with a system surface instead of dismissing the shade. `cmd statusbar collapse` is
        # the measured-reliable close on this AVD (2026-11-28); BACK is the fallback for the images
        # where collapse is a no-op. Then resume the App.
        for _ in range(6):
            _run(["adb", "shell", "cmd", "statusbar", "collapse"])
            time.sleep(0.4)
            if not any(win in _focus_window() for win in ("NotificationShade", "StatusBar")):
                break
            _run(["adb", "shell", "input", "keyevent", "4"])
            time.sleep(0.4)
            if not any(win in _focus_window() for win in ("NotificationShade", "StatusBar")):
                break
        _run(["adb", "shell", "am", "start", "-n", f"{PKG}/.MainActivity"])
        time.sleep(1.8)
    return False


def texts() -> list[str]:
    """屏幕上的文字，**按视觉顺序**（y 从小到大，同高按 x）。

    uiautomator 的 XML 顺序是控件树顺序，不是视觉顺序：列表改成反序布局（reverseLayout）后，
    index 0（视觉最底）排在 XML 最前，`dump` 读出来整屏是自下而上的 —— 门禁按行号比先后会得出
    相反结论（实测：日期分隔读成 Today 在 Yesterday 之上、回复被读成在提问之上）。
    排序对普通界面没有影响（列布局的树序本来就是 y 递增）。
    """
    rows = [(n["center"][1], n["center"][0], n["text"] or n["desc"]) for n in nodes()]
    return [t for _, _, t in sorted(rows) if t]



def focused_text() -> str:
    """The text of the field the IME is typing into (or the only EditText on screen)."""
    xml = dump_xml()
    edits = re.findall(r'<node[^>]*class="android.widget.EditText"[^>]*text="([^"]*)"[^>]*', xml)
    if not edits:
        edits = re.findall(r'<node[^>]*text="([^"]*)"[^>]*class="android.widget.EditText"', xml)
    return edits[-1] if edits else ""


def type_chunked(text: str, chunk: int = 8, retries: int = 3) -> bool:
    """Type text into the focused field in small chunks, then require it to have landed intact.

    `adb shell input text` is not a config channel: on a long string it drops and interleaves
    characters (measured on a 43-char token), and a raw space splits the shell argument. Spaces
    therefore travel as %s, the text goes in `chunk`-sized pieces, and the result is compared to
    what was asked for — a retry only re-types the tail that is missing.
    """
    def escaped(s: str) -> str:
        return s.replace(" ", "%s")

    target = text
    for _ in range(retries):
        have = focused_text()
        if target in have:
            return True
        # Work out what is missing so a retry does not duplicate the part that landed.
        missing = target[len(have):] if target.startswith(have) else target
        for i in range(0, len(missing), chunk):
            part = missing[i:i + chunk]
            _run(["adb", "shell", "input", "text", escaped(part)])
            time.sleep(0.05)
        time.sleep(0.4)
        have = focused_text()
        if target in have:
            return True
        if target.startswith(have):
            continue
        # The field is in some other state (cursor mid-string): clear it and start over.
        _run(["adb", "shell", "input", "keyevent", "KEYCODE_MOVE_END"])
        for _ in range(len(have) + 4):
            _run(["adb", "shell", "input", "keyevent", "67"])
        time.sleep(0.3)
    return target in focused_text()

if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "dump"
    arg = sys.argv[2] if len(sys.argv) > 2 else ""
    if cmd == "dump":
        for t in texts():
            print(t)
    elif cmd == "tap":
        print("tapped" if tap(arg) else "NOT-FOUND")
    elif cmd == "tap-checkable-near":
        print("tapped" if tap_checkable_near(arg) else "not-found")
    elif cmd == "tap-below":
        dy = int(sys.argv[3]) if len(sys.argv) > 3 else 40
        print("tapped" if tap_below(arg, dy) else "not-found")
    elif cmd == "tap-row-right":
        print("tapped" if tap_row_right(arg) else "not-found")
    elif cmd == "tap-contains":
        print("tapped" if tap(arg, contains=True) else "NOT-FOUND")
    elif cmd == "desc":
        print("tapped" if tap(arg, field="desc") else "NOT-FOUND")
    elif cmd == "desc-contains":
        print("tapped" if tap(arg, contains=True, field="desc") else "NOT-FOUND")
    elif cmd == "back":
        _note(cmd); _run(["adb", "shell", "input", "keyevent", "4"]); time.sleep(1.2)
    elif cmd == "home":
        _run(["adb", "shell", "input", "keyevent", "3"]); time.sleep(1.2)
    elif cmd == "force-stop":
        _run(["adb", "shell", "am", "force-stop", PKG]); time.sleep(0.5)
    elif cmd == "start":
        _note(cmd); _run(["adb", "shell", "am", "start", "-n", f"{PKG}/.MainActivity"]); time.sleep(6)
    elif cmd == "swipe-down":
        # Finger UP = content moves up = forward through a list (settings sections, contact rows).
        # The mirror of swipe-up, which exists for chat history; using the wrong one scrolls away
        # from what you are looking for and reads as "the row is not on screen".
        # ONE small swipe per call: a 1000px fling jumps a whole settings section, and the caller
        # checks between calls — so a big step skips the row it is looking for entirely (measured:
        # Appearance → Handoff in one gesture, quiet hours never seen).
        _note(cmd, "1400->900")
        _run(["adb", "shell", "input", "swipe", "540", "1400", "540", "900", "250"])
        time.sleep(0.5)
    elif cmd == "swipe-up":
        # Finger DOWN = content moves down = older messages come in. The previous direction
        # (finger up) scrolled towards the newest, i.e. nowhere from the bottom of a chat, which
        # is why "the ↓ pill appears while reading history" never had history to read.
        _note(cmd, "800->1900")
        _run(["adb", "shell", "input", "swipe", "540", "800", "540", "1900", "300"]); time.sleep(0.8)
    elif cmd == "type":
        print("typed" if type_chunked(arg) else "MISMATCH")
    elif cmd == "has":
        # Text OR content-description: the composer's Send button and the back arrow only have
        # descriptions, and `has("Send")` silently returned no, which made leave_chat() a no-op.
        hit = find(arg, contains=True) or find(arg, contains=True, field="desc")
        print("yes" if hit else "no")
    elif cmd == "foreground":
        print(focused_package() or "<none>")
    elif cmd == "close-shade":
        print("closed" if close_shade() else "still-open")
    else:
        print("usage: emu_ui.py dump|tap|tap-contains|desc|back|home|force-stop|start|swipe-up|has|type|foreground|close-shade")
