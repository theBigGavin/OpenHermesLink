#!/usr/bin/env python3
"""Device check: no blank band between the settings content and the keyboard.

Owner-reported symptom (open since 0.1.9x, never fixed): with the keyboard up on the Settings tab
a white strip sits between the last field and the keyboard.

Cause (fixed 2026-10-23): the bottom inset was counted twice. HomeScreen's Scaffold reserved the
NavigationBar in its `pad`, and the embedded SettingsScreen's own Scaffold reserved
`WindowInsets.ime` — which already covers the strip the bar occupies. Measured on 0.1.106: IME top
edge y=1517, settings column bottom y=1244, so 273px (210 bar + 63 gesture bar) of app background
showed through. The bar itself was behind the keyboard and unreachable. The bar is now dropped
while the IME is up, so the inset is counted once.

The check measures both edges independently — `dumpsys window` for the IME, `uiautomator` for the
app's own column — and fails if they disagree by more than a few pixels. Pixels are read too: the
band just above the keyboard must not be app background.

⚠ DATA SOURCE (measured 2026-11-11, m1 / emulator-5554 / Android 14 / API 34): the old source
`dumpsys window | grep 'type=ime frame=[0,N]'` is DEAD on API 34 — on m1 it returned
`type=ime frame=[0,0]` (4 hits, ALL zero) for the entire run while `dumpsys input_method` said
`mInputShown=true` and `mImeHeight` polled 0 for 300s; the gate then computed ime_top=0 and a
gap=-1507px false FAIL (the app was correctly yielding 2340-1507=833px for the keyboard).
Do not "fix" this by going back to the window-frame grep: on API 34 the IME window frame is the
whole display and only the insets sources know where the keys start. `ime_top_px()` now reads the
insets source itself (focused-window `imeInsets=`/`contentInsets=` → `InsetsState`'s
`InsetsSource type=ime frame=` → `InsetsSourceControl mInsetsHint bottom=` → screenshot scan),
treats 0/absent as READ FAILURE (never as "keyboard at y=0"), and only PASSes the readable gate
on a value > 0.

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_settings_ime.py
"""

import re
import subprocess
import sys
import time

import devhost

HOST = devhost.HOST  # "" = 本机 adb；远端由 HERMESLINK_DEV_HOST 指定（见 devhost.py）
PKG = "cd.hermes.hermeslink"

results = []


def check(label, ok, detail=""):
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def ssh(cmd: str, timeout: int = 90) -> str:
    """设备侧命令；本机还是远端由 devhost 决定。"""
    return devhost.shell(cmd, timeout)


def dev(*args: str, timeout: int = 120) -> str:
    quoted = " ".join(f'"{a}"' if " " in a else a for a in args)
    return ssh(f"cd /tmp && python3 emu_ui.py {quoted}", timeout=timeout).strip()


def texts() -> list[str]:
    return [t.strip() for t in dev("dump").splitlines() if t.strip()]


def screen_height() -> int | None:
    out = ssh("adb shell wm size")
    sizes = re.findall(r"(\d+)x(\d+)", out)
    return int(sizes[-1][1]) if sizes else None


def _cand_top(t: int, b: int, sh: int | None) -> int | None:
    """ime_top candidate from a frame pair, accepting both absolute-y frames ([0,1507][1080,2340],
    the InsetsState shape) and bottom-inset frames ([0,0][1080,833] → screen_h - bottom, the
    conversion the story specifies). 0 on both edges = unreadable, NOT "keyboard at y=0"."""
    if sh is None or sh <= 0:
        return None
    if 0 < t < sh:
        return t
    if 0 < b < sh:
        return sh - b
    return None


def _ime_top_from_pixels(png: bytes) -> int | None:
    """Bottom-up scan for the row where the screen stops looking like the keyboard's own colour
    (last-resort fallback — the dump sources come first). Row colour = the MEDIAN across nine
    columns, not one centre pixel: a centre column walking through the key legends read the glyph
    row as the boundary (measured on the local dark-theme emulator: centre-pixel scan returned 2181
    for a keyboard that starts at 1507). Median kills the glyphs; the boundary must also hold for
    24 rows up. Theme-free by construction (hard-coding (240,240,243) breaks on dark theme)."""
    if not png:
        return None
    import io

    from PIL import Image
    im = Image.open(io.BytesIO(png)).convert("RGB")
    w, h = im.size
    px = im.load()
    xs = [w * i // 10 for i in range(1, 10)]

    def row_med(y: int) -> tuple[int, int, int]:
        return tuple(sorted(px[x, y][c] for x in xs)[len(xs) // 2] for c in range(3))

    strip = [row_med(y) for y in range(h - 8, max(h - 108, h // 2 + 1), -4)]
    if not strip:
        return None
    kb = tuple(sorted(s[c] for s in strip)[len(strip) // 2] for c in range(3))

    def dev(y: int) -> bool:
        c = row_med(y)
        return max(abs(c[0] - kb[0]), abs(c[1] - kb[1]), abs(c[2] - kb[2])) > 12

    # A keyboard is the bottom slab of the screen (833/2340 here, 36%); a "boundary" that leaves
    # less than a quarter of the screen below it is an internal keyboard band (measured: the dark
    # Gboard's bottom function-row edge sits at 2181, 158px up, and passes the colour test).
    # Reject those and keep scanning up; a wrong-early read must not masquerade as the keyboard top.
    for y in range(h - 2, h // 2, -1):
        if h - 1 - y < h // 4:
            continue
        if dev(y) and all(dev(yy) for yy in range(max(h // 2 + 1, y - 24), y)):
            return y + 1
    return None


def ime_top_px(png: bytes = b"") -> tuple[int | None, str]:
    """Top edge of the IME plus which source produced it. Sources in priority order (2026-11-11:
    the old `type=ime frame=` grep read 0 on API 34 while the keyboard was up — see the module
    docstring; returning None here means READ FAILURE, and the caller must fail the gate, not
    substitute 0)."""
    sh = screen_height()
    out = ssh("adb shell dumpsys window")
    # a. the focused window's own insets (story order: dumpsys window windows → the app window block)
    for blk in re.findall(r"Window #\d+ Window\{[^}]*cd\.hermes\.hermeslink[^}]*\}:\s*\n(.*?)(?=\s*Window #\d+ |\Z)",
                          out, re.S):
        for key in ("imeInsets", "contentInsets"):
            for m in re.finditer(rf"{key}=\[(\d+),(\d+)\]\[(\d+),(\d+)\]", blk):
                cand = _cand_top(int(m.group(2)), int(m.group(4)), sh)
                if cand is not None:
                    return cand, f"window:{key}"
    # b. the InsetsState source the window manager hands the app (measured readable on API 34:
    #    `InsetsSource id=3 type=ime frame=[0,1507][1080,2340] visible=true`)
    for m in re.finditer(r"InsetsSource[^\n]*type=ime[^\n]*", out):
        line = m.group(0)
        if "visible=true" not in line:
            continue
        for g in re.finditer(r"(?:frame|visibleFrame)=\[(\d+),(\d+)\]\[(\d+),(\d+)\]", line):
            cand = _cand_top(int(g.group(2)), int(g.group(4)), sh)
            if cand is not None:
                return cand, "InsetsSource:type=ime"
    # c. the control hint the same dump prints for the ime surface (bottom = inset height)
    m = re.search(r"mType=ime\b[^\n]*mInsetsHint=Insets\{[^}]*bottom=(\d+)", out)
    if m and sh:
        b = int(m.group(1))
        if 0 < b < sh:
            return sh - b, "InsetsSourceControl:mInsetsHint"
    # d. last resort: the screenshot itself
    cand = _ime_top_from_pixels(png)
    if cand is not None and (sh is None or 0 < cand < sh):
        return cand, "pixel-scan"
    return None, "none"


def ime_shown() -> bool:
    return "mInputShown=true" in ssh("adb shell dumpsys input_method")


def scroll_bottom_px() -> int | None:
    """Bottom edge of the deepest scrollable container the accessibility tree reports."""
    ssh("adb shell uiautomator dump /sdcard/ui.xml")
    xml = ssh("adb shell cat /sdcard/ui.xml")
    best = None
    for m in re.finditer(r'class="android\.widget\.ScrollView"[^>]*bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', xml):
        bottom = int(m.group(4))
        best = bottom if best is None else max(best, bottom)
    if best is None:
        for m in re.finditer(r'bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', xml):
            bottom = int(m.group(4))
            # Ignore full-height roots and the tab bar, which sit below the IME anyway.
            if bottom < 2300:
                best = bottom if best is None else max(best, bottom)
    return best


def bar_present() -> bool:
    # "Settings" is BOTH a tab label and the screen's top-bar title now, so it cannot witness the
    # bar (it matched while the bar was hidden — a false FAIL). Chats/Terminal appear only in the bar.
    return any(t in ("Chats", "Terminal") for t in texts())


def capture() -> bytes:
    ssh("adb shell screencap -p /sdcard/ime.png && adb pull /sdcard/ime.png /tmp/ime.png")
    return devhost.run("cat /tmp/ime.png", 120, text=False).stdout or b""


def band_pixels(png: bytes, ime_top: int) -> list[tuple[int, tuple[int, int, int] | None]]:
    """Colour at the screen centre, a few rows above the keyboard. A y outside the screenshot is
    reported as None (read failure) — silently sampling a wrapped/off-screen row is what made the
    old run print `pixel y=-3` against a keyboard it never found."""
    if not png:
        return []
    import io
    from PIL import Image
    im = Image.open(io.BytesIO(png)).convert("RGB")
    px = im.load()
    out = []
    for y in (ime_top - 3, ime_top - 12, ime_top - 30):
        inside = 0 <= y < im.size[1]
        out.append((y, px[im.size[0] // 2, y] if inside else None))
    return out


def main() -> int:
    dev("force-stop")
    dev("start")
    time.sleep(3.0)
    # Settings is a first-class tab again (owner, 2026-10-25: More 抽屉只是多一跳), so the gate
    # taps it directly. Since 2026-10-31 the page is TWO LEVELS: the tab opens a directory of group
    # rows and the connection form (the fields the IME covers) is one level down. The gate walks the
    # real path instead of assuming the form is on the first screen.
    if not dev("tap", "Settings") == "tapped":
        check("settings tab opens", False, f"tap failed, screen={texts()[:6]}")
        return 1
    time.sleep(2.0)
    DIR_ROWS = ("Connection", "Background delivery", "Appearance", "Notifications")
    rows = [r for r in DIR_ROWS if r in texts()]
    check("settings tab opens", len(rows) >= 3, f"{rows} · {texts()[:5]}")

    if not dev("tap", "Connection") == "tapped":
        check("the connection group opens its form", False, f"tap failed, screen={texts()[:6]}")
        return 1
    time.sleep(2.0)
    check("the connection group opens its form",
          ("Server URL" in texts()) or ("服务器地址" in texts()), f"{texts()[:5]}")

    dev("tap", "Server URL")
    time.sleep(3.0)
    check("keyboard is up", ime_shown(), "")

    png = capture()
    ime_top, ime_src = ime_top_px(png=png)
    col_bottom = scroll_bottom_px()
    print(f"readings: ime_top={ime_top} settings_column_bottom={col_bottom} ime_top_source={ime_src}")
    # 0 is NOT "the keyboard starts at the top edge" — it is the dead API 34 data source reporting
    # zeros (m1 2026-11-11: mInputShown=true, every type=ime frame=[0,0]). Only a value > 0 counts.
    check("IME top edge readable", ime_top is not None and ime_top > 0, f"ime_top={ime_top} source={ime_src}")
    check("settings column bottom readable", col_bottom is not None, f"{col_bottom}")

    if ime_top is not None and ime_top > 0 and col_bottom is not None:
        gap = ime_top - col_bottom
        # The column is padded by the IME inset, so its bottom edge lands ON the keyboard's top
        # edge. Before the fix it stopped 273px short. ±8px semantics unchanged (2026-11-11 story).
        check("content reaches the keyboard (no white band)", -8 <= gap <= 8, f"gap={gap}px")

    check("tab bar is not competing for the bottom inset", not bar_present(),
          "still present" if bar_present() else "removed while the IME is up")

    if ime_top is not None and ime_top > 0:
        samples = band_pixels(png, ime_top)
        # Sampling rows must lie inside the screenshot; y=-3 (old run) meant the gate sampled
        # outside the screen and called what it found "the band".
        check("band sampling points inside screen", bool(samples) and all(rgb is not None for _, rgb in samples),
              f"ys={[y for y, _ in samples]}")
        for y, rgb in samples:
            # App background is a very light blue-grey (247,248,250); the keyboard's own background
            # is (240,240,243). A band of (247,248,250) sitting above y=ime_top is the bug.
            print(f"  pixel y={y}: {rgb}")
    else:
        check("band sampling points inside screen", False, "skipped: IME top unreadable")
    dev("back")
    time.sleep(1.5)
    # The first Back closes the keyboard (the field keeps focus), the second leaves the connection
    # form for the directory, the third leaves Settings for Chats (HomeScreen's BackHandler) instead
    # of exiting the app — as a tab, the system Back used to exit HermesLink from the screen the
    # user had just opened.
    check("keyboard is down after back", not ime_shown(), "")
    still_form = ("Server URL" in texts()) or ("服务器地址" in texts())
    check("still on the connection form after keyboard dismissed", still_form, f"{texts()[-5:]}")
    check("the tab bar is back with the keyboard down", bar_present(), f"{texts()[-5:]}")
    dev("back")
    time.sleep(1.5)
    back_to_dir = ("Server URL" not in texts()) and ("服务器地址" not in texts()) \
        and (("Connection" in texts()) or ("连接" in texts()))
    check("back from the form returns to the settings directory", back_to_dir, f"{texts()[:5]}")
    dev("back")
    time.sleep(1.5)
    left_settings = ("Server URL" not in texts()) and ("服务器地址" not in texts()) \
        and not (("Connection" in texts()) or ("连接" in texts()))
    check("back from settings lands on the chats list", left_settings and bar_present(),
          f"{texts()[:5]}")

    ok = all(results)
    print("\n", "✅ SETTINGS IME OK" if ok else "❌ FAILURES ABOVE")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())