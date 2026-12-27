#!/usr/bin/env python3
"""Device gate (A-386): 放大后的图片要能拖到**四个边**，且放大状态不许吞掉左右翻页。

两条缺陷（协调者代码复查 2026-11-23）：
  * 竖图拖不到上下边：旧码用 `size.width * (scale - 1) / 2` 算边界，X/Y 都用**宽度**，所以
    高而窄的图（竖图）纵向能拖的范围被按宽度截断 —— 拖不到图片的上下边；反过来横图会拖出画布。
  * 放大状态吞掉左右滑动：`scale > 1` 之后单指拖拽一律被当成平移消费，HorizontalPager 拿不到，
    于是放大后**翻不了下一张**。

修法（与 mac 侧 `PreviewPannable` 同一套算术，macos/Sources/HermesLink/ImagePreview.swift）：
  * 边界 = 逐轴的「适配后的内容比视口多出的那一半」（`zoomBounds`，纯函数，另有 JVM 单测钉住）；
  * 双击在 1x / 2x 间切换（mac 预览同款手势），放大后**单指纵向**拖动是平移，**横向**拖动在
    "横向无处可平移"（竖图放大后比屏幕窄）时交给 pager 翻页。

本门禁造两张**高而窄**的竖条图（200x2400，三段纯色），以「每条消息一张图」下发：
  * A：上红 / 中绿 / 下蓝；B：上黄 / 中青 / 下品红。
然后：打开查看器（中心 = 绿）→ 双击放大 → 上滑（拖到**下边**，中心应变蓝）→ 双击回 1x 再双击放大
→ 下滑（拖到**上边**，中心应变红）→ 放大状态下左滑（应翻到 B，中心应变青）。

旧码读数：上滑/下滑中心仍是绿（拖不到上下边），左滑不翻页（仍是 A 的某个色）→ 三条 FAIL。
反向（把 `zoomBounds` 换回 `size.width * (scale - 1) / 2`，或去掉放大态的横向放行）即红。

前置：靶上 App 必须已配对并连上网关。未配对时（重装 / 冷启动后屏上是设置页「未配置」）从不拨号：
`open_chat()` 打不开夹具建的会话、那张高窄图也点不到，逐条 FAIL —— 这是**夹具/环境未就绪**，记
SKIP(77) 不判产品红（M-471；与 device_pad_three_column / device_adaptive / device_load_older 同口径）。
判据本身的断言（四边拖动、放大态翻页、颜色读数）一字未改。

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_image_zoom_edges.py
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import sys
import time
import urllib.request

import aiohttp

import devhost

BASE = devhost.gw_base()
PKG = "cd.hermes.hermeslink"
RUN = str(int(time.time()))
NODE = f"zoom-node-{RUN}"
PROFILE = f"zoom-{RUN}"
NAMES = [f"zoomA-{RUN}.png", f"zoomB-{RUN}.png"]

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


def tall_png(bands: list[tuple[int, int, int]], nonce: int, width: int = 200, height: int = 2400) -> bytes:
    """A narrow, very tall PNG whose three horizontal bands are distinct solid colours.

    The shape is the point: fitted into a phone-shaped viewport the picture is height-limited, so its
    horizontal overflow is zero at 2x (a sideways drag must page) while its vertical overflow is large
    (a vertical drag must reach both edges).
    """
    from PIL import Image

    im = Image.new("RGB", (width, height))
    band = height // len(bands)
    for i, colour in enumerate(bands):
        top = i * band
        bottom = height if i == len(bands) - 1 else top + band
        im.paste(Image.new("RGB", (width, bottom - top), colour), (0, top))
    im.putpixel((0, 0), (bands[0][0], bands[0][1], (bands[0][2] + nonce) % 256))  # fresh bytes per run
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
                "msg_id": f"zoom-{RUN}-{i}", "text": "",
                "attachments": [{"media_id": mid}],
            }))
            await asyncio.sleep(0.25)
        await ws.close()


def shot_local() -> str:
    adb("shell", "screencap", "-p", "/sdcard/zoomshot.png", timeout=60)
    adb("pull", "/sdcard/zoomshot.png", "/tmp/zoomshot.png", timeout=60)
    devhost.pull("/tmp/zoomshot.png", "/tmp/zoomshot_local.png")
    return "/tmp/zoomshot_local.png"


def center_color() -> str:
    """The dominant colour of a small box at the screen centre ('red'/'green'/'blue'/'cyan'/…)."""
    try:
        from PIL import Image
        im = Image.open(shot_local()).convert("RGB")
        w, h = im.size
        r = g = b = 0
        n = 0
        for y in range(h // 2 - 30, h // 2 + 30, 6):
            for x in range(w // 2 - 30, w // 2 + 30, 6):
                p = im.getpixel((x, y))
                r += p[0]; g += p[1]; b += p[2]; n += 1
        r, g, b = r // n, g // n, b // n
        if r > 150 and g < 100 and b < 100:
            return "red"
        if g > 150 and r < 100 and b < 100:
            return "green"
        if b > 150 and r < 100 and g < 100:
            return "blue"
        if g > 150 and b > 150 and r < 100:
            return "cyan"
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


def _screen_wh() -> tuple[int, int]:
    raw = adb("shell", "wm", "size")
    for token in reversed(raw.split()):
        if "x" in token and token.replace("x", "").isdigit():
            w, h = token.split("x")
            return int(w), int(h)
    return 1080, 2400


def double_tap(x: int, y: int) -> None:
    """Two taps inside ONE `adb shell` (so the gap stays under the ~300 ms double-tap window).

    A double tap via two separate adb round-trips is >300 ms apart and lands as two single taps.
    """
    devhost.shell(f"adb shell 'input tap {x} {y}; input tap {x} {y}'", timeout=40)
    time.sleep(1.0)


def drag(x0: int, y0: int, x1: int, y1: int, ms: int = 300) -> None:
    adb("shell", "input", "swipe", str(x0), str(y0), str(x1), str(y1), str(ms))
    time.sleep(1.2)


def tap_desc_scrolling(name: str, tries: int = 6) -> bool:
    for _ in range(tries):
        if ui("desc", name) == "tapped":
            return True
        # Content moves down → older messages come in (the chat is newest-at-bottom).
        adb("shell", "input", "swipe", "540", "900", "540", "1900", "300")
        time.sleep(1.2)
    return False


def open_chat() -> bool:
    adb("shell", "am", "force-stop", PKG)
    time.sleep(1.0)
    adb("shell", "am", "start", "-n", f"{PKG}/.MainActivity",
        "--es", "hl_locale", "en",
        "--es", "hl_open_profile", PROFILE, "--es", "hl_open_node", NODE)
    deadline = time.time() + 25
    while time.time() < deadline:
        if NAMES[0] in screen() or PROFILE in screen():
            return True
        time.sleep(1.0)
    return False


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


def app_linked_probe(deadline_s: float = 15.0) -> str:
    """冷启动 App 并读它自己打出的 `endpoint …` logcat 行；返回 '' = 它没有连任何网关。

    靶上 App 未配对时（重装 / 冷启动停在设置页「未配置」）从不拨号：没有 endpoint 行，
    `open_chat()` 打不开夹具建的会话、那张高窄图也点不到，逐条 FAIL 会把**夹具/环境未就绪**读成
    产品红（#495：`desc=zoomA-….png`，60.6s）。这是前置不成立，不是产品缺陷（M-471），由 [main]
    转成 SKIP(77)。先 `logcat -c` 清窗口：旧会话的 endpoint 行会在重装后残留，把「未配对」误读成
    「已连接」（与 device_pad_three_column / device_adaptive 同口径）。只报读数、不判红绿。
    """
    adb("shell", "logcat", "-c")
    adb("shell", "am", "force-stop", PKG)
    time.sleep(1.0)
    adb("shell", "am", "start", "-n", f"{PKG}/.MainActivity", "--es", "hl_locale", "en")
    deadline = time.time() + deadline_s
    ep = ""
    while time.time() < deadline:
        ep = devhost.app_endpoint()
        if ep:
            break
        time.sleep(1.5)
    return ep


async def main() -> int:
    if not devhost.require_app_installed():
        return 1
    # 夹具 env 读不到（app token / DB 缺失）→ SKIP(77)，不判产品红：旧版调 `require_gateway_env()`
    # 打一条 FAIL 返回 1，账本读成产品红（judged nothing；M-471 禁止；与 device_pad_three_column /
    # device_adaptive / device_load_older 同口径）。
    if not devhost.env_value("HERMESLINK_APP_TOKEN") or not devhost.env_value("HERMESLINK_DB_URL"):
        print("SKIP  the gateway fixture env is available — 环境未配置：HERMESLINK_APP_TOKEN / "
              "HERMESLINK_DB_URL 读不到；夹具/环境未就绪，不判产品红"
              "（见 devhost.require_gateway_env / infra runbook staging.md）", flush=True)
        return 77
    app_tok = devhost._app_token()
    # 前置：靶 App 必须已配对并连上网关（夹具/环境未就绪 → SKIP(77)，不判产品红；M-471）。未配对时
    # 屏上是设置页「未配置」，open_chat() 打不开夹具建的会话、tap_desc_scrolling() 也找不到那张高窄
    # 图，逐条 FAIL 会把「靶没配好」读成产品红（#495 run 20261129-180747-0e03：`desc=zoomA-….png`，
    # 60.6s，而产品本身没被断言到）。
    if not app_linked_probe():
        print(f"SKIP  the target app is linked to a gateway — 靶上 App 未连上网关（未配对 / 未链接）："
              f"设备日志里没有任何 endpoint 行；属夹具/环境未就绪，不判产品红"
              f"（先 prepare_device 重配靶 → {BASE}）", flush=True)
        return 77
    node_tok = devhost.node_credential(NODE, app_tok)

    # Tall, narrow, three-band pictures (see tall_png): fitted into a phone viewport they are
    # height-limited, which is exactly the shape the bug was about.
    nonce = int(time.time()) % 200
    ids = [
        upload(app_tok, tall_png([(255, 0, 0), (0, 255, 0), (0, 0, 255)], nonce), NAMES[0]),
        upload(app_tok, tall_png([(255, 255, 0), (0, 255, 255), (255, 0, 255)], nonce + 1), NAMES[1]),
    ]
    print(f"seeded 2 tall images {ids}")
    await node_send_images(node_tok, ids)

    check("the seeded chat opens", open_chat(), "profile=" + PROFILE)
    tapped = tap_desc_scrolling(NAMES[0])
    check("the first tall picture is tappable in the chat", tapped, "desc=" + NAMES[0])

    w, h = _screen_wh()
    cx, cy = w // 2, h // 2
    if tapped:
        got = wait_center("green", 40)
        check("the viewer opens on the tall (green-middle) picture", got == "green", f"centre={got}")

        # --- zoom in, then drag UP: the bottom edge must come into view (centre → blue) -----------
        double_tap(cx, cy)
        drag(cx, int(h * 0.80), cx, int(h * 0.20))   # finger up → content moves up → see the bottom
        got = wait_center("blue", 12)
        check("zoomed: dragging up reaches the picture's BOTTOM edge (centre=blue)", got == "blue",
              f"centre={got} (old code clamps on width → stays green)")

        # --- reset to 1x, zoom again, drag DOWN: the top edge must come into view (centre → red) ---
        double_tap(cx, cy)   # 2x → 1x (resets the offset)
        double_tap(cx, cy)   # 1x → 2x
        drag(cx, int(h * 0.20), cx, int(h * 0.80))   # finger down → content moves down → see the top
        got = wait_center("red", 12)
        check("zoomed: dragging down reaches the picture's TOP edge (centre=red)", got == "red",
              f"centre={got} (old code clamps on width → stays green)")

        # --- a horizontal swipe while zoomed must still page (not be swallowed) -------------------
        drag(int(w * 0.85), cy, int(w * 0.15), cy, 250)   # left swipe → next picture (B, cyan middle)
        got = wait_center("cyan", 20)
        check("zoomed: a left swipe still advances to the next picture (centre=cyan)", got == "cyan",
              f"centre={got} (old code consumes the drag as pan → no page)")
        ui("back")

    _db_cleanup(NODE, ids)
    ok = all(results)
    print("\n" + ("✅ IMAGE ZOOM EDGES OK" if ok else "❌ FAILURES ABOVE"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
