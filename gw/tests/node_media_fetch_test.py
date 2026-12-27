#!/usr/bin/env python3
"""A node that is NOT the gateway's host can still see pictures.

Only the gateway host shares the media directory. Every other node resolved a media_id to
nothing and handed Hermes a message with no picture; the phone showed the photo, the agent never
got it. And the uri that arrives with a backlog frame may be a signed link that expired hours
ago (24h TTL), so a plain download would 403.

This drives the real adapter code path with a stub node whose media dir is empty:
  1. upload a picture, get its id and a deliberately EXPIRED uri;
  2. `_ensure_local_media` must re-sign by id, fetch, and land the exact bytes on disk;
  3. a second call must hit the cache, not the network (no re-download).

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/node_media_fetch_test.py
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import ssl
import struct
import sys
import tempfile
import urllib.request
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "plugin"))
# the adapter imports Hermes' own platform base classes
sys.path.insert(0, os.path.expanduser("~/.hermes/hermes-agent"))

import devhost  # 硬护栏：导入即拒绝指向生产的 base（原来这里写死生产直连口 50191）

BASE = devhost.gw_base()
results: list[tuple[str, bool, str]] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    results.append((label, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}")


def env() -> dict[str, str]:
    out = {}
    for line in open(os.path.expanduser("~/.hermes/hermeslink-gw-staging.env")):
        if "=" in line and not line.strip().startswith("#"):
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip().strip('"')
    return out


def png(w: int, h: int) -> bytes:
    rows = b"".join(b"\x00" + bytes([40, 120, 200]) * w for _ in range(h))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows, 6)) + chunk(b"IEND", b""))


async def main() -> int:
    import aiohttp

    from hermeslink.adapter import HermesLinkAdapter as HermesLinkPlatform

    e = env()
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    body = png(24, 24)

    req = urllib.request.Request(
        BASE + "/api/v1/media", data=body,
        headers={"Authorization": "Bearer " + e["HERMESLINK_APP_TOKEN"],
                 "Content-Type": "image/png", "X-Filename": "node-fetch.png"},
    )
    with urllib.request.urlopen(req, timeout=30, context=ctx) as resp:
        upload = json.loads(resp.read())
    media_id = upload["media_id"]
    check("picture uploaded", bool(media_id), media_id)

    with tempfile.TemporaryDirectory() as tmp:
        empty_media = Path(tmp) / "gateway-media"
        empty_media.mkdir()
        cache = Path(tmp) / "node-cache"
        os.environ["HERMESLINK_MEDIA_DIR"] = str(empty_media)
        os.environ["HERMESLINK_MEDIA_CACHE"] = str(cache)

        # The class holds these as staticmethod/instance methods on a platform that needs a full
        # Hermes config to construct, so call the functions directly with a stub `self`.
        raw = HermesLinkPlatform.__dict__["_media_path"]
        raw_path = getattr(raw, "__func__", raw)
        raw_dir = HermesLinkPlatform.__dict__["_media_cache_dir"]
        raw_cache = getattr(raw_dir, "__func__", raw_dir)
        raw_in = HermesLinkPlatform.__dict__["_media_path_in"]
        raw_inner = getattr(raw_in, "__func__", raw_in)

        class Node:
            """The bits of the media helper that touch `self`."""

            server = BASE
            token = e["HERMESLINK_APP_TOKEN"]

            def _media_path(self, media_id: str):
                return raw_path(self, media_id)

            def _media_dir(self):
                raw_md = HermesLinkPlatform.__dict__["_media_dir"]
                return getattr(raw_md, "__func__", raw_md)()

            def _media_cache_dir(self):
                return raw_cache(self)

            def _media_path_in(self, directory, media_id: str):
                return raw_inner(directory, media_id)

            async def _resign_media(self, media_id: str):
                return await HermesLinkPlatform._resign_media(self, media_id)

        node = Node()
        node._session = aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=ctx),
                                              trust_env=False)
        try:
            expired = f"{BASE}/m/{media_id}?exp=1&sig=deadbeef"
            path = await HermesLinkPlatform._ensure_local_media(node, media_id, expired)
            check("expired uri still yields the file (re-sign path)", path is not None and path.exists(),
                  str(path))
            got = path.read_bytes() if path else b""
            check("downloaded bytes match the upload", got == body,
                  hashlib.sha256(got).hexdigest()[:12] + " vs " + hashlib.sha256(body).hexdigest()[:12])

            async def no_network(*a, **k):
                raise AssertionError("second call should hit the cache")

            node._session.get = no_network  # type: ignore[method-assign]
            again = await HermesLinkPlatform._ensure_local_media(node, media_id, expired)
            check("second call is served from the cache", again is not None and again.read_bytes() == body)
        finally:
            await node._session.close()

    failed = [label for label, ok, _ in results if not ok]
    print(f"\n{len(results) - len(failed)} passed, {len(failed)} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
