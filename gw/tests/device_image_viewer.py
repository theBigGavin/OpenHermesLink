#!/usr/bin/env python3
"""Device check: tapping an image opens the full-screen viewer (report P1-1).

A node message carries a single `media` URL (node→app attachments are a separate gap, report §9-3),
which is exactly the legacy branch the viewer has to cover: tap the picture, get a full-screen
dialog, close it, land back in the chat.

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_image_viewer.py
"""

import asyncio
import base64
import hashlib
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import aiohttp

import devhost

HOST = devhost.HOST  # "" = 本机 adb；远端由 HERMESLINK_DEV_HOST 指定（见 devhost.py）
BASE = os.environ.get("HERMESLINK_GW_BASE", "http://127.0.0.1:9890")
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
RUN = str(int(time.time()))
NODE = f"img-node-{RUN}"
PROFILE = f"img-{RUN}"

# A 2x2 PNG: enough for Coil to decode, small enough to inline.
# A 120x90 SOLID MAGENTA png. The previous fixture was a 2x2 image with one red pixel and the rest
# transparent, while the detector below looks for magenta (r>200, g<80, b>200) - so this gate could
# never pass, and the "the picture did not render" verdict it produced was its own arithmetic. A real
# size also keeps the check honest: a 2-pixel strip is not what a user sees when a screenshot arrives.
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAHgAAABaCAIAAAD8YgW4AAAA3UlEQVR4nO3QwREAEADAMOy/M1Oo"
    "h2SCXucee3Dfeh3wC6MjRkeMjhgdMTpidMToiNERoyNGR4yOGB0xOmJ0xOiI0RGjI0ZHjI4YHTE6"
    "YnTE6IjREaMjRkeMjhgdMTpidMToiNERoyNGR4yOGB0xOmJ0xOiI0RGjI0ZHjI4YHTE6YnTE6IjR"
    "EaMjRkeMjhgdMTpidMToiNERoyNGR4yOGB0xOmJ0xOiI0RGjI0ZHjI4YHTE6YnTE6IjREaMjRkeM"
    "jhgdMTpidMToiNERoyNGR4yOGB0xOmJ0xOiI0RGjI0ZHjI4YHTE6YnTE6IjREaMjRkeMjhgdMTpi"
    "dMToiNERoyNGR4yOGB0xOmJ0xOiI0RGjI0ZHjI4YHTE6YnTE6IjREaMjRkeMjhgdMTpidMToiNER"
    "oyNGR4yOGB0xOmJ0xOiI0ZEDANQCskGAg2oAAAAASUVORK5CYII="
)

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


def screen():
    return [t for t in dev("dump").splitlines() if t.strip()]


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


def fixture() -> bytes:
    """A magenta picture whose BYTES differ every run.

    Reusing identical bytes means the same media id every time, and that id's first fetch can fail for
    reasons of its own (a file that was missing when it was first handed out, a negative cache in the
    client). Measured: the same 120x90 magenta URL rendered nothing on every run while a brand-new URL
    of the same size rendered 426,503 magenta pixels - a fixed fixture would have kept reporting a
    product failure that was really a stale link.
    """
    try:
        import io
        from PIL import Image
        im = Image.new("RGB", (121, 90), (255, 0, 255))
        im.putpixel((0, 0), (255, 0, 200 + (int(time.time()) % 55)))  # nonce: different bytes, same look
        buf = io.BytesIO()
        im.save(buf, "PNG")
        return buf.getvalue()
    except Exception:
        return PNG


def upload_png(app_tok: str) -> tuple[str, str]:
    body = fixture()
    digest = hashlib.sha256(body).hexdigest()
    req = urllib.request.Request(
        BASE + "/api/v1/media", data=body,
        headers={
            "Authorization": f"Bearer {app_tok}",
            "X-SHA256": digest,
            "X-Filename": f"viewer-{RUN}.png",
            "Content-Type": "image/png",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        body = json.loads(resp.read())
    return body["media_id"], body["url"]


async def main():
    env = tokens()
    app_tok = env.get("HERMESLINK_APP_TOKEN", "")
    # 共享 node token 在 STRICT=1 下被网关拒绝（401）；给本次一次性节点自己 mint。
    node_tok = devhost.node_credential(NODE)
    if not app_tok or not node_tok:
        print("!! tokens missing")
        return 1

    media_id, url = upload_png(app_tok)
    print(f"uploaded {media_id}")

    await node_action(node_tok, [
        {"op": "message", "target": {"profile": PROFILE},
         "msg_id": f"img-{RUN}", "text": "picture below", "media": url},
    ])
    # Open the chat by deep link, not by tapping its name in the list: a dev device accumulates probe
    # profiles (cs-*, dg-*, bm-*...) and a by-name tap then lands on the wrong row, which reads as
    # "the picture did not render" while the screenshot is actually the contact list.
    dev("force-stop")
    time.sleep(1.0)
    adb("shell", "am", "start", "-n", "cd.hermes.hermeslink/.MainActivity",
        "--es", "hl_open_profile", PROFILE, "--es", "hl_open_node", NODE)
    time.sleep(7.0)
    check("image message renders in the chat", "picture below" in screen(),
          f"screen={screen()[:10]}")

    # Locate the picture by its PIXELS, not by a UI node or a guessed offset: Compose renders the
    # whole screen into one AndroidComposeView (no ImageView to find), and the image sits above the
    # caption. The test uploads a solid magenta bitmap, so "where is magenta" is the answer — and
    # if there is no magenta at all, that is a real "the image did not load" finding.
    # The picture arrives asynchronously: the bubble composes, then the fetch starts, then the decode.
    # A single screenshot right after the text appears measures the wrong moment - it reported "no
    # picture" while logcat showed the fetch beginning two seconds later. Poll instead, and report how
    # long it took: "visible after N ms" is the number a user cares about.
    target = None
    waited = 0
    for attempt in range(8):
        adb("shell", "screencap", "-p", "/sdcard/shot.png")
        adb("pull", "/sdcard/shot.png", "/tmp/shot.png")
        devhost.pull("/tmp/shot.png", "/tmp/shot_local.png")
        try:
            from PIL import Image
            probe = Image.open("/tmp/shot_local.png").convert("RGB")
            pw, ph = probe.size
            hits = sum(
                1 for y in range(0, ph, 6) for x in range(0, pw, 6)
                if (lambda p: p[0] > 200 and p[1] < 80 and p[2] > 200)(probe.getpixel((x, y)))
            )
            if hits > 20:
                print(f"the picture is on screen after ~{waited}ms ({hits} samples)")
                break
        except Exception as exc:
            print("screenshot analysis failed:", exc)
        time.sleep(2.0)
        waited += 2000
    try:
        from PIL import Image
        img = Image.open("/tmp/shot_local.png").convert("RGB")
        w, h = img.size
        xs, ys = [], []
        for y in range(0, h, 3):
            for x in range(0, w, 3):
                r_, g_, b_ = img.getpixel((x, y))
                if r_ > 200 and g_ < 80 and b_ > 200:
                    xs.append(x); ys.append(y)
        if len(xs) > 500:
            target = (sum(xs) // len(xs), sum(ys) // len(ys))
            print(f"magenta region: {len(xs)} samples, centre={target}, image={w}x{h}")
        else:
            print(f"no magenta in the screenshot ({len(xs)} samples, image={w}x{h})")
    except Exception as exc:
        print("screenshot analysis failed:", exc)
    check("the picture actually rendered (magenta pixels on screen)", target is not None)
    if target is None:
        rows = screen()
        check("could not locate the picture", False, f"screen={rows[:12]}")
    else:
        adb("shell", "input", "tap", str(target[0]), str(target[1]))
        time.sleep(2.5)
        rows = screen()
        # The viewer is a Dialog: its own chrome (Close / Share / Save image) replaces the chat's.
        check("tapping the image opens the full-screen viewer",
              "Close" in rows and "Save image" in rows and not any("Attach image" in t for t in rows),
              f"screen={rows[:8]}")
        dev("back")
        time.sleep(1.5)
        rows = screen()
        check("closing the viewer returns to the chat",
              any("Attach image" in t for t in rows), f"screen={rows[:10]}")

    sys.path.insert(0, "/home/user/hermes_space/hermeslink/gw")
    from hermeslink_gateway.store import Store
    store = Store(env.get("HERMESLINK_DB_URL", ""))
    await store.connect()
    try:
        async with store.pool.acquire() as conn:
            await conn.execute("DELETE FROM messages WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM profiles WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM nodes WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM media_hashes WHERE media_id = $1", media_id)
        print(f"cleanup: rows + media {media_id} deleted")
    finally:
        await store.close()
    for suffix in ("", ".png", ".name"):
        devhost.run(f"rm -f /home/user/hermeslink/media/{media_id}{suffix}")
    dev("back")
    dev("desc", "Refresh")

    ok = all(results)
    print("\n", "✅ IMAGE VIEWER OK" if ok else "❌ FAILURES ABOVE")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
