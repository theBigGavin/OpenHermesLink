#!/usr/bin/env python3
"""Mini-app manifest propagation — story P-2 / #4 #5.

Two properties the App depends on and that the node boundary used to lack:

  #4  a node published its mini-app manifest **once** on ``hello.ack`` and never again, so
      a manifest that changed while the link stayed up needed a node reconnect to reach the
      App. The node must re-push the change while connected: it emits ``manifest.upsert``
      (node -> gateway), which the gateway fans out as the global ``manifest`` event
      (gw/hermeslink_gateway/app.py:4565) that the **foreground** acts on by rebuilding its
      list (app/app/src/main/java/cd/hermes/hermeslink/Link.kt:1620 ``"manifest" ->
      refreshMiniApps()``; macos/Sources/HermesLink/AppState+Frames.swift:35
      ``case "manifest": Task { await refreshMiniApps() }``). This test owns the node half
      of that chain — the frame the push is made of — and pins the op the gateway keys on.

  #5  the icon URL was frozen at publish time. A favicon that changes content (same logical
      icon, new bytes) must reach the App as a **new URL**, or Coil/WKWebView keep serving
      the cached image for the old URL. The node folds the icon file's bytes into the URL.

Runs WITHOUT Hermes' core and WITHOUT the gateway or a database: ``gateway.*`` is stubbed and
the node socket is a recording fake, so the two readings are answerable in the plugin lane:

    python3 plugin/hermeslink/tests/miniapp_propagation_test.py

Prints ``PASS``/``FAIL`` per assertion and a final ``fails=<n>`` the gate shells count.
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

ROOT = Path(__file__).resolve().parents[3]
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


class FakeConfig:
    def __init__(self, extra):
        self.extra = extra


class FakeWS:
    """Records every frame the adapter writes, standing in for the gateway socket."""

    def __init__(self):
        self.frames = []
        self.closed = False

    async def send_str(self, payload: str):
        self.frames.append(json.loads(payload))


def _make_adapter(apps):
    cfg = FakeConfig({
        "server": "ws://gw.example", "token": "node-token", "node": "n1", "miniapps": apps,
    })
    adapter = adapter_mod.HermesLinkAdapter(cfg)
    ws = FakeWS()
    adapter._ws = ws
    adapter._connected = True
    return adapter, ws


def _upserts(ws):
    return [f for f in ws.frames if f.get("op") == "manifest.upsert"]


def _icon_of(frame, slug):
    for app in frame.get("apps") or []:
        if app.get("slug") == slug:
            return str(app.get("icon") or "")
    return ""


def main() -> int:
    results = []
    fails = []

    def check(label, ok, detail=""):
        results.append(bool(ok))
        if not ok:
            fails.append(label)
        print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f" — {detail}" if detail else ""), flush=True)

    refresh = getattr(adapter_mod.HermesLinkAdapter, "refresh_miniapps", None)

    with tempfile.TemporaryDirectory() as tmp:
        icon_path = Path(tmp) / "favicon.png"
        icon_path.write_bytes(b"ICON-BYTES-V1")
        icon_digest_v1 = hashlib.sha256(b"ICON-BYTES-V1").hexdigest()[:12]

        apps = [{
            "slug": "clock",
            "title": "Clock",
            "url": "https://clock.example/",
            "icon": "https://clock.example/icon.png",
            "icon_file": str(icon_path),
        }]
        adapter, ws = _make_adapter(apps)

        # Baseline: the existing publish path still works (green before and after the fix).
        asyncio.run(adapter.upsert_manifest(adapter._configured_miniapps()))
        baseline = _upserts(ws)
        check("baseline: upsert_manifest emits exactly one manifest.upsert frame",
              len(baseline) == 1, f"upserts={len(baseline)}")

        if refresh is None:
            # Before the fix the change-push entry point does not exist. Report the two story
            # assertions as FAIL so the gate is honestly red (never silently skipped).
            check("#4 change push: node re-publishes manifest while connected",
                  False, "refresh_miniapps() is not implemented on HermesLinkAdapter")
            check("#5 icon url: favicon change yields a new icon URL",
                  False, "icon content is not folded into the URL at publish time")
        else:
            # --- (a) #4: push on content change, stay quiet when nothing changed -------
            ws.frames.clear()
            asyncio.run(refresh(adapter, force=True))
            first = _upserts(ws)
            check("#4 change push: initial publish emits manifest.upsert",
                  len(first) == 1, f"upserts={len(first)}")

            asyncio.run(refresh(adapter))
            again = _upserts(ws)
            check("#4 change push: an unchanged manifest is not re-pushed (idempotent)",
                  len(again) == 1, f"upserts={len(again)} (expected no new frame)")

            # The manifest content changes under the running link (title + a new app).
            adapter.config.extra["miniapps"][0]["title"] = "Clock v2"
            adapter.config.extra["miniapps"].append({
                "slug": "weather", "title": "Weather", "url": "https://weather.example/",
            })
            asyncio.run(refresh(adapter))
            pushed = _upserts(ws)
            changed = len(pushed) == 2
            check("#4 change push: changed manifest is pushed to the connected gateway",
                  changed, f"upserts={len(pushed)} (expected 2 after the change)")
            if changed:
                frame = pushed[-1]
                slugs = [a.get("slug") for a in frame.get("apps") or []]
                check("#4 change push: the pushed frame carries the rebuilt list "
                      "(gateway turns it into the 'manifest' broadcast the foreground acts on)",
                      frame.get("op") == "manifest.upsert" and slugs == ["clock", "weather"],
                      f"op={frame.get('op')} slugs={slugs}")

            # --- (b) #5: favicon bytes change -> icon URL changes ---------------------
            v1_icon = _icon_of(first[-1], "clock") if first else ""
            check("#5 icon url: the published icon URL carries the favicon digest",
                  icon_digest_v1 in v1_icon, f"icon={v1_icon!r} digest={icon_digest_v1}")

            icon_path.write_bytes(b"ICON-BYTES-V2")
            icon_digest_v2 = hashlib.sha256(b"ICON-BYTES-V2").hexdigest()[:12]
            asyncio.run(refresh(adapter))
            latest = _upserts(ws)
            v2_icon = _icon_of(latest[-1], "clock") if latest else ""
            check("#5 icon url: after the favicon changes the App is given a NEW icon URL",
                  bool(v1_icon) and bool(v2_icon) and v1_icon != v2_icon and icon_digest_v2 in v2_icon,
                  f"v1={v1_icon!r} v2={v2_icon!r}")

    bad = len(results) - sum(results)
    print(f"\n{sum(results)}/{len(results)} passed")
    print(f"fails={bad}")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
