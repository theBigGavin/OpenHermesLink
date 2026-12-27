#!/usr/bin/env python3
"""P-314 self-check: the media upload path must not inherit aiohttp's 300s client timeout.

Why this test exists
--------------------
`_upload_media` sends the whole file in one `data=` shot. The adapter's shared aiohttp
session is built with no `timeout=`, so it inherits aiohttp's session default
`ClientTimeout(total=300)`. An 84.8 MB mp4 over the self-hosted WAN link took ~330s and the
**client** tore the socket down at 300s (the gateway then logged ConnectionResetError) —
nothing on the gateway/nginx side was the cap. The fix passes an explicit
`MEDIA_UPLOAD_TIMEOUT` on the media request only, leaving every other call's timeout alone.

This test drives the real `_upload_media` against a real aiohttp origin (no Hermes core, no
gateway needed). It goes RED if `adapter.py` reverts to the 300s default:
reverting removes the `timeout=` kwarg -> the recorded request timeout becomes the session
default (total=300) -> check 1 fails.

    # needs a python that has aiohttp (the Hermes venv, or the repo .venv)
    python3 plugin/tests/media_upload_timeout_test.py
"""

from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import logging
import sys
import tempfile
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "plugin"))


def _install_gateway_stubs() -> None:
    """Load the adapter without the real Hermes core (not present in the plugin lane)."""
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

import aiohttp  # noqa: E402
from aiohttp import web  # noqa: E402

from hermeslink import adapter as adapter_mod  # noqa: E402

RESULTS: list = []


def check(label: str, ok: bool, detail: str = "") -> None:
    RESULTS.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f" — {detail}" if detail else ""), flush=True)


# ---------------------------------------------------------------- recording fake session


class FakeResponse:
    def __init__(self, status: int, body):
        self.status = status
        self._body = body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info):
        return False

    async def json(self, content_type=None):
        return self._body


class RecordingSession:
    """Captures the per-request kwargs so we can inspect the timeout the adapter passed."""

    def __init__(self, body=None):
        self.requests: list = []
        self.body = body or {"ok": True, "media_id": "m-struct"}

    def post(self, url, data=None, headers=None, timeout=None, ssl=None):
        self.requests.append({"url": url, "data": data, "headers": headers, "timeout": timeout})
        return FakeResponse(200, self.body)


class Harness:
    """Minimal stand-in for the adapter: `_upload_media` only touches these four attrs."""

    def __init__(self, session, server="http://gw.invalid", direct=None):
        self._session = session
        self.server = server
        self.token = "node-token"
        self._direct_urls = list(direct or [])


# ---------------------------------------------------------------- real aiohttp origin


class Origin:
    """A real HTTP /api/v1/media origin that records the bytes it received."""

    def __init__(self) -> None:
        self.received: list = []      # bytes length per request
        self.headers: list = []
        self.sha: list = []
        self.delay = 0.0
        self.status = 200
        self.runner = None
        self.port = None

    async def start(self) -> "Origin":
        app = web.Application(client_max_size=128 * 1024 * 1024)
        app.router.add_post("/api/v1/media", self._handle)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        site = web.TCPSite(self.runner, "127.0.0.1", 0)
        await site.start()
        self.port = site._server.sockets[0].getsockname()[1]
        return self

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    async def _handle(self, request: web.Request):
        body = await request.read()
        self.received.append(len(body))
        self.headers.append(dict(request.headers))
        self.sha.append(request.headers.get("X-SHA256"))
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.status != 200:
            return web.json_response({"ok": False}, status=self.status)
        return web.json_response({"ok": True, "media_id": f"m-{len(body)}"})

    async def stop(self) -> None:
        if self.runner is not None:
            await self.runner.cleanup()


def _write(path: Path, size: int) -> bytes:
    payload = bytes((i % 251 for i in range(size)))
    path.write_bytes(payload)
    return payload


async def main() -> int:
    if not adapter_mod.AIOHTTP_AVAILABLE:
        print("SKIP  aiohttp unavailable — cannot run the media-upload timeout check")
        return 2

    timeout = adapter_mod.MEDIA_UPLOAD_TIMEOUT
    total = getattr(timeout, "total", 300)
    print(f"[setup] MEDIA_UPLOAD_TIMEOUT={timeout!r} total={total!r} "
          f"sock_read={getattr(timeout, 'sock_read', None)!r}")

    with tempfile.TemporaryDirectory() as tmp:
        tmpdir = Path(tmp)

        # --- 1) structural: the request carries an explicit timeout that lifts the 300s cap.
        #     Reverting adapter.py to the default -> no `timeout=` -> "timeout" recorded None
        #     (session default 300) -> this check is RED.
        body_path = tmpdir / "big.mp4"
        payload = _write(body_path, 3 * 1024 * 1024)   # 3 MiB, known size
        rec = RecordingSession()
        harness = Harness(rec)
        record = await adapter_mod.HermesLinkAdapter._upload_media(harness, str(body_path))
        sent = rec.requests[0]
        got = sent.get("timeout")
        got_total = getattr(got, "total", 300)
        check("media request passes an explicit timeout (not the session default)",
              got is not None, repr(got))
        check("explicit timeout lifts aiohttp's 300s overall cap",
              got is not None and (got_total is None or got_total >= 1800), repr(got_total))
        check("payload size is not capped by a 300s-style budget",
              adapter_mod.MEDIA_UPLOAD_TIMEOUT is not None
              and getattr(adapter_mod.MEDIA_UPLOAD_TIMEOUT, "total", 300) != 300,
              repr(getattr(adapter_mod.MEDIA_UPLOAD_TIMEOUT, "total", None)))
        check("warm path returns the gateway's media_id",
              record.get("media_id") == "m-struct", repr(record))

        # --- 2) functional: a known-size body reaches a REAL origin whole, and gets a record.
        origin = await Origin().start()
        try:
            async with aiohttp.ClientSession() as session:
                h = Harness(session, server=origin.base, direct=[])
                rec2 = await adapter_mod.HermesLinkAdapter._upload_media(h, str(body_path))
            check("known-size body arrives at a real origin in one piece",
                  origin.received == [len(payload)], str(origin.received))
            check("origin sees the matching X-SHA256 (integrity proof travels)",
                  origin.sha == [hashlib.sha256(payload).hexdigest()], str(origin.sha[:1]))
            check("real upload yields a media_id",
                  rec2.get("media_id") == f"m-{len(payload)}", repr(rec2))
        finally:
            await origin.stop()

        # --- 3) the timeout constant is genuinely wired to the request --------------------
        #     Patch it to a small budget and hit a slow origin: must fail AS a timeout.
        #     Restore it and the same slow origin must succeed. Proves the constant governs.
        slow = await Origin().start()
        slow.delay = 1.2
        saved = adapter_mod.MEDIA_UPLOAD_TIMEOUT
        try:
            adapter_mod.MEDIA_UPLOAD_TIMEOUT = aiohttp.ClientTimeout(total=0.3)
            async with aiohttp.ClientSession() as session:
                h = Harness(session, server=slow.base, direct=[])
                try:
                    await adapter_mod.HermesLinkAdapter._upload_media(h, str(body_path))
                    timed_out = False
                except Exception as exc:
                    # `_upload_media` wraps the underlying error, so look through the text too.
                    timed_out = isinstance(exc, asyncio.TimeoutError) or "TimeoutError" in str(exc)
                    print(f"       small-budget failure was {type(exc).__name__}: {exc}")
            check("a small injected budget makes a slow origin fail as a timeout",
                  timed_out, "the timeout constant is wired to the request")

            adapter_mod.MEDIA_UPLOAD_TIMEOUT = saved
            async with aiohttp.ClientSession() as session:
                h = Harness(session, server=slow.base, direct=[])
                rec3 = await adapter_mod.HermesLinkAdapter._upload_media(h, str(body_path))
            check("with the shipped timeout a slower-than-default origin still succeeds",
                  rec3.get("media_id") == f"m-{len(payload)}", repr(rec3))
        finally:
            adapter_mod.MEDIA_UPLOAD_TIMEOUT = saved
            await slow.stop()

        # --- 4) multi-endpoint fallback: dead direct endpoint -> public one still delivers.
        dead = await Origin().start()
        dead.status = 500
        good = await Origin().start()
        original_ready = adapter_mod._direct_tls_ready
        adapter_mod._direct_tls_ready = lambda: True
        try:
            async with aiohttp.ClientSession() as session:
                h = Harness(session, server=good.base, direct=[dead.base])
                rec4 = await adapter_mod.HermesLinkAdapter._upload_media(h, str(body_path))
            check("fallback reaches the second endpoint after the first rejects",
                  dead.received == [len(payload)] and good.received == [len(payload)],
                  f"dead={dead.received} good={good.received}")
            check("fallback returns the second endpoint's media_id",
                  rec4.get("media_id") == f"m-{len(payload)}", repr(rec4))
        finally:
            adapter_mod._direct_tls_ready = original_ready
            await dead.stop()
            await good.stop()

        # --- 5) the failure log is not blank (P-314 requirement 2) -------------------------
        logs: list = []

        class _Capture(logging.Handler):
            def emit(self, record):  # noqa: A003 - stdlib name
                logs.append(record.getMessage())

        handler = _Capture()
        adapter_mod.logger.addHandler(handler)
        adapter_mod.logger.setLevel(logging.WARNING)
        bad = await Origin().start()
        bad.status = 503
        try:
            async with aiohttp.ClientSession() as session:
                h = Harness(session, server=bad.base, direct=[])
                try:
                    await adapter_mod.HermesLinkAdapter._upload_media(h, str(body_path))
                except Exception:
                    pass
        finally:
            adapter_mod.logger.removeHandler(handler)
            await bad.stop()
        joined = " ".join(logs)
        check("upload failure log carries endpoint + exception type + payload bytes",
              "upload via" in joined and "503" in joined.split("upload via")[-1]
              and f"payload={len(payload)} bytes" in joined,
              repr(logs[-1:]))

    ok = all(RESULTS)
    print(f"\n{sum(RESULTS)}/{len(RESULTS)} passed")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
