#!/usr/bin/env python3
"""N-415 self-check: attachment downloads must go to the DIRECT endpoint, not the CF tunnel.

Why this test exists
--------------------
The gateway signs every attachment ``uri`` with its **public origin** (``gateway.example.com``, i.e. the
Cloudflare tunnel — see ``gw/hermeslink_gateway/app.py`` around the attachments frame). The old
``_ensure_local_media`` tried that ``uri`` **first**:

    urls = [u for u in (uri, f"{self.server}/m/{media_id}") if u]

so a node already configured for the direct IP still pulled attachments through Cloudflare's
overseas edge — exactly what the owner forbade (2026-11-23: "不允许节点走 cf 隧道"). The fix
(``_direct_first_media_urls``) rewrites the same ``exp/sig`` query onto the node's direct endpoint
and tries it first.

This test drives the real ``_ensure_local_media`` with a recording session. It goes RED if the
adapter reverts to uri-first: then the tunnel host is the first URL fetched.

The order oracle lives at **module scope** (``adapter._direct_first_media_urls``) on purpose — the
existing ``gw/tests/node_media_fetch_test.py`` drives ``_ensure_local_media`` with a stub node that
has no ``_direct_urls``; a module function taking ``(server, direct_urls, media_id, uri)`` keeps
that stub working.

    python3 plugin/tests/media_direct_preference_test.py
"""

from __future__ import annotations

import asyncio
import importlib.util
import os
import sys
import tempfile
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "plugin"))


def _install_gateway_stubs() -> None:
    if importlib.util.find_spec("gateway") is not None:
        return

    gateway = types.ModuleType("gateway")
    gateway.__path__ = []
    platforms = types.ModuleType("gateway.platforms")
    platforms.__path__ = []
    config = types.ModuleType("gateway.config")
    base = types.ModuleType("gateway.platforms.base")
    event = types.ModuleType("gateway.platforms.event")

    class Platform(str):
        pass

    class PlatformConfig:
        def __init__(self, extra=None, **kwargs):
            self.extra = dict(extra or {})
            for key, value in kwargs.items():
                setattr(self, key, value)

    class SendResult:
        def __init__(self, success=False, error=None, message_id=None, retryable=False, seq=None):
            self.success = success
            self.error = error
            self.message_id = message_id
            self.retryable = retryable
            self.seq = seq

    class BasePlatformAdapter:
        SUPPORTS_MESSAGE_EDITING = True

        def __init__(self, config=None, platform=None):
            self.config = config
            self.platform = platform

    class ExecApprovalPrompt:
        pass

    class MessageEvent:
        def __init__(self, **kwargs):
            self.__dict__.update(kwargs)

    class MessageType:
        TEXT = "text"

    config.Platform = Platform
    config.PlatformConfig = PlatformConfig
    base.BasePlatformAdapter = BasePlatformAdapter
    base.ExecApprovalPrompt = ExecApprovalPrompt
    base.SendResult = SendResult
    event.MessageEvent = MessageEvent
    event.MessageType = MessageType

    sys.modules.update({
        "gateway": gateway,
        "gateway.platforms": platforms,
        "gateway.config": config,
        "gateway.platforms.base": base,
        "gateway.platforms.event": event,
    })


_install_gateway_stubs()
from hermeslink import adapter as adapter_mod  # noqa: E402

RESULTS: list = []


def check(label: str, ok: bool, detail: str = "") -> None:
    RESULTS.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f" — {detail}" if detail else ""), flush=True)


DIRECT = "https://203.0.113.10:50191"
TUNNEL_URI = "https://gateway.example.com/m/m-abc?exp=123&sig=deadbeef"


class FakeResponse:
    def __init__(self, status: int, body: bytes):
        self.status = status
        self._body = body
        self.headers = {"Content-Type": "image/png"}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info):
        return False

    async def read(self):
        return self._body


class RecordingSession:
    """Records GET order; answers per-URL status from `status_for`."""

    def __init__(self, status_for=None):
        self.urls: list = []
        self.status_for = status_for or (lambda url: 200)

    def get(self, url, headers=None):
        self.urls.append(url)
        return FakeResponse(self.status_for(url), b"PNGDATA")


class Harness:
    """Stand-in for the adapter: the attrs `_ensure_local_media` reads, plus the real filesystem
    helpers it calls (so the temp MEDIA_DIR / MEDIA_CACHE env vars take effect)."""

    _media_dir = staticmethod(adapter_mod.HermesLinkAdapter._media_dir)
    _media_path = adapter_mod.HermesLinkAdapter._media_path
    _media_cache_dir = adapter_mod.HermesLinkAdapter._media_cache_dir
    _media_path_in = staticmethod(adapter_mod.HermesLinkAdapter._media_path_in)

    def __init__(self, session, server, direct=None):
        self._session = session
        self.server = server
        self.token = "node-token"
        self._direct_urls = list(direct or [])


async def main() -> int:
    with tempfile.TemporaryDirectory() as td:
        media_dir = Path(td) / "media"
        cache_dir = Path(td) / "cache"
        media_dir.mkdir()
        os.environ["HERMESLINK_MEDIA_DIR"] = str(media_dir)
        os.environ["HERMESLINK_MEDIA_CACHE"] = str(cache_dir)

        # 1) direct-first: the node's own endpoint is fetched before the tunnel uri.
        sess = RecordingSession()
        h = Harness(sess, server="wss://203.0.113.10:50191")
        path = await adapter_mod.HermesLinkAdapter._ensure_local_media(h, "m-abc", TUNNEL_URI)
        check("attachment was fetched", path is not None and Path(path).is_file(), str(path))
        check("first fetch is the direct endpoint, not the tunnel",
              bool(sess.urls) and "gateway.example.com" not in sess.urls[0], sess.urls[:1].__repr__())
        check("direct URL preserves the gateway's exp/sig signature",
              bool(sess.urls) and "exp=123" in sess.urls[0] and "sig=deadbeef" in sess.urls[0],
              sess.urls[0] if sess.urls else "")

        # 2) advertised direct endpoints (hello.ack) rank ahead of the configured server.
        sess2 = RecordingSession()
        h2 = Harness(sess2, server="wss://tunnel-ish.example", direct=[DIRECT])
        saved_ready = adapter_mod._direct_tls_ready
        adapter_mod._direct_tls_ready = lambda: True
        try:
            await adapter_mod.HermesLinkAdapter._ensure_local_media(h2, "m-def", TUNNEL_URI)
        finally:
            adapter_mod._direct_tls_ready = saved_ready
        check("advertised direct endpoint is tried before the configured server",
              bool(sess2.urls) and sess2.urls[0].startswith(DIRECT), sess2.urls[:1].__repr__())

        # 3) resilience: when the direct endpoint fails, the tunnel uri is the last-resort fallback.
        tunnel_seen = []

        def status_for(url: str) -> int:
            if "gateway.example.com" in url:
                tunnel_seen.append(url)
                return 200
            return 500

        sess3 = RecordingSession(status_for=status_for)
        h3 = Harness(sess3, server="wss://203.0.113.10:50191")
        p3 = await adapter_mod.HermesLinkAdapter._ensure_local_media(h3, "m-ghi", TUNNEL_URI)
        check("direct endpoint tried first even when it will fail",
              bool(sess3.urls) and "gateway.example.com" not in sess3.urls[0], sess3.urls[:1].__repr__())
        check("fallback reaches the tunnel uri only after direct fails",
              len(tunnel_seen) == 1 and p3 is not None, f"order={sess3.urls}")

        # 4) ordering oracle: the direct host must appear at index 0 whenever both are present.
        urls = adapter_mod._direct_first_media_urls(h.server, h._direct_urls, "m-abc", TUNNEL_URI)
        check("_direct_first_media_urls lists direct before tunnel",
              len(urls) >= 2 and "gateway.example.com" not in urls[0] and urls[-1] == TUNNEL_URI, str(urls))

        # 5) reverse control: restore the OLD uri-first ordering and prove the tunnel becomes the
        #    first fetch — i.e. checks 1/3 genuinely fail on a revert.
        original = adapter_mod._direct_first_media_urls
        reverting = Harness(RecordingSession(), server="wss://203.0.113.10:50191")
        adapter_mod._direct_first_media_urls = (
            lambda server, direct, media_id, uri="": [u for u in
             (uri, f"{server.replace('wss://', 'https://').replace('ws://', 'http://')}/m/{media_id}") if u])
        try:
            await adapter_mod.HermesLinkAdapter._ensure_local_media(reverting, "m-rev", TUNNEL_URI)
        finally:
            adapter_mod._direct_first_media_urls = original
        check("RED control: uri-first ordering puts the tunnel first (checks 1/3 would catch it)",
              bool(reverting._session.urls) and "gateway.example.com" in reverting._session.urls[0],
              reverting._session.urls[:1].__repr__())

    ok = all(RESULTS)
    print(f"\n{sum(RESULTS)}/{len(RESULTS)} passed")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
