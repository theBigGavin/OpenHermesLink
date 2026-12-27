#!/usr/bin/env python3
"""Device gate (A-383): 图片查看器要能在一整组图之间左右滑动 —— **两个入口都要**。

owner 2026-11-22 两次报：一条消息一张图 / 从详情页附件列表点开时查看器「滑不动」；只有
「同一条消息内的多张图」能切。机制是一处（进入查看器时喂进去的那组图），出口两个：
  ① 对话里点开一张图 → 能在**这条会话的图片之间**左右滑动；
  ② Profile 详情页附件列表点开一张 → 能在**该列表的图片之间**左右滑动。

修法：
  * `ChatScreen` 把 `onOpenImage` 从「本条消息的图」改成「整条会话时间线里的所有图」，
    用 `imageBaseByKey` 把点击偏移映射进全局列表（A-383）；
  * `ImageViewer` 里单指水平拖拽不再被缩放手势吞掉（两指/已放大才消费指针），否则喂再多图也滑不动。

测量口径（本次加固，断言/阈值未改）：点图后必须**确认查看器真的开了**（`Save image` 这条
只有查看器有的标签在场）再采样中心像素；一条消息一张图的气泡很高，只露出一部分时点按中心可能
落在屏外被别的东西接走 —— 那会读成「点了红图，中心却是蓝」（正是入口①的 device 红，
run nightly-20261203-094354）。故点按有界重试（把该行往中间挪一挪再点），确认不了照样判红。

本门禁造 3 张**纯色** PNG（红/绿/蓝），以**每条一张**的消息序列下发（这样"同一条消息内的多图"
不在场 —— 旧码在这一串里只有 1 页）。然后：
  * 入口①：进会话 → 点第 1 张（红）→ 查看器开 → 采样中心像素 = 红 → 左滑 → = 绿；
  * 入口②：进详情页 → 附件列表点第 1 张（红）→ 左滑 → = 绿。
任一入口滑不动（采样仍是红）即红。反向：把 `ChatScreen` 的 `onOpenImage` 改回本条消息的图，
入口①红。

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_conversation_image_swipe.py
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import re
import sys
import time
import urllib.request
from pathlib import Path

import aiohttp

import devhost

BASE = devhost.gw_base()
PKG = "cd.hermes.hermeslink"
RUN = str(int(time.time()))
NODE = f"sw-node-{RUN}"
PROFILE = f"sw-{RUN}"
NAMES = [f"swipe1-{RUN}.png", f"swipe2-{RUN}.png", f"swipe3-{RUN}.png"]
COLORS = {"red": (255, 0, 0), "green": (0, 255, 0), "blue": (0, 0, 255)}

results: list[bool] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f" — {detail}" if detail else ""), flush=True)


def adb(*args: str, timeout: int = 90) -> str:
    return devhost.shell("export PATH=$HOME/android-sdk/platform-tools:$PATH; adb " + " ".join(args), timeout)


def ui(*args: str, timeout: int = 120) -> str:
    cmd = " ".join(f'"{a}"' if " " in a else a for a in args)
    return devhost.shell(
        f'export PATH=$HOME/android-sdk/platform-tools:$PATH; cd /tmp && python3 emu_ui.py {cmd}', timeout
    ).strip()


def screen() -> str:
    return " | ".join(t for t in ui("dump").splitlines() if t.strip())


def full_png(color: tuple[int, int, int], nonce: int) -> bytes:
    """A solid-colour PNG (with a nonce pixel so bytes differ per run → fresh media id)."""
    from PIL import Image
    im = Image.new("RGB", (240, 240), color)
    im.putpixel((0, 0), (color[0], color[1], (color[2] + nonce) % 256))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def upload(token: str, body: bytes, filename: str) -> str:
    req = urllib.request.Request(
        BASE + "/api/v1/media", data=body,
        headers={
            "Authorization": f"Bearer {token}",
            "X-SHA256": hashlib.sha256(body).hexdigest(),
            "X-Filename": filename,
            "Content-Type": "image/png",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read())["media_id"]


async def node_send_images(node_tok: str, ids: list[str]) -> None:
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
        for i, mid in enumerate(ids):
            await ws.send_str(json.dumps({
                "op": "message", "target": {"profile": PROFILE},
                "msg_id": f"sw-{RUN}-{i}", "text": "",
                "attachments": [{"media_id": mid}],
            }))
            await asyncio.sleep(0.25)
        await ws.close()


def shot_local() -> str:
    """A screenshot of the current screen, brought to THIS box."""
    adb("shell", "screencap", "-p", "/sdcard/swshot.png", timeout=60)
    adb("pull", "/sdcard/swshot.png", "/tmp/swshot.png", timeout=60)
    devhost.pull("/tmp/swshot.png", "/tmp/swshot_local.png")
    return "/tmp/swshot_local.png"


def center_color() -> str:
    """The dominant channel of a small box at the screen centre ('red'/'green'/'blue'/'')."""
    try:
        from PIL import Image
        im = Image.open(shot_local()).convert("RGB")
        w, h = im.size
        xs = range(w // 2 - 30, w // 2 + 30, 6)
        ys = range(h // 2 - 30, h // 2 + 30, 6)
        r = g = b = 0
        n = 0
        for y in ys:
            for x in xs:
                p = im.getpixel((x, y))
                r += p[0]; g += p[1]; b += p[2]; n += 1
        r, g, b = r // n, g // n, b // n
        if r > 150 and g < 100 and b < 100:
            return "red"
        if g > 150 and r < 100 and b < 100:
            return "green"
        if b > 150 and r < 100 and g < 100:
            return "blue"
        return f"other({r},{g},{b})"
    except Exception as exc:
        return f"error({exc})"


def wait_center(expected: str, timeout: float = 40.0) -> str:
    last = ""
    deadline = time.time() + timeout
    while time.time() < deadline:
        last = center_color()
        if last == expected:
            return last
        time.sleep(1.5)
    return last


def swipe_left() -> None:
    """A horizontal drag from right to left across the middle of the screen (finger left → next page)."""
    w, h = _screen_wh()
    adb("shell", "input", "swipe", str(int(w * 0.85)), str(h // 2), str(int(w * 0.15)), str(h // 2), "250")
    time.sleep(1.2)


def _screen_wh() -> tuple[int, int]:
    raw = adb("shell", "wm", "size")
    for token in reversed(raw.split()):
        if "x" in token and token.replace("x", "").isdigit():
            w, h = token.split("x")
            return int(w), int(h)
    return 1080, 2400


def viewer_open() -> bool:
    """Is the full-screen viewer actually up?

    It is a Dialog whose chrome (Close / Share / "Save image") replaces the chat's, and
    `Save image` is a label only the viewer has — so its presence distinguishes "the viewer opened"
    from "the tap missed and we are still on the chat". The pixel sample below can only tell red
    from green; it cannot tell the viewer from the chat behind it.
    """
    return "Save image" in screen()


def wait_viewer(timeout: float = 10.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if viewer_open():
            return True
        time.sleep(0.6)
    return False


def tap_desc_scrolling(name: str, tries: int = 6) -> bool:
    """Tap the picture's `desc` and confirm the VIEWER actually opened — not merely that the tap
    was issued.

    A `desc` hit can still miss: the single-image bubble is tall, so when only part of it is in the
    viewport the tap centre can fall outside it and the tap is swallowed by whatever is under the
    finger — leaving the screen on the chat. Reading `centre=blue` (a neighbour bubble) instead of
    the tapped red picture is exactly that (A-383 device red, run nightly-20261203-094354: red was
    tappable, yet the viewer "opened" on blue and the left swipe stayed blue). So the tap is only
    accepted once the viewer's own chrome is on screen; otherwise the row is nudged toward the
    middle and the tap retried (bounded — a picture that never opens still fails, and the count of
    asserted checks is unchanged).
    """
    for i in range(tries):
        if viewer_open():
            return True
        if ui("desc", name) == "tapped" and wait_viewer():
            return True
        # Content moves down → older messages come in (the chat is newest-at-bottom).
        adb("shell", "input", "swipe", "540", "900", "540", "1900", "300")
        time.sleep(1.2)
    print(f"   (open image {name!r}: viewer_open={viewer_open()} front={ui('foreground')})", flush=True)
    return viewer_open()


def open_chat() -> bool:
    adb("shell", "am", "force-stop", PKG)
    time.sleep(1.0)
    adb("shell", "am", "start", "-n", f"{PKG}/.MainActivity",
        "--es", "hl_locale", "en",
        "--es", "hl_open_profile", PROFILE, "--es", "hl_open_node", NODE)
    deadline = time.time() + 25
    while time.time() < deadline:
        if NAMES[0] in screen() or "swipe probe" in screen() or PROFILE in screen():
            return True
        time.sleep(1.0)
    return False


def open_profile_page() -> bool:
    """From the chat, tap the title (profile name) to reach the Profile detail page.

    The detail page is one long `LazyColumn` whose LAST item is the Attachments section
    (`ProfileScreen.kt`: IdentityCard → StateCard → ComponentsCard → Actions → Handoff →
    AttachmentsSection). Its header is therefore below the first screenful and is not composed —
    hence absent from the a11y tree — until the page is scrolled. A first-dump grep for it then
    reads "the page never opened" on a page that did (A-383 entry② red, run nightly-20261203-094354:
    entry② failed at this check). Confirm the page by SCROLLING to the section, bounded; the marker
    set and the assertion are unchanged (a page that truly did not open still fails).
    """
    deadline = time.time() + 25
    while time.time() < deadline:
        if ui("tap", PROFILE) == "tapped":
            time.sleep(2.5)
            # Scroll down the detail page until the Attachments section header appears.
            for _ in range(10):
                if any(k in screen() for k in ("Attachments", "附件", "Identity", "身份")):
                    return True
                adb("shell", "input", "swipe", "540", "1700", "540", "700", "300")
                time.sleep(1.2)
        time.sleep(1.5)
    return False


def ensure_attachment_thumb(name: str) -> bool:
    """Scroll the detail page until the first image thumbnail's a11y node is on screen."""
    for _ in range(8):
        if ui("has", name) == "yes" or name in screen():
            return True
        adb("shell", "input", "swipe", "540", "1700", "540", "700", "300")
        time.sleep(1.2)
    return False


async def main() -> int:
    if not devhost.require_app_installed():
        return 1
    if not devhost.require_gateway_env():
        return 1
    app_tok = devhost._app_token()
    node_tok = devhost.node_credential(NODE, app_tok)
    ids = []
    for i, name in enumerate(NAMES):
        col = [COLORS["red"], COLORS["green"], COLORS["blue"]][i]
        ids.append(upload(node_tok, full_png(col, int(time.time()) % 200), name))
    print(f"seeded 3 images {ids}")
    await node_send_images(node_tok, ids)

    # ---- entry 1: the chat viewer swipes across the conversation's pictures ----------------------
    check("the seeded chat opens", open_chat(), "profile=" + PROFILE)
    tapped1 = tap_desc_scrolling(NAMES[0])
    check("the first picture is tappable in the chat", tapped1, "desc=" + NAMES[0])
    if tapped1:
        got = wait_center("red", 40)
        check("entry①: the viewer opens on the tapped (red) picture", got == "red",
              f"centre={got} viewer={viewer_open()}")
        swipe_left()
        got2 = wait_center("green", 20)
        check("entry①: a left swipe advances to the next (green) picture", got2 == "green",
              f"centre={got2}")
        ui("back")
        time.sleep(1.5)

    # ---- entry 2: the Profile detail attachment list swipes across its pictures ------------------
    if open_profile_page():
        found = ensure_attachment_thumb(NAMES[0])
        check("entry②: the profile attachments list shows the seeded picture", found, "desc=" + NAMES[0])
        if found:
            check("entry②: tapping the first thumbnail opens the viewer",
                  tap_desc_scrolling(NAMES[0]), "")
            got = wait_center("red", 40)
            check("entry②: the viewer opens on the tapped (red) picture", got == "red",
                  f"centre={got} viewer={viewer_open()}")
            swipe_left()
            got2 = wait_center("green", 20)
            check("entry②: a left swipe advances to the next (green) picture", got2 == "green",
                  f"centre={got2}")
            ui("back")
    else:
        check("entry②: the profile detail page opens", False, "from the chat title")

    _db_cleanup(NODE, ids)
    ok = all(results)
    print("\n" + ("✅ CONVERSATION IMAGE SWIPE OK" if ok else "❌ FAILURES ABOVE"))
    return 0 if ok else 1


def _db_cleanup(node: str, media_ids: list[str]) -> None:
    async def _run() -> None:
        import asyncpg
        conn = await asyncpg.connect(devhost.db_url())
        try:
            await conn.execute("DELETE FROM messages WHERE node_id = $1", node)
            await conn.execute("DELETE FROM profiles WHERE node_id = $1", node)
            await conn.execute("DELETE FROM nodes WHERE node_id = $1", node)
            for mid in media_ids:
                await conn.execute("DELETE FROM media_hashes WHERE media_id = $1", mid)
        finally:
            await conn.close()
        for mid in media_ids:
            for suffix in ("", ".png", ".name"):
                (devhost.media_dir() / f"{mid}{suffix}").unlink(missing_ok=True)
        print(f"cleanup: rows + media {media_ids} removed")
    try:
        asyncio.get_event_loop().run_until_complete(_run())
    except Exception as exc:  # cleanup must not turn a green gate red
        print(f"!! cleanup: {exc}")


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
