#!/usr/bin/env python3
"""Device gate (M-1011, #373/#374): the attachment download lifecycle is client-visible.

Owner ask (#373/#374, via the plan story): "附件下载要有进度/失败原因/断点续传 + 离开聊天窗口或
滚动列表不许打断下载（后台下载）". The Android side already runs the download on an
application-scoped [AttachmentPrefetch] (progress from real byte counts, resume via
`Link.downloadToFileWithResume`, survives leaving the chat window). The one thing it did **not**
surface was **why** a download failed: the bubble subtitle always read the generic
`file_download_failed` string, so the classified reason (`MediaResume.classify`: 限流/丢包/超时/离线…)
never reached the user. M-1011 fixes that (`attachmentFailureText`) and this gate locks the whole
lifecycle on a real device.

What this gate drives (real gateway + real App on the target):
  * seed two NON-image attachments into a conversation — one whose media exists (must reach Ready /
    progress→complete), one whose media is deleted after delivery (must reach Failed);
  * open the chat so the rows render and the prefetches fire;
  * assert A1  a delivered attachment reaches the Ready state (download completed / lifecycle ran);
  * assert A2  a failed attachment shows a **specific reason**, not the generic placeholder — this is
    the #373 assertion and it is RED before the M-1011 fix;
  * assert A3  the failed state offers a visible retry affordance (↻);
  * assert A4  leaving the chat (BACK) and re-entering keeps the SAME failure state — the download
    task lives on the app scope, not the composition, so navigation must not reset it (#374).

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_attachment_download_lifecycle.py
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import sys
import time
import urllib.request
from pathlib import Path
import xml.etree.ElementTree as ET

import aiohttp

import devhost
import ui_dump

BASE = devhost.gw_base()
RUN = str(int(time.time()))
NODE = f"dlc-node-{RUN}"
PROFILE = f"dlc-{RUN}"
PKG = "cd.hermes.hermeslink"
ATTACH_DIR = f"/data/data/{PKG}/cache/attachments"

REAL_NAME = f"lifecycle-ok-{RUN}.txt"      # media kept  → Ready
GONE_NAME = f"lifecycle-gone-{RUN}.txt"    # media deleted after delivery → Failed
ATTACH_BYTES = 64 * 1024                   # 64 KiB of text — a document, not a picture

# The exact English placeholder the UI showed before the fix (`strings.xml file_download_failed`,
# gate locale is `en`). A failure whose subtitle still equals this means the reason was NOT surfaced.
GENERIC_EN = "Download failed — check the connection and try again"

results: list[bool] = []
READINGS: dict = {}


def check(label: str, ok: bool, detail: str = "") -> None:
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def adb(*args: str, timeout: int = 90) -> str:
    return devhost.shell("export PATH=$HOME/android-sdk/platform-tools:$PATH; adb " + " ".join(args), timeout)


def ui(*args: str, timeout: int = 120) -> str:
    cmd = " ".join(f'"{a}"' if " " in a else a for a in args)
    return devhost.shell(
        f'export PATH=$HOME/android-sdk/platform-tools:$PATH; cd /tmp && python3 emu_ui.py {cmd}', timeout).strip()


def upload(app_tok: str, name: str) -> str:
    """Upload one 64 KiB plain-text attachment under [name]; return its server media_id.

    The two files this gate seeds MUST be byte-distinct: the gateway stores media content-addressed
    and **dedupes by sha256** (`_store_media` → `store.media_by_hash`, app.py:2695-2715). With the old
    identical bodies the second upload hit the dedup branch, returned the **first** media_id and did
    NOT rewrite the `.name` sidecar (app.py:2723-2727) — so `real_id == gone_id`: the "kept" and the
    "gone" attachment were ONE media under ONE name (`lifecycle-ok-…`). Then A2/A4's `lifecycle-gone-…`
    row can never exist (its name is the ok name), and deleting the gone bytes also deleted the real
    ones (A1 red too). Leading each body with its own file name makes every upload's digest unique, so
    the two are really two media. The assertions are unchanged.
    """
    head = f"{name}\n".encode()
    filler = ("attachment download lifecycle gate line\n" * ((ATTACH_BYTES // 38) + 1)).encode()
    body = (head + filler)[:ATTACH_BYTES]
    digest = hashlib.sha256(body).hexdigest()
    req = urllib.request.Request(
        BASE + "/api/v1/media", data=body,
        headers={"Authorization": f"Bearer {app_tok}", "X-SHA256": digest,
                 "X-Filename": name, "Content-Type": "text/plain"},
        method="POST")
    with urllib.request.urlopen(req, timeout=30) as resp:
        out = json.loads(resp.read())
    return out["media_id"]


async def _await_ack(ws, msg_id: str, timeout: float = 15.0) -> str:
    """Wait for the gateway's ack of [msg_id]; '' when it stored the message, else the reason.

    The gateway acks a node `message` only AFTER persisting it (`store.add_node_message` then
    `link.send({"op":"ack",...})`, app.py:5112 → :5130) and rejects the whole frame when any
    attachment's media_id is unknown (app.py:5083-5084). So this wait is what makes "delete the
    gone media after delivery" actually mean *after* delivery: without it the fixture's DELETE
    races the gateway, the gone frame is rejected as `unknown media_id`, its row is never stored
    and A2/A3/A4 fail on a fixture timing bug, not a product reading. Bounded so it can never hang.
    """
    deadline = time.time() + timeout
    while True:
        remaining = deadline - time.time()
        if remaining <= 0:
            return f"no ack within {timeout:.0f}s"
        try:
            frame = await ws.receive(timeout=remaining)
        except asyncio.TimeoutError:
            return f"no ack within {timeout:.0f}s"
        if frame.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.CLOSING,
                          aiohttp.WSMsgType.ERROR):
            return "link closed before ack"
        if frame.type != aiohttp.WSMsgType.TEXT:
            continue
        try:
            data = json.loads(frame.data)
        except Exception:
            continue
        if isinstance(data, dict) and data.get("op") == "ack" and data.get("msg_id") == msg_id:
            return str(data.get("error") or "")


async def send_attachments(node_tok: str, real_id: str, gone_id: str) -> list[str]:
    """Deliver both attachment messages and WAIT for each ack (delivery complete before returning).

    Returns the ack errors ([] = both stored). See [_await_ack] for why the wait is load-bearing:
    the caller pulls the gone media right after this returns, and it must not outrun delivery.
    """
    errors: list[str] = []
    async with aiohttp.ClientSession() as session:
        ws = await session.ws_connect(
            BASE.replace("http", "ws") + "/node",
            headers={"Authorization": f"Bearer {node_tok}"})
        await ws.send_str(json.dumps({"op": "hello", "protocol": 1, "node": NODE,
                                      "profiles": [PROFILE], "since_seq": 0}))
        await asyncio.sleep(0.3)
        for msg_id, text, media_id in (
                (f"{RUN}-ok", "a document that will download", real_id),
                (f"{RUN}-gone", "a document whose media is gone", gone_id)):
            await ws.send_str(json.dumps({
                "op": "message", "target": {"profile": PROFILE},
                "msg_id": msg_id, "text": text,
                "attachments": [{"media_id": media_id}]}))
            err = await _await_ack(ws, msg_id)
            if err:
                errors.append(f"{msg_id}: {err}")
        await ws.close()
    return errors


def nodes() -> list[dict]:
    out: list[dict] = []
    try:
        root = ET.fromstring(ui_dump.read().xml.strip())
    except Exception:
        return out
    for n in root.iter("node"):
        m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", n.get("bounds") or "")
        if not m:
            continue
        x1, y1, x2, y2 = map(int, m.groups())
        out.append({"text": (n.get("text") or "").strip(), "desc": (n.get("content-desc") or "").strip(),
                    "x1": x1, "x2": x2, "top": y1, "bottom": y2})
    return out


def name_node(ns: list[dict], needle: str) -> dict | None:
    for n in ns:
        if needle and needle in n["text"]:
            return n
    return None


def subtitle_under(ns: list[dict], anchor: dict) -> str:
    """The text line directly below [anchor] in the SAME column (the row's subtitle).

    `FileAttachmentRow` (ChatScreen.kt:3029) draws a decorative leading glyph (📄) as its own a11y
    node to the LEFT of the name/subtitle column and vertically centred, so that glyph also sits
    below the name anchor's top. The old `abs(x1-anchor.x1) <= 120` width tolerance let it through
    and, being higher up than the real subtitle, `min(top)` returned it (`subtitle='📄'`, sweep
    nightly-20261216-010652 A1) even though the product renders `mime · size` correctly
    (ChatScreen.kt:2925). The subtitle shares the name's column (same x1); the leading/trailing
    glyphs do not, so require the same column (tight Δx). The assertion is unchanged.
    """
    below = [n for n in ns
             if n["text"] and n is not anchor and n["top"] > anchor["top"]
             and n["top"] - anchor["top"] <= 200
             and abs(n["x1"] - anchor["x1"]) <= 8]
    if not below:
        return ""
    return min(below, key=lambda n: n["top"])["text"]


def open_chat(wait: float = 7.0) -> None:
    adb("shell", "am", "force-stop", PKG)
    time.sleep(1.0)
    adb("shell", "am", "start", "-n", f"{PKG}/.MainActivity", "--es", "hl_locale", "en",
        "--es", "hl_open_profile", PROFILE, "--es", "hl_open_node", NODE)
    time.sleep(wait)


async def main() -> int:
    # 靶丢了 APK / 夹具 env 读不到时先报**环境类** FAIL（见 devhost.require_*），别对着空屏或空 token
    # 报产品红（A-503 的「夹具缺陷把 app/ 整批单堵死」形状）。
    if not devhost.require_app_installed():
        return 1
    if not devhost.require_gateway_env():
        return 1
    app_tok = devhost._app_token()
    node_tok = devhost.node_credential(NODE)
    if not app_tok or not node_tok:
        print("!! tokens missing")
        return 1

    real_id = upload(app_tok, REAL_NAME)
    gone_id = upload(app_tok, GONE_NAME)
    # Start from an empty attachment cache so the Ready/Pending readings are this run's, not residue.
    if devhost.clear_dir(ATTACH_DIR) != 0:
        print(f"FAIL  the attachment cache can be cleared — {ATTACH_DIR} still non-empty "
              f"(设备/夹具故障，不是产品缺陷；no such file or directory)", flush=True)
        return 1

    # Deliver while the app is NOT running, so neither prefetch fires before we pull the gone media.
    # Waiting for both acks guarantees the rows are stored before the DELETE below (fixture timing);
    # a missing ack is a fixture/delivery fault, not a product reading — say so and stop.
    ack_errors = await send_attachments(node_tok, real_id, gone_id)
    if ack_errors:
        print("FAIL  both attachments are delivered and stored before the gone media is pulled "
              f"(fixture setup) — {'; '.join(ack_errors)}", flush=True)
        return 1

    # Delete the "gone" media (row + files) AFTER delivery: the message stores its attachment card at
    # delivery time, but the download then hits /m/<id> → 404. The real one stays.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from hermeslink_gateway.store import Store

    store = Store(devhost.db_url())
    await store.connect()
    try:
        async with store.pool.acquire() as conn:
            await conn.execute("DELETE FROM media_hashes WHERE media_id = $1", gone_id)
    finally:
        await store.close()
    # Delete the gone media's BYTES from the gateway's media directory so /m/<id> 404s. This is the
    # gateway's own directory on the machine the gate runs on, so it is a local unlink (same as
    # device_image_failed.py) — `devhost.run` would run on the *device* host, where that directory
    # does not exist, and the deletion would silently be a no-op.
    media_dir = None
    try:
        media_dir = devhost.media_dir()
    except RuntimeError:
        media_dir = None
    if media_dir is None or not media_dir.exists():
        print(f"!! 网关媒体目录不可达（media_dir={media_dir}）—— gone 附件的字节删不掉，"
              f"下载不会 404，本门禁的失败断言会失真（环境类，非产品缺陷，no such file or directory）",
              flush=True)
        return 1
    for path in media_dir.glob(f"{gone_id}.*"):
        if path.suffix != ".name":
            path.unlink(missing_ok=True)
    remaining = [p.name for p in media_dir.glob(f"{gone_id}.*") if p.suffix != ".name"]
    check("the gone attachment's bytes are removed (so its download 404s) — fixture setup",
          not remaining, f"remaining={remaining}")

    open_chat(wait=7.0)

    # --- A1: the real attachment completes (progress → Ready: the row shows its mime + landed size).
    real_sub = ""
    deadline = time.time() + 40.0
    while time.time() < deadline:
        ns = nodes()
        anchor = name_node(ns, REAL_NAME)
        if anchor is not None:
            real_sub = subtitle_under(ns, anchor)
            if real_sub and ("text/plain" in real_sub or re.search(r"(\d+ ?(B|KB|MB))", real_sub)):
                break
        time.sleep(2.0)
    READINGS["real_subtitle"] = real_sub
    check("a delivered attachment completes its lifecycle (row shows the received size)",
          bool(re.search(r"(\d+ ?(B|KB|MB))", real_sub)) or "text/plain" in real_sub,
          f"subtitle={real_sub!r}")

    # --- A2 (#373): the failed attachment must say WHY, not the generic placeholder. RED before M-1011.
    gone_sub = ""
    deadline = time.time() + 40.0
    while time.time() < deadline:
        ns = nodes()
        anchor = name_node(ns, GONE_NAME)
        if anchor is not None:
            gone_sub = subtitle_under(ns, anchor)
            if gone_sub and gone_sub != GENERIC_EN:
                break
        time.sleep(2.0)
    READINGS["gone_subtitle"] = gone_sub
    READINGS["generic_placeholder"] = GENERIC_EN
    check("a failed attachment shows a specific reason, not the generic placeholder (#373)",
          bool(gone_sub) and gone_sub != GENERIC_EN,
          f"subtitle={gone_sub!r} generic={GENERIC_EN!r}")

    # --- A3: the failed row still offers a visible retry affordance (↻, content-desc = generic text).
    ns = nodes()
    retry_nodes = [n for n in ns if n["desc"] == GENERIC_EN]
    READINGS["retry_nodes"] = len(retry_nodes)
    check("the failed row keeps a visible retry affordance", len(retry_nodes) >= 1,
          f"retry_nodes={len(retry_nodes)}")

    # --- A4 (#374): leaving the chat and re-entering keeps the SAME failure state (app-scoped task).
    adb("shell", "input", "keyevent", "4")   # BACK → chat list
    time.sleep(2.5)
    ns_after_back = nodes()
    check("BACK leaves the chat (the conversation list is shown, not the chat)",
          name_node(ns_after_back, GONE_NAME) is None,
          f"gone row still visible={name_node(ns_after_back, GONE_NAME) is not None}")
    open_chat(wait=7.0)
    deadline = time.time() + 20.0
    gone_after = ""
    while time.time() < deadline:
        ns2 = nodes()
        anchor2 = name_node(ns2, GONE_NAME)
        if anchor2 is not None:
            gone_after = subtitle_under(ns2, anchor2)
            if gone_after:
                break
        time.sleep(1.5)
    READINGS["gone_subtitle_after_reentry"] = gone_after
    check("re-entering the chat keeps the same failure reason (background state survived, #374)",
          bool(gone_after) and gone_after == gone_sub,
          f"after={gone_after!r} before={gone_sub!r}")

    # Clean up the fixture (DB from the gateway-under-test, media from its directory).
    store = Store(devhost.db_url())
    await store.connect()
    try:
        async with store.pool.acquire() as conn:
            await conn.execute("DELETE FROM messages WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM profiles WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM nodes WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM media_hashes WHERE media_id = ANY($1::text[])",
                               [real_id, gone_id])
    finally:
        await store.close()
    if media_dir is not None and media_dir.exists():
        for mid in (real_id, gone_id):
            for path in media_dir.glob(f"{mid}.*"):
                path.unlink(missing_ok=True)
    devhost.clear_dir(ATTACH_DIR)

    bad = results.count(False)
    print(f"readings={json.dumps(READINGS, ensure_ascii=False)}", flush=True)
    print(f"\n{len(results) - bad}/{len(results)} passed", flush=True)
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
