#!/usr/bin/env python3
"""Run ON A NODE: prove the delivery path can fetch a picture with the code that ships.

Uses the real adapter functions, the node's own credential, and an EMPTY local media dir so the
download path is the one under test.

    <node venv python> node_media_probe.py <media_id>
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import sys
import tempfile
from pathlib import Path

HOME = Path.home()
sys.path.insert(0, str(HOME / ".hermes" / "hermes-agent"))
sys.path.insert(0, str(HOME / ".hermes" / "plugins"))


def env(name: str) -> str:
    for line in (HOME / ".hermes" / ".env").read_text().splitlines():
        if line.startswith(name + "="):
            return line.split("=", 1)[1].strip().strip('"')
    return ""


async def main() -> int:
    import aiohttp

    from hermeslink.adapter import HermesLinkAdapter as A

    import logging
    logging.basicConfig(level=logging.DEBUG, format="%(levelname)s %(name)s: %(message)s")
    media_id = sys.argv[1]
    server = env("HERMESLINK_SERVER").replace("wss://", "https://").replace("ws://", "http://")
    token = env("HERMESLINK_TOKEN")
    ca = env("HERMESLINK_CA_FILE")

    if ca:
        ctx = __import__("ssl").create_default_context(cafile=ca)
        ctx.check_hostname = False
        ctx.verify_mode = __import__("ssl").CERT_NONE
    else:
        ctx = __import__("ssl").create_default_context()
    print(f"server={server} ca={'set' if ca else 'default'} token={token[:6]}…")

    raw = A.__dict__["_media_path"]
    raw_path = getattr(raw, "__func__", raw)
    raw_cache = A.__dict__["_media_cache_dir"]
    raw_cache_fn = getattr(raw_cache, "__func__", raw_cache)

    class Node:
        token_ = token
        server_ = server

        def _media_dir(self):
            md = A.__dict__["_media_dir"]
            # Force the "not on this host" case: the gateway's media dir is not ours.
            return Path(tempfile.mkdtemp()) / "gateway-media"

        def _media_path(self, mid):
            return raw_path(self, mid)

        def _media_cache_dir(self):
            return raw_cache_fn(self)

        async def _resign_media(self, mid):
            return await A._resign_media(self, mid)

        def _media_path_in(self, directory, mid):
            raw_in = A.__dict__["_media_path_in"]
            return getattr(raw_in, "__func__", raw_in)(directory, mid)

    node = Node()
    node.token = token
    node.server = server
    node._session = aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=ctx), trust_env=False)
    cache_dir = Path(os.environ["HERMESLINK_MEDIA_CACHE"])
    try:
        # The uri a backlog frame carries is signed for the gateway's PUBLIC origin — take it from
        # the env of the gateway under test, not from a hardcoded production hostname.
        public = (os.environ.get("HERMESLINK_PUBLIC_URL")
                  or os.environ.get("HERMESLINK_GW_PUBLIC_URL") or "").rstrip("/")
        if not public:
            print("FAIL  HERMESLINK_PUBLIC_URL is not set (the probe would sign for the wrong origin)")
            return 1
        expired = f"{public}/m/{media_id}?exp=1&sig=deadbeef"
        path = await A._ensure_local_media(node, media_id, expired)
        if path is None:
            print("FAIL  nothing fetched")
            return 1
        data = path.read_bytes()
        print(f"PASS  {len(data)} bytes -> {path}")
        print(f"      sha256 {hashlib.sha256(data).hexdigest()[:16]}")
        return 0
    finally:
        await node._session.close()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
