#!/usr/bin/env python3
"""Synthetic regression for the model-badge fan-out (A-285 / issue #21).

Why this gate exists (measured 2026-11-16, run 20261116-095308-2ff3): `device_model_badge`
FAILED on the emulator — the fake node's `state.db` said `model-b-…` while the chat badge read
`Unknown — send /model to see`. The device gate asserts the app's UI, which the lane sandbox
cannot drive; this test pins the OTHER half of the wire with no Postgres, no aiohttp server and
no device: given a node's `op=runtime` frame, the gateway must broadcast it to exactly the app
clients subscribed to that `(node, profile)` pair, with the model at the top level (the shape
the app parses in `Link.kt` `"runtime" ->`).

If this is green and the device gate is red, the loss is client-side (or the app is not
subscribed) — not the gateway relay. That is the evidence the story asks for.

    .venv/bin/python gw/tests/model_badge_relay_test.py
"""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from hermeslink_gateway.hub import Hub, NodeLink  # noqa: E402
from hermeslink_gateway.app import AppClient, Gateway  # noqa: E402
from hermeslink_gateway.config import Settings  # noqa: E402

NODE = "modelbadge-relay-node"
PROFILE = "modelbadge-relay"
OTHER = "modelbadge-relay-other"
MODEL_A = "model-a-relay"
MODEL_B = "model-b-relay"

_results: list[bool] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    _results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f" — {detail}" if detail else ""), flush=True)


class FakeWS:
    """Enough of a WebSocketResponse for AppClient's writer to drain into."""

    def __init__(self) -> None:
        self.closed = False
        self.frames: list[dict] = []

    async def send_str(self, frame: str) -> None:
        self.frames.append(json.loads(frame))

    async def close(self, **_: object) -> None:
        self.closed = True

    def force_close(self) -> None:
        self.closed = True


def runtime_frames(client: AppClient) -> list[dict]:
    return [f for f in client.ws.frames if f.get("op") == "runtime"]


def _settings_for_test() -> Settings:
    """The gateway's own ``Settings``, from a throwaway env file.

    A hand-rolled ``SimpleNamespace`` decays: A-377 (resumable uploads) added
    ``settings.max_body_bytes`` to ``Gateway.__init__`` and the bare namespace made this orphan test
    die with ``AttributeError`` before it ever reached the relay logic (the same rot W-304 fixed in
    ``gateway_presence_test``). Building the product Settings keeps the construction honest — every
    current and future field arrives with its default — while the throwaway env file (a dummy DSN
    plus generated tokens) means no gateway process and no Postgres is contacted.
    """
    env_file = Path(tempfile.mkdtemp(prefix="hl-model-badge-")) / "gateway.env"
    env_file.write_text("HERMESLINK_DB_URL=postgres://model-badge-selftest/local\n")
    return Settings(env_file=env_file)


async def main() -> int:
    hub = Hub()
    gateway = Gateway(settings=_settings_for_test(), store=SimpleNamespace(), hub=hub)

    # The app that has this chat open subscribed to the pair; a second app did not.
    subscribed = AppClient(FakeWS())
    subscribed.device_id = subscribed.client_id = "badge-subscribed"
    subscribed.subscriptions = {(NODE, PROFILE)}
    gateway.app_clients.add(subscribed)

    other = AppClient(FakeWS())
    other.device_id = other.client_id = "badge-other"
    other.subscriptions = {(OTHER, PROFILE)}
    gateway.app_clients.add(other)

    link = NodeLink(NODE, FakeWS(), [PROFILE])
    await hub.register(link)

    # The node's runtime frame — exactly the shape the plugin (`adapter._push_runtime`) and the
    # device gate's stub send: model/provider/base_url at the top level, profile in `target`.
    await gateway._on_frame(link, {
        "op": "runtime", "node": NODE, "target": {"profile": PROFILE},
        "model": MODEL_A, "provider": "stub", "base_url": "https://stub.example/v1",
    })
    await asyncio.sleep(0.1)

    got = runtime_frames(subscribed)
    check("subscribed app receives the runtime frame", bool(got), f"frames={got}")
    if got:
        f = got[-1]
        check("frame carries node", f.get("node") == NODE, f"node={f.get('node')!r}")
        check("frame carries profile", f.get("profile") == PROFILE, f"profile={f.get('profile')!r}")
        check("frame carries the session model at top level",
              f.get("model") == MODEL_A, f"model={f.get('model')!r}")
        check("frame carries provider + base_url",
              f.get("provider") == "stub" and f.get("base_url") == "https://stub.example/v1",
              f"provider={f.get('provider')!r} base_url={f.get('base_url')!r}")

    check("unsubscribed app does NOT receive another chat's runtime frame",
          not runtime_frames(other), f"frames={runtime_frames(other)}")

    # A model switch pushes again and the badge source follows (the device gate's phase 2).
    await gateway._on_frame(link, {
        "op": "runtime", "node": NODE, "target": {"profile": PROFILE},
        "model": MODEL_B, "provider": "stub", "base_url": "",
    })
    await asyncio.sleep(0.1)
    models = [f.get("model") for f in runtime_frames(subscribed)]
    check("a second push follows the model switch", MODEL_B in models, f"models={models}")

    subscribed.stop_writer()
    other.stop_writer()
    failed = _results.count(False)
    print(f"fails={failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
