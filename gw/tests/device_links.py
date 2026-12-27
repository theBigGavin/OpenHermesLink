#!/usr/bin/env python3
"""Device check (§13-②): links are tappable end to end, and taps don't hit the copy gesture.

Four cells against a probe profile, seeded over the node websocket:
  1. bare URL  — tap opens the browser, and the block's tap-to-copy must NOT fire;
  2. markdown link [text](url) — tap opens the browser;
  3. URL inside a code block — must NOT be a link: tap copies the block (Toast), app stays focused;
  4. select-text mode — long-press → 选择文字, then tapping the URL selects text instead of
     navigating (app stays focused, no browser).

"Browser opened" is read from `dumpsys window` (mCurrentFocus leaves the app); "copy fired" from
the Toast window. Both are window-manager readings, not pixels.

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_links.py
"""

import asyncio
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import aiohttp

import devhost
import device_ui as ui

HOST = devhost.HOST  # "" = 本机 adb；远端由 HERMESLINK_DEV_HOST 指定（见 devhost.py）
BASE = os.environ.get("HERMESLINK_GW_BASE", "http://127.0.0.1:9890")
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
RUN = str(int(time.time()))
NODE = f"link-node-{RUN}"
PROFILE = f"link-{RUN}"
BARE_URL = f"https://example.com/bare-{RUN}"
MD_TEXT = f"tapme-{RUN}"
MD_URL = f"https://example.com/md-{RUN}"
CODE_URL = f"https://example.com/code-{RUN}"
PKG = "cd.hermes.hermeslink"

results = []


def check(label, ok, detail=""):
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def tokens():
    out = {}
    for line in ENV_FILE.read_text().splitlines():
        if "=" in line and line.startswith("HERMESLINK_"):
            k, v = line.split("=", 1)
            out[k] = v.strip()
    return out


def adb(*args: str, timeout: int = 60) -> str:
    """设备侧 adb；本机还是远端由 devhost 决定。"""
    return devhost.shell("adb " + " ".join(args), timeout).strip()


def dev(*args: str, timeout: int = 90) -> str:
    cmd = " ".join(f'"{a}"' if " " in a else a for a in args)
    out = devhost.run(f'export PATH=$HOME/android-sdk/platform-tools:$PATH; cd /tmp && python3 emu_ui.py {cmd}', timeout)
    return (out.stdout or "").strip()


def focus() -> str:
    """The window that actually holds focus on the display (see `device_ui.focused_window`).

    `dumpsys window` prints one `mCurrentFocus` per root task and the block order is not z-order,
    so taking the first one read the app while Chrome was on screen (measured 2026-11-03: two cells
    reported "browser did not open" seconds after it had).
    """
    return ui.focused_window()


def wait_left_app(timeout: float = 10.0) -> tuple[bool, str]:
    """Poll until the app is no longer the focused window; returns (left, last focus reading)."""
    end = time.time() + timeout
    f = focus()
    while time.time() < end:
        f = focus()
        if PKG not in f:
            return True, f
        time.sleep(0.5)
    return False, f


def toast_up() -> bool:
    # A copy Toast is a window of its own; uiautomator never includes it in the dump.
    return "Toast" in adb("shell", "dumpsys", "window", "windows")


def screen_texts() -> str:
    return dev("dump")


async def node_action(node_tok: str, frames: list[dict]) -> None:
    async with aiohttp.ClientSession() as session:
        ws = await session.ws_connect(
            BASE.replace("http", "ws") + "/node",
            headers={"Authorization": f"Bearer {node_tok}"},
        )
        await ws.send_str(json.dumps({
            "op": "hello", "protocol": 1, "node": NODE,
            "profiles": [PROFILE], "since_seq": 0,
        }))
        await asyncio.sleep(0.3)
        for frame in frames:
            await ws.send_str(json.dumps(frame))
            await asyncio.sleep(0.2)
        await asyncio.sleep(0.3)
        await ws.close()


def find_point(needle: str) -> tuple[int, int] | None:
    out = devhost.run("export PATH=$HOME/android-sdk/platform-tools:$PATH; cd /tmp && python3 -c \""
         "import emu_ui\n"
         f"n = emu_ui.find({needle!r}, contains=True)\n"
         "print('NONE') if n is None else print(n['center'][0], n['center'][1])\n"
         "\"", 90).stdout.strip()
    if out == "NONE" or not out:
        return None
    x, y = (int(v) for v in out.split())
    return x, y


def tap_node_center(needle: str) -> tuple[int, int] | None:
    """Tap the centre of the node whose text contains needle; returns the tapped point."""
    pt = find_point(needle)
    if pt is not None:
        adb("shell", "input", "tap", str(pt[0]), str(pt[1]))
    return pt


def long_press(x: int, y: int) -> None:
    # Delegate to the shared helper (see device_ui.long_press): a zero-distance `input swipe` is
    # treated as a tap regardless of duration on this emulator (measured: it opened the link under
    # the finger). Keeping one implementation stops the gates from drifting.
    ui.long_press(x, y)


def _inside(box, x: int, y: int) -> bool:
    return box[0] <= x <= box[2] and box[1] <= y <= box[3]


def _center(box) -> tuple[int, int]:
    return (box[0] + box[2]) // 2, (box[1] + box[3]) // 2


def stamp_hold_point() -> tuple[tuple[int, int] | None, str]:
    """Where to long-press for the URL bubble's own menu: (point, "") or (None, why).

    The menu hangs on the bubble (`AppBubble.bubbleModifier` = combinedClickable), while the text
    inside it belongs to the SelectionContainer — holding text there starts a text selection
    instead (v0.4 footer change). So the anchor is the bubble's clock row: inside the bubble and
    outside the selection surface.

    Both halves are read off one a11y dump instead of assumed:
      * the URL must sit inside a clickable bubble container;
      * the clock must sit inside **that** container. `showStamp` draws one clock per sender run, so
        an earlier bubble's clock arms another message and the tap on the URL still navigates.

    The previous version shipped this as an inline device-side one-liner that indexed `n['box']`
    while `emu_ui.nodes()` only returns `text/desc/center`. The KeyError went to stderr, which
    `devhost.run` drops, so `hold` became None, no press happened, and the failure read as
    "menu missing" on a screen that was perfectly fine (measured 2026-11-03). Hence: compute here,
    in-process, and say why when the anchor does not exist.
    """
    dump = ui.dump_nodes()
    url = next((n for n in dump if n["text"] and BARE_URL in n["text"]), None)
    if url is None:
        return None, f"URL bubble not on screen (nodes={len(dump)})"
    cx, cy = _center(url["box"])
    bubbles = [n for n in dump if n["clickable"] == "true" and _inside(n["box"], cx, cy)]
    if not bubbles:
        return None, f"URL at {url['box']} is not inside a clickable bubble"
    bubble = min(bubbles, key=lambda n: (n["box"][2] - n["box"][0]) * (n["box"][3] - n["box"][1]))
    clocks = [n for n in dump
              if n["text"] and re.fullmatch(r"\d{2}:\d{2}", n["text"])
              and _inside(bubble["box"], *_center(n["box"]))]
    if not clocks:
        return None, (f"no clock row inside the URL's bubble {bubble['box']} — only the last bubble "
                      f"of a sender run carries the stamp; seed the URL message last")
    return _center(clocks[0]["box"]), ""


async def main() -> int:
    env = tokens()
    # 共享 node token 在 STRICT=1 下被网关拒绝（401）；给本次一次性节点自己 mint。
    node_tok = devhost.node_credential(NODE)
    if not node_tok:
        print("!! node token missing")
        return 1

    await node_action(node_tok, [
        # The URL message is seeded LAST on purpose: `showStamp` draws one clock per sender run, so
        # only the final bubble carries the stamp — and cell 4's anchor is the stamp *inside the URL's
        # own bubble*. With the URL first, the nearest stamp belonged to the code bubble, so
        # "select text" armed another message and the tap on the URL still opened the browser.
        {"op": "message", "target": {"profile": PROFILE},
         "msg_id": f"lk-md-{RUN}", "text": f"[{MD_TEXT}]({MD_URL})"},
        {"op": "message", "target": {"profile": PROFILE},
         "msg_id": f"lk-code-{RUN}", "text": f"```\n{CODE_URL}\n```"},
        {"op": "message", "target": {"profile": PROFILE},
         "msg_id": f"lk-bare-{RUN}", "text": BARE_URL},
    ])
    # 用深链直接开会话，别在列表里按名字点：列表行标题是 "node · profile"，一台开发机上还堆着
    # 几十个探针会话，点错行的结果是"在别人的会话里判断链接"（实测 2026-11-02：
    # 屏幕上全是 Provider temporarily unavailable，六条断言全红）。深链是 App 自己的调试通道，
    # 打开的就是用户能看到的那一页。
    dev("force-stop")
    time.sleep(0.8)
    dev("start")
    time.sleep(2.0)
    dev("desc", "Refresh")
    time.sleep(2.5)
    dev("force-stop")
    time.sleep(0.8)
    devhost.run(f"export PATH=$HOME/android-sdk/platform-tools:$PATH; adb shell am start -n "
                f"{PKG}/.MainActivity --es hl_open_profile {PROFILE} --es hl_open_node {NODE}", 90)
    for _ in range(10):
        time.sleep(1.2)
        if BARE_URL in screen_texts():
            break
    time.sleep(1.0)

    texts = screen_texts()
    check("chat renders bare URL / markdown link / code block",
          BARE_URL in texts and MD_TEXT in texts and CODE_URL in texts,
          texts[:200].replace("\n", " | "))

    # 1) bare URL: tap → browser, and no copy Toast.
    pt = tap_node_center(BARE_URL)
    left, f = wait_left_app()
    check("tapping a bare URL opens the browser", pt is not None and left, f"focus={f}")
    check("the link tap does NOT trigger block copy", not toast_up(), "")
    adb("shell", "input", "keyevent", "4")
    time.sleep(1.5)

    # 2) markdown link: tap the anchor text → browser.
    pt = tap_node_center(MD_TEXT)
    left, f = wait_left_app()
    check("tapping a markdown link opens the browser", pt is not None and left, f"focus={f}")
    adb("shell", "input", "keyevent", "4")
    time.sleep(1.5)

    # 3) code block: URL must not be a link — tap copies the block instead.
    pt = tap_node_center(CODE_URL)
    time.sleep(0.5)
    copied = toast_up()
    time.sleep(1.2)
    f = focus()
    check("code block URL is not a link (tap copies, browser stays shut)",
          pt is not None and copied and PKG in f,
          f"toast={copied} focus={f}")

    # 4) select-text mode: enter via the bubble's NON-link area (the timestamp row under the
    # text — holding the link itself is a deliberate no-op: a link opens on tap, full stop),
    # then tapping the URL must select text, not navigate.
    # The previous cell opened Chrome and came back; on this build that can land on the CHATS LIST
    # rather than the chat (measured: the menu then "missing" while the list was on screen). Make the
    # precondition explicit instead of assuming the screen survived.
    if find_point(BARE_URL) is None:
        dev("tap-contains", PROFILE)
        for _ in range(8):
            time.sleep(1.0)
            if find_point(BARE_URL) is not None:
                break
    pt = find_point(BARE_URL)
    if pt is not None:
        hold, why = stamp_hold_point()
        if hold is None:
            check("select-text mode: tapping the URL does not navigate", False, why)
        else:
            long_press(hold[0], hold[1])
            menu = screen_texts()
            if "选择文字" in menu or "Select text" in menu:
                dev("tap-contains", "选择文字") if "选择文字" in menu else dev("tap-contains", "Select text")
                time.sleep(1.2)
                # 选择态**在界面上没有独立标记**：菜单点了就关，"完成"只出现在重新长按后的菜单里。
                # 所以不能用 "屏幕上有没有 Done" 当判据（实测 2026-11-02：print 出 entered=False，
                # 但同一串动作在探针里点链接确实不跳）。这里只记录一句观测，真正的判据是下面的焦点。
                print(f"      (select mode requested at {hold}; screen={screen_texts()[:120]})", flush=True)
                tap_node_center(BARE_URL)
                time.sleep(1.5)
                f = focus()
                check("select-text mode: tapping the URL does not navigate",
                      PKG in f, f"focus={f} hold={hold}")
                adb("shell", "input", "keyevent", "4")  # leave selection mode
                time.sleep(1.0)
            else:
                check("select-text mode: tapping the URL does not navigate", False,
                      f"menu missing after long-press at {hold} — screen={menu[:160]!r}")
    else:
        check("select-text mode: tapping the URL does not navigate", False, "bubble not found")

    # Cleanup: probe rows out of the store, app back to the contact list.
    sys.path.insert(0, "/home/user/hermes_space/hermeslink/gw")
    from hermeslink_gateway.store import Store
    store = Store(env.get("HERMESLINK_DB_URL", ""))
    await store.connect()
    try:
        async with store.pool.acquire() as conn:
            await conn.execute("DELETE FROM messages WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM profiles WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM nodes WHERE node_id = $1", NODE)
        print(f"cleanup: rows for {NODE} deleted")
    finally:
        await store.close()
    adb("shell", "input", "keyevent", "4")
    dev("back")

    ok = all(results)
    print("\n", "✅ LINKS OK" if ok else "❌ FAILURES ABOVE")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
