#!/usr/bin/env python3
"""Standalone sender contract test for story M-1f / #63.

The core calls the platform's ``standalone_sender_fn`` the same way it calls
``_send_to_platform``::

    sender(pconfig, chat_id, text, thread_id=..., media_files=...,
           force_document=...)

and requires a **dict** with ``success`` or ``error``. The old repo shape
``(chat_id, text, config=...) -> SendResult`` raised ``TypeError`` at the core call
site (the ``config`` kwarg does not exist there) and was rejected as an invalid
result. This test pins the new shape without needing the Hermes core or a gateway:
``gateway.*`` is stubbed and the network layer is a recording fake.

    python3 plugin/tests/standalone_send_test.py
"""

from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import json
import sys
import tempfile
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PLUGIN_ROOT = ROOT / "plugin"
sys.path.insert(0, str(PLUGIN_ROOT))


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
        PHOTO = "photo"
        DOCUMENT = "document"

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


class FakeWS:
    def __init__(self, frames):
        self.frames = frames

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info):
        return False

    async def send_str(self, payload: str):
        self.frames.append(json.loads(payload))


class FakeSession:
    def __init__(self, upload_body=None, fail=None):
        self.frames = []
        self.uploads = []
        self.ws_url = None
        self.ws_headers = None
        self.ws_ssl = None
        self.upload_body = upload_body or {"ok": True, "media_id": "media-1"}
        self.fail = fail
        self.closed = False

    def post(self, url, data=None, headers=None, ssl=None, timeout=None):
        self.uploads.append({"url": url, "data": data, "headers": headers, "ssl": ssl,
                             "timeout": timeout})
        return FakeResponse(200, self.upload_body)

    def ws_connect(self, url, headers=None, timeout=None, ssl=None):
        if self.fail is not None:
            raise self.fail
        self.ws_url = url
        self.ws_headers = headers
        self.ws_ssl = ssl
        return FakeWS(self.frames)

    async def close(self):
        self.closed = True


class FakeConfig:
    def __init__(self, extra):
        self.extra = extra


def _install_fake_aiohttp(session: FakeSession) -> None:
    adapter_mod.aiohttp = types.SimpleNamespace(ClientSession=lambda: session)
    adapter_mod.AIOHTTP_AVAILABLE = True


def main() -> int:
    results = []

    def check(label, ok, detail=""):
        results.append(bool(ok))
        print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f" — {detail}" if detail else ""))

    cfg = FakeConfig({"server": "ws://gw.example", "token": "node-token", "node": "n1"})

    # 1) new positional shape: pconfig, chat_id, text, plus core kwargs -------------------
    session = FakeSession()
    _install_fake_aiohttp(session)
    result = asyncio.run(adapter_mod._standalone_send(
        cfg, "default", "hello", thread_id="t-1", media_files=[], force_document=False,
    ))
    check("new signature returns a dict, not a SendResult", isinstance(result, dict), type(result).__name__)
    check("successful send returns success=True", result.get("success") is True, str(result))
    check("connection uses the pconfig server", session.ws_url == "ws://gw.example/node", str(session.ws_url))
    check("node token travels as a bearer header",
          (session.ws_headers or {}).get("Authorization") == "Bearer node-token",
          str(session.ws_headers))
    ops = [f.get("op") for f in session.frames]
    check("hello then message frames", ops == ["hello", "message"], str(ops))
    message = next((f for f in session.frames if f.get("op") == "message"), {})
    check("text reaches the message frame", message.get("text") == "hello", str(message))
    check("message targets the requested profile",
          (message.get("target") or {}).get("profile") == "default", str(message))
    check("session is closed", session.closed)

    # 2) network failure is a dict with `error`, never a raised exception -----------------
    failing = FakeSession(fail=OSError("dial failed"))
    _install_fake_aiohttp(failing)
    result = asyncio.run(adapter_mod._standalone_send(cfg, "default", "hello"))
    check("failure path returns a dict with error",
          isinstance(result, dict) and result.get("success") is False and "dial failed" in str(result.get("error")),
          str(result))

    # 3) media_files is consumed: upload first, then `attachments` in the message frame ----
    with tempfile.TemporaryDirectory() as tmp:
        file_path = Path(tmp) / "报告.txt"
        payload = b"attachment bytes"
        file_path.write_bytes(payload)

        upload = FakeSession(upload_body={"ok": True, "media_id": "m-42"})
        _install_fake_aiohttp(upload)
        result = asyncio.run(adapter_mod._standalone_send(
            cfg, "default", "see attached", media_files=[str(file_path)],
        ))
        check("media send succeeds", result.get("success") is True, str(result))
        check("media goes through /api/v1/media",
              bool(upload.uploads) and upload.uploads[0]["url"] == "http://gw.example/api/v1/media",
              str(upload.uploads[:1]))
        headers = (upload.uploads[0] if upload.uploads else {}).get("headers") or {}
        check("upload carries the content hash",
              headers.get("X-SHA256") == hashlib.sha256(payload).hexdigest(),
              str(headers.get("X-SHA256")))
        message = next((f for f in upload.frames if f.get("op") == "message"), {})
        check("message frame carries the uploaded media id",
              message.get("attachments") == [{"media_id": "m-42"}], str(message))
        # P-314: the standalone path must also override aiohttp's 300s default for the upload.
        check("media upload carries the explicit media timeout",
              upload.uploads[0].get("timeout") is adapter_mod.MEDIA_UPLOAD_TIMEOUT,
              str(upload.uploads[0].get("timeout")))
        check("media timeout lifts aiohttp's 300s default",
              not adapter_mod.AIOHTTP_AVAILABLE
              or getattr(adapter_mod.MEDIA_UPLOAD_TIMEOUT, "total", 300) != 300,
              str(getattr(adapter_mod.MEDIA_UPLOAD_TIMEOUT, "total", None)))

    # 4) legacy direct calls still work (chat_id, text, config=...) -----------------------
    legacy = FakeSession()
    _install_fake_aiohttp(legacy)
    result = asyncio.run(adapter_mod._standalone_send(
        "default", "legacy", config={"server": "ws://gw.example", "token": "t", "node": "n1"},
    ))
    check("legacy positional shape still returns a dict",
          isinstance(result, dict) and result.get("success") is True, str(result))

    # 5) no aiohttp/server is still an error dict, not an exception -----------------------
    original = adapter_mod.AIOHTTP_AVAILABLE
    adapter_mod.AIOHTTP_AVAILABLE = False
    try:
        result = asyncio.run(adapter_mod._standalone_send(cfg, "default", "hello"))
    finally:
        adapter_mod.AIOHTTP_AVAILABLE = original
    check("missing aiohttp returns an error dict",
          isinstance(result, dict) and result.get("success") is False and "aiohttp" in str(result.get("error")),
          str(result))

    ok = all(results)
    print(f"\n{sum(results)}/{len(results)} passed")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
