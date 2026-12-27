#!/usr/bin/env python3
"""Device check: an image-only message occupies the bubble width, not a sliver.

Owner report 2026-10-23 ("图片气泡超窄"): the sent picture rendered inside a ~136 px strip of an
1116 px pane. Cause: the message bubble sizes itself with `width(IntrinsicSize.Max)`, and a
picture reports no intrinsic width — with blank text the bubble had nothing to size from and
collapsed to its padding. Fix: a message with blank text and attachments/media takes
`fillMaxWidth()` instead, so the bubble is the usual 82%-of-window width.

How this is measured: the probe picture is a solid cyan 240x180 PNG, so the rendered bubble is a
single large cyan region. Its bounding box must cover most of the bubble width — a collapsed
bubble is a thin strip and fails by an order of magnitude.

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_image_only_bubble.py
"""

import asyncio
import hashlib
import json
import os
import struct
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import zlib
from pathlib import Path

import aiohttp
from PIL import Image

import devhost
import device_ui as ui

HOST = devhost.HOST  # "" = 本机 adb；远端由 HERMESLINK_DEV_HOST 指定（见 devhost.py）
BASE = os.environ.get("HERMESLINK_GW_BASE", "http://127.0.0.1:9890")
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
RUN = str(int(time.time()))
NODE = f"io-node-{RUN}"
PROFILE = f"io-{RUN}"
CYAN = (0, 200, 255)
MIN_WIDTH_FRACTION = 0.6   # the bubble is 82% of the window; a collapsed one is ~12%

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


def ssh(cmd: str, timeout: int = 90) -> str:
    """设备侧命令；本机还是远端由 devhost 决定。"""
    return devhost.shell(cmd, timeout)


def adb(*args: str, timeout: int = 60) -> str:
    return ssh("export PATH=$HOME/android-sdk/platform-tools:$PATH; adb " + " ".join(args), timeout)


def dev(*args: str, timeout: int = 90) -> str:
    cmd = " ".join(f'"{a}"' if " " in a else a for a in args)
    return ssh(f'export PATH=$HOME/android-sdk/platform-tools:$PATH; cd /tmp && python3 emu_ui.py {cmd}',
               timeout).strip()


def _save_diag(tag: str, text: str) -> None:
    """Leave a dump on the device host (/tmp) so it survives hlopd's truncated reading."""
    import base64
    b64 = base64.b64encode(text.encode()).decode()
    devhost.shell(f"echo {b64} | base64 -d > /tmp/hl-a504-{tag}.txt")


def cleanup_rows() -> None:
    """Delete this run's rows/nodes so a gate leaves nothing behind (AGENTS §11.7.1)."""
    for sql in (
        f"delete from messages where node_id='{NODE}'",
        f"delete from nodes where node_id='{NODE}'",
    ):
        subprocess.run(
            ["docker", "exec", "hermeslink-pg", "psql", "-U", "hermeslink", "-d", devhost.db_name(),
             "-q", "-c", sql],
            capture_output=True, text=True, timeout=60,
        )


def screen():
    return [t for t in dev("dump").splitlines() if t.strip()]


def confirmed_rows(env):
    """Rows the gateway already stored for this profile: the app's own row appearing here is the
    definition of 'the send landed' (the pending bubble is local-only state)."""
    req = urllib.request.Request(
        BASE + f"/api/v1/messages?node={NODE}&profile={PROFILE}&since_seq=0&limit=50",
        headers={"Authorization": f"Bearer {env.get('HERMESLINK_APP_TOKEN', '')}"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            body = json.loads(resp.read())
    except Exception as exc:  # transient while the gateway reassembles the upload
        return None, str(exc)
    rows = body.get("messages") or body.get("rows") or []
    mine = [r for r in rows if r.get("direction") == "app"]
    return mine, f"{len(rows)} rows, {len(mine)} from app"


def wait_for(pred, timeout: float, step: float = 2.0):
    """Poll until pred() returns a truthy value; return (ok, last_detail)."""
    deadline = time.time() + timeout
    detail = ""
    while time.time() < deadline:
        ok, detail = pred()
        if ok:
            return True, detail
        time.sleep(step)
    return False, detail


def png(w: int, h: int, rgb) -> bytes:
    raw = b"".join(b"\x00" + bytes(rgb) * w for _ in range(h))

    def chunk(tag: bytes, data: bytes) -> bytes:
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9))
            + chunk(b"IEND", b""))


async def node_hello(node_tok: str) -> None:
    async with aiohttp.ClientSession() as session:
        ws = await session.ws_connect(BASE.replace("http", "ws") + "/node",
                                     headers={"Authorization": f"Bearer {node_tok}"})
        await ws.send_str(json.dumps({
            "op": "hello", "protocol": 1, "node": NODE,
            "profiles": [PROFILE], "since_seq": 0,
        }))
        await asyncio.sleep(0.3)
        await ws.send_str(json.dumps({
            "op": "message", "target": {"profile": PROFILE}, "node": NODE,
            "text": "image seed " + RUN, "msg_id": f"io-seed-{RUN}",
        }))
        await asyncio.sleep(0.4)
        await ws.close()


def node_upload_doc(node_tok: str) -> tuple[str, str]:
    """Upload a markdown "manual" as the node; return (media_id, filename).

    The body carries RUN so the hash is unique per run: the gateway dedupes by sha256 and returns
    the EXISTING media (with its original `.name`) for identical bytes, so a constant body would
    hand back a previous run's filename and the assertion below would look for the wrong name.
    """
    name = f"manual-{RUN}.md"
    body = (f"# 交付治理手册 {RUN}\n\n" + "正文\n" * 200).encode()
    req = urllib.request.Request(BASE + "/api/v1/media", data=body, method="POST")
    req.add_header("Authorization", "Bearer " + node_tok)
    req.add_header("Content-Type", "text/markdown")
    req.add_header("X-Filename", urllib.parse.quote(name))
    req.add_header("X-SHA256", hashlib.sha256(body).hexdigest())
    with urllib.request.urlopen(req, timeout=30) as resp:
        mid = json.loads(resp.read())["media_id"]
    return mid, name


async def node_send_doc(node_tok: str, media_id: str) -> None:
    """A-504 shape: a NODE message with empty text plus one document attachment."""
    async with aiohttp.ClientSession() as session:
        ws = await session.ws_connect(BASE.replace("http", "ws") + "/node",
                                     headers={"Authorization": f"Bearer {node_tok}"})
        await ws.send_str(json.dumps({
            "op": "hello", "protocol": 1, "node": NODE,
            "profiles": [PROFILE], "since_seq": 0,
        }))
        await asyncio.sleep(0.3)
        await ws.send_str(json.dumps({
            "op": "message", "target": {"profile": PROFILE}, "node": NODE,
            "text": "", "msg_id": f"io-doc-{RUN}",
            "attachments": [{"media_id": media_id}],
        }))
        await asyncio.sleep(0.5)
        await ws.close()


def cyan_bbox() -> tuple[int, int, int, int] | None:
    remote = "/tmp/io-shot.png"
    ssh(f"export PATH=$HOME/android-sdk/platform-tools:$PATH; adb exec-out screencap -p > {remote}")
    local = "/tmp/io-shot.png"
    devhost.pull(remote, local)
    im = Image.open(local).convert("RGB")
    w, h = im.size
    px = im.load()
    xs, ys = [], []
    for y in range(0, h, 3):
        for x in range(0, w, 3):
            r, g, b = px[x, y]
            if r < 90 and g > 150 and b > 200:
                xs.append(x)
                ys.append(y)
    if not xs:
        return None
    return min(xs), min(ys), max(xs), max(ys)


async def main():
    env = tokens()
    # 共享 node token 在 STRICT=1 下被网关拒绝（401）；给本次一次性节点自己 mint。
    node_tok = devhost.node_credential(NODE)
    if not node_tok:
        print("!! node token missing")
        return 1

    # A solid-colour picture the system picker can see.
    open("/tmp/io-picker.png", "wb").write(png(240, 180, CYAN))
    assert devhost.push("/tmp/io-picker.png", "/tmp/io-picker.png"), "could not place the picker image"
    adb("push", "/tmp/io-picker.png", "/sdcard/Pictures/hl-picker.png")
    adb("shell", "am", "broadcast", "-a", "android.intent.action.MEDIA_SCANNER_SCAN_FILE",
        "-d", "file:///sdcard/Pictures/hl-picker.png")
    time.sleep(2)

    await node_hello(node_tok)
    dev("force-stop")
    dev("start")
    time.sleep(2.5)
    dev("desc", "Refresh")
    time.sleep(2.5)
    dev("desc", "New conversation")
    dev("tap-contains", PROFILE)
    time.sleep(2.0)

    # Do not touch the send button unless THIS chat is the one on screen.
    #
    # Without this guard the run on 2026-10-25 22:36 tapped a stale row, stayed in the owner's
    # `default` conversation, and attached+sent the cyan probe image there: seq 15272, a 240x180
    # #00C8FF square in his real chat. The assertion below then correctly reported "0 from app",
    # but the side effect was already in his history — a gate may fail loudly, never damage.
    def composer_on_screen() -> tuple[bool, str]:
        # PROFILE alone is not proof: the chat LIST also prints the profile name, so a failed tap
        # still matched and this guard would have let the send through. A chat screen carries the
        # composer; the list does not.
        s = dev("dump")
        return (PROFILE in s and ("Attach image" in s or "Send" in s)), s

    in_chat, seen = wait_for(composer_on_screen, 20)
    if not in_chat:
        check("the fixture chat opened before sending", False, seen[:160])
        return 1
    check("the fixture chat opened before sending", True, PROFILE)

    # Attach through the real picker, then send with NO caption.
    dev("desc", "Attach image")
    time.sleep(0.8)
    dev("tap", "Photos")
    time.sleep(3.0)
    dev("desc-contains", "Photo taken on")
    time.sleep(2.0)
    for label in ("Add (", "Add", "Done", "Insert"):
        if dev("tap-contains", label) == "tapped":
            break
    time.sleep(2.0)
    dev("desc", "Send")
    # Wait for the CONFIRMED row, not for a fixed number of seconds. The undo window closes after
    # 10s and the media upload through the tunnel can take another 30s+; a fixed 14s+4s sleep then
    # measured the PENDING bubble (56dp thumbnail, by design) and reported it as a width regression
    # — observed twice on 0.1.199-r4dev: POST /api/v1/send landed 40s after the tap. Poll the
    # gateway for the app's own row, then give the echo one beat to replace the pending bubble.
    landed, detail = wait_for(lambda: (bool(confirmed_rows(env)[0]), confirmed_rows(env)[1]), 180)
    check("the sent row reached the gateway", landed, detail)
    if not landed:
        # Nothing landed under the fixture profile: delete whatever this run may have written
        # elsewhere instead of leaving it for the owner to find.
        cleanup_rows()
    time.sleep(3.0)

    box = cyan_bbox()
    if not box:
        check("image bubble rendered", False, "no cyan region on screen")
        return 1
    width = box[2] - box[0]
    win_w = int(adb("shell", "wm", "size").split(":")[-1].split("x")[0].strip())
    frac = width / win_w
    check("image-only bubble spans the bubble width", frac >= MIN_WIDTH_FRACTION,
          f"pixels={width}/{win_w} ({frac:.0%}), bbox={box}")

    # The same picture must be there exactly once (the duplicate-bubble report rides along).
    im = Image.open("/tmp/io-shot.png").convert("RGB")
    px = im.load()
    rows_with_cyan = [y for y in range(0, im.size[1], 5)
                      if any(px[x, y][0] < 90 and px[x, y][1] > 150 and px[x, y][2] > 200
                             for x in range(0, im.size[0], 5))]
    gaps = sum(1 for a, b in zip(rows_with_cyan, rows_with_cyan[1:]) if b - a > 40)
    check("one picture, not two stacked bubbles", gaps == 0,
          f"cyan bands separated by a gap: {gaps}")

    # Every pure-attachment PUSH, not just our own send (A-504) --------------------------------
    # The owner's exact shape: a NODE message with empty text plus one document attachment. Two
    # things have to hold, and the second is what "手册还没发给我" (2026-11-28, seq=117616 等 5 条
    # 手册附件, text 长度 0, delivered_at 已置) was about:
    #   * the bubble renders a file row, and
    #   * the chat LIST surfaces it. The list built its preview from the message TEXT only, so a
    #     pure-attachment message read as 「还没有消息 / No messages yet」 and the file was invisible
    #     until the chat was opened.
    # The upload is slow through the tunnel and the app re-lays-out on the echo; poll rather than
    # trusting one fixed sleep (the image case above waits 180s for its confirmed row for the same
    # reason, and a fixed sleep measured the pre-echo state as "no file row").
    mid, doc_name = node_upload_doc(node_tok)
    await node_send_doc(node_tok, mid)

    def bubble_has_doc():
        raw = dev("dump")
        return doc_name in raw, raw

    bubble_ok, chat_raw = wait_for(bubble_has_doc, 90, step=3.0)
    bubble_ok = doc_name in chat_raw
    if not bubble_ok:
        # The newest row sits at the bottom; a dump reflects the viewport, so scroll to it once.
        for _ in range(3):
            dev("swipe-up")
            time.sleep(0.8)
            chat_raw = dev("dump")
            if doc_name in chat_raw:
                bubble_ok = True
                break
    _save_diag("chat", chat_raw)
    check("a node-pushed attachment-only message renders a file row in the chat",
          bubble_ok, f"bubble={bubble_ok} name={doc_name}")

    dev("back")
    time.sleep(2.5)

    def list_has_doc():
        raw = dev("dump")
        return doc_name in raw, raw

    list_ok, list_raw = wait_for(list_has_doc, 30, step=3.0)
    list_ok = doc_name in list_raw
    if not list_ok:
        # Refresh is the REST path: the server's `store.contacts` ships only the newest message's
        # TEXT, so a blank preview must not blank a row the list already resolved from attachments.
        dev("desc", "Refresh")
        time.sleep(3.0)
        list_ok, list_raw = wait_for(list_has_doc, 30, step=3.0)
        list_ok = doc_name in list_raw
    _save_diag("list", list_raw)
    check("the attachment-only message is visible in the chat list (not 「No messages yet」)",
          list_ok,
          f"list={list_ok} nomessages={'No messages yet' in list_raw or '还没有消息' in list_raw} "
          f"name={doc_name}")
    check("A-504 summary", bubble_ok and list_ok,
          f"bubble={bubble_ok} list={list_ok} name={doc_name}")

    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "gw"))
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
    dev("back")

    ok = all(results)
    print("\n", "✅ IMAGE-ONLY BUBBLE OK" if ok else "❌ FAILURES ABOVE")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
