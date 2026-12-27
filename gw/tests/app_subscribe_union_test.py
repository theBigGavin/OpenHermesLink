#!/usr/bin/env python3
"""A ``subscribe`` frame must UNION into the subscription set, not replace it (M-808).

Why this exists: the gateway used to **replace** its subscription set on every ``hello`` /
``subscribe`` frame, so a partial ``subscribe`` (only the pairs a client adds) dropped every pair it
did not repeat. A dropped pair then failed the ``wants()`` fan-out filter, its card was stored but
never delivered to the App, and the ``device_approval_shade`` gate read ``actions=0`` for exactly
this (M-808). ``hello`` still seeds (a reconnect must not accumulate).

No Postgres, no aiohttp server, no device: the frame handling is pinned at the unit the handler
calls (``AppClient.apply_subscription_frame``) plus the ``broadcast`` fan-out it feeds.

    .venv/bin/python gw/tests/app_subscribe_union_test.py
"""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from hermeslink_gateway.hub import Hub  # noqa: E402
from hermeslink_gateway.app import AppClient, Gateway  # noqa: E402
from hermeslink_gateway.config import Settings  # noqa: E402

NODE_A = "subunion-node-a"
NODE_B = "subunion-node-b"
NODE_C = "subunion-node-c"
PROFILE = "subunion-default"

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


def _settings_for_test() -> Settings:
    """The product Settings, from a throwaway env file (no gateway process, no Postgres)."""
    env_file = Path(tempfile.mkdtemp(prefix="hl-subunion-")) / "gateway.env"
    env_file.write_text("HERMESLINK_DB_URL=postgres://sub-union-selftest/local\n")
    return Settings(env_file=env_file)


def pair(node: str, profile: str = PROFILE) -> dict:
    return {"node": node, "profile": profile}


async def main() -> int:
    gateway = Gateway(settings=_settings_for_test(), store=SimpleNamespace(), hub=Hub())
    client = AppClient(FakeWS())
    client.device_id = client.client_id = "subunion-client"
    gateway.app_clients.add(client)

    # The App's fragmented handshake: `hello` carries the first chunk, the rest arrive as
    # `subscribe` frames. The card under test names NODE_A, i.e. a pair from the FIRST chunk.
    client.apply_subscription_frame("hello", [pair(NODE_A), pair(NODE_B)])
    client.apply_subscription_frame("subscribe", [pair(NODE_C)])

    check("hello seeds the connection's subscription set",
          {NODE_A, NODE_B} <= {n for n, _ in client.subscriptions},
          f"subscriptions={sorted(client.subscriptions)}")
    check("a later subscribe chunk is unioned in, not replaced",
          client.subscriptions == {(NODE_A, PROFILE), (NODE_B, PROFILE), (NODE_C, PROFILE)},
          f"subscriptions={sorted(client.subscriptions)}")
    check("an earlier chunk's pair still passes the wants() filter",
          client.wants(PROFILE, NODE_A), f"names={sorted(n for n, _ in client.subscriptions)}")

    # The delivery half: a card for the first-chunk pair must actually reach this link. Before the
    # fix this fan-out returned 0 clients and the frame was stored-but-never-sent (actions=0).
    sent = await gateway.broadcast(
        {"op": "approval", "profile": PROFILE, "node": NODE_A, "seq": 1, "kind": "approval"},
        profile=PROFILE, node=NODE_A)
    await asyncio.sleep(0.1)
    check("broadcast reaches the client for a first-chunk pair", sent == 1, f"sent={sent}")
    got = [f for f in client.ws.frames if f.get("op") == "approval"]
    check("the approval frame landed on the socket", bool(got), f"frames={client.ws.frames}")

    # A frame malformed in the pre-PR-2 way is rejected, not widened into a cross-node feed.
    malformed = client.apply_subscription_frame("subscribe", ["default"])
    check("a bare profile-name list is rejected (None), set untouched",
          malformed is None and client.wants(PROFILE, NODE_A),
          f"malformed={malformed}")

    # A fresh hello on the same socket re-seeds the set (a reconnect's first chunk).
    client.apply_subscription_frame("hello", [pair(NODE_C)])
    check("hello replaces (a reconnect seeds, it does not accumulate)",
          client.subscriptions == {(NODE_C, PROFILE)}, f"subscriptions={sorted(client.subscriptions)}")

    client.stop_writer()
    failed = _results.count(False)
    print(f"fails={failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
