#!/usr/bin/env python3
"""Device gate (A-382): the storage page's Attachments row reflects RECEIVED attachments.

Owner report (2026-11-22): "设置→存储里对话的附件体积恒为 0：像是没统计到真实收到的视频/图片".

Root cause: an attachment's bytes only landed in `cacheDir/attachments` when the user tapped
"打开/另存为"; simply receiving a file (the normal case for documents/videos) never wrote it, so the
Attachments row stayed 0 B. The fix pulls a received attachment into that directory when its row
appears ([AttachmentPrefetch] / `Link.prefetchAttachment`), which is exactly what the storage row
measures.

The gate proves it end to end: upload a small NON-image attachment, deliver it as a node message,
let the chat render its row (which triggers the prefetch), and assert (a) the file really landed in
`cacheDir/attachments` and (b) the Settings→Storage Attachments row reads a non-zero size.

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_storage_buckets.py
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
NODE = f"buckets-node-{RUN}"
PROFILE = f"buckets-{RUN}"
PKG = "cd.hermes.hermeslink"
ATTACH_DIR = f"/data/data/{PKG}/cache/attachments"
ATTACH_NAME = f"received-{RUN}.txt"
ATTACH_BYTES = 200 * 1024  # 200 KiB of text — a document, not a picture

ATTACH_LABELS = ("附件缓存", "Attachments")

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


def upload(app_tok: str) -> tuple[str, str]:
    body = ("storage buckets gate line\n" * (ATTACH_BYTES // 25)).encode()[:ATTACH_BYTES]
    digest = hashlib.sha256(body).hexdigest()
    req = urllib.request.Request(
        BASE + "/api/v1/media", data=body,
        headers={"Authorization": f"Bearer {app_tok}", "X-SHA256": digest,
                 "X-Filename": ATTACH_NAME, "Content-Type": "text/plain"},
        method="POST")
    with urllib.request.urlopen(req, timeout=30) as resp:
        out = json.loads(resp.read())
    return out["media_id"], digest


async def send_attachment(node_tok: str, media_id: str) -> None:
    async with aiohttp.ClientSession() as session:
        ws = await session.ws_connect(
            BASE.replace("http", "ws") + "/node",
            headers={"Authorization": f"Bearer {node_tok}"})
        await ws.send_str(json.dumps({"op": "hello", "protocol": 1, "node": NODE,
                                      "profiles": [PROFILE], "since_seq": 0}))
        await asyncio.sleep(0.3)
        await ws.send_str(json.dumps({
            "op": "message", "target": {"profile": PROFILE},
            "msg_id": f"{RUN}-attach", "text": "a received document",
            "attachments": [{"media_id": media_id}]}))
        await asyncio.sleep(0.5)
        await ws.close()


def clear_attach_dir() -> int:
    """Empty the attachment cache and return the remaining file count (0 = cleared).

    Not fire-and-forget: `adb root` + `rm -rf <dir>/*` used to be issued with a fixed sleep and no
    verification, so a command dropped during adbd's restart left the dir non-empty and the failure
    then read as a *product* one (A-503). `devhost.clear_dir` waits for root by identity, runs the
    rm, and counts files until 0 — bounded.
    """
    return devhost.clear_dir(ATTACH_DIR)


def attach_dir_bytes() -> int:
    out = adb("shell", f"du -sk {ATTACH_DIR}")
    m = re.search(r"(\d+)", out)
    return int(m.group(1)) * 1024 if m else 0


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
                    "cx": (x1 + x2) // 2, "cy": (y1 + y2) // 2})
    return out


def size_bytes(text: str) -> int:
    m = re.match(r"\s*([\d.]+)\s*(B|KB|MB|GB)\b", text or "")
    if not m:
        return -1
    return int(float(m.group(1)) * {"B": 1, "KB": 1024, "MB": 1024 ** 2, "GB": 1024 ** 3}[m.group(2)])


def read_attachments(ns: list[dict]) -> int:
    for i, n in enumerate(ns):
        if n["text"] in ATTACH_LABELS:
            for nxt in ns[i + 1:i + 3]:
                got = size_bytes(nxt["text"])
                if got >= 0:
                    return got
    return -1


def open_storage() -> list[dict]:
    adb("shell", "am", "force-stop", PKG)
    time.sleep(1)
    adb("shell", "am", "start", "-n", f"{PKG}/.MainActivity", "--es", "hl_locale", "en")
    time.sleep(8)
    ui("tap", "Settings")
    time.sleep(2.0)
    if ui("tap", "Storage") != "tapped":
        ui("tap-contains", "Storage")
    time.sleep(2.5)
    for _ in range(6):
        ns = nodes()
        if any(n["text"] in ("Clear all caches", "清理全部缓存") for n in ns):
            return ns
        adb("shell", "input", "swipe", "540", "1800", "540", "600", "200")
        time.sleep(1.3)
    return nodes()


async def main() -> int:
    # 靶丢了 APK / 夹具 env 读不到时先报**环境类** FAIL（见 devhost.require_*），别对着空屏或空 token
    # 报产品红 —— 那正是「夹具缺陷把 app/ 整批单堵死」的形状（A-503）。
    if not devhost.require_app_installed():
        return 1
    if not devhost.require_gateway_env():
        return 1
    app_tok = devhost._app_token()
    node_tok = devhost.node_credential(NODE)
    if not app_tok or not node_tok:
        print("!! tokens missing")
        return 1

    media_id, digest = upload(app_tok)
    empty_files = clear_attach_dir()
    if empty_files != 0:
        print(f"FAIL  the attachment cache can be cleared — `adb root` + `rm -rf {ATTACH_DIR}/*` 后"
              f"仍剩 {empty_files} 个文件（设备/夹具故障，不是产品缺陷；no such file or directory）。"
              f"先确认 adbd 是 root、目录可清，再判本门禁。", flush=True)
        return 1
    check("the attachment cache starts empty", empty_files == 0,
          f"files={empty_files} du={attach_dir_bytes()}B")

    await send_attachment(node_tok, media_id)

    # Open the chat and let the attachment row render; its LaunchedEffect triggers the prefetch.
    adb("shell", "am", "force-stop", PKG)
    time.sleep(1.0)
    adb("shell", "am", "start", "-n", f"{PKG}/.MainActivity", "--es", "hl_locale", "en",
        "--es", "hl_open_profile", PROFILE, "--es", "hl_open_node", NODE)
    time.sleep(7.0)

    # The prefetch is asynchronous; poll the directory until the bytes land.
    #
    # The wait MUST test the same predicate as the assertion below. It used to break on
    # `landed > 0`, which is always true on this target: `attach_dir_bytes()` is `du -sk`, and
    # `du` counts the directory's own blocks — an EMPTY cache/attachments already reads 8192 B
    # (measured on devbox 2026-11-23; the exact trap af540e4 fixed for the "starts empty"
    # precondition, missed for this loop). The loop therefore broke on its very first probe, the
    # assertion ran ~7 s in, and `open_storage()` immediately force-stopped the app while the
    # download was still in flight — so a perfectly working prefetch read as `dir=8192B`, and the
    # 40 s window below was inert. Poll for the received bytes instead; a genuine failure still
    # times out and fails the assertion with the last reading.
    landed = 0
    deadline = time.time() + 40.0
    while time.time() < deadline:
        landed = attach_dir_bytes()
        if landed >= ATTACH_BYTES * 0.9:
            break
        time.sleep(2.0)
    check("a received attachment is pulled into cache/attachments on arrival",
          landed >= ATTACH_BYTES * 0.9, f"attachments={landed}B expected>={ATTACH_BYTES}")

    ns = open_storage()
    row = read_attachments(ns)
    READINGS["attachments_row"] = row
    READINGS["attachments_dir"] = landed
    check("the Attachments row is on the storage page", row >= 0, f"row={row}")
    check("the Attachments row reflects the received attachment (not 0)",
          row >= ATTACH_BYTES * 0.9, f"row={row}B dir={landed}B")

    # Clean up the fixture. The DB comes from the gateway-under-test (`devhost.db_url()`), never a
    # hardcoded name — a hardcoded `hermeslink` once made fixtures delete PRODUCTION rows while
    # leaving the staging residue they meant to remove (measured 2026-11-04, devhost.db_name()).
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from hermeslink_gateway.store import Store

    store = Store(devhost.db_url())
    await store.connect()
    try:
        async with store.pool.acquire() as conn:
            await conn.execute("DELETE FROM messages WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM profiles WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM nodes WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM media_hashes WHERE media_id = $1", media_id)
    finally:
        await store.close()
    # Media lives in the gateway-under-test's directory, not a hardcoded production path — deleting
    # `/home/user/hermeslink/media` used to leave the staging file behind (wrong dir) while
    # reporting nothing. Guard the lookup: a lane that cannot see the media dir still gets its gate.
    try:
        media_dir = devhost.media_dir()
    except RuntimeError:
        media_dir = None
    if media_dir is not None:
        for suffix in ("", ".txt", ".name"):
            devhost.run(f"rm -f {media_dir}/{media_id}{suffix}")
    # Restore the device to a clean cache too (verified, not fire-and-forget — A-503).
    devhost.clear_dir(ATTACH_DIR)

    bad = results.count(False)
    print(f"readings={json.dumps(READINGS, ensure_ascii=False)}", flush=True)
    print(f"\n{len(results) - bad}/{len(results)} passed", flush=True)
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
