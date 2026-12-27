#!/usr/bin/env python
"""Prove the adapter's inbound entry point matches the REAL Hermes gateway contract.

The smoke test replaces ``handle_message`` itself, which proves nothing about the real
gateway. The real contract (gateway/platforms/base.py) is:

    adapter.handle_message(event)          # base class, public seam (~line 4035)
      -> _start_session_processing()       # spawns a background task
      -> _process_message_background()     # awaits self._message_handler(event)
      -> response text                     # base sends it back via self.send(...)

``_message_handler`` is installed by the runner through ``set_message_handler``.
This test keeps the base class untouched and only installs a handler that behaves like
the runner (returns the reply text), so a green run proves the adapter needs no change
to the way it hands inbound messages to Hermes.

Run with Hermes' venv (needs gateway.*):
    cd ~/.hermes/hermes-agent && ./venv/bin/python \
        ~/hermes_space/hermeslink/plugin/tests/real_base_dispatch_test.py
"""

import asyncio
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, "/home/user/.hermes/hermes-agent")
if os.environ.get("HERMESLINK_PLUGIN_DIR"):
    sys.path.insert(0, os.environ["HERMESLINK_PLUGIN_DIR"])

import aiohttp
from aiohttp import web

from hermeslink.adapter import HermesLinkAdapter, PROTOCOL_VERSION

PORT = 18991
TOKEN = "base-path-token"
NODE = "base-path-node"
RECEIVED: list = []
RESULTS: dict = {}


class FakeConfig:
    def __init__(self, extra):
        self.extra = extra


class FakeGateway:
    """One node link; sends a deliver frame, records every uplink frame."""

    def __init__(self):
        self.ws = None
        self.closed = asyncio.Event()

    async def handler(self, request):
        assert request.headers.get("Authorization") == f"Bearer {TOKEN}", "bad auth header"
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        self.ws = ws
        asyncio.create_task(self._deliver())
        async for msg in ws:
            if msg.type != aiohttp.WSMsgType.TEXT:
                continue
            frame = json.loads(msg.data)
            RECEIVED.append(frame)
            if frame.get("op") == "hello":
                await ws.send_str(json.dumps({
                    "op": "hello.ack", "protocol": PROTOCOL_VERSION,
                    "node": NODE, "profiles": ["default"], "since_seq": 0,
                }))
        self.closed.set()
        return ws

    async def _deliver(self):
        await asyncio.sleep(0.2)
        await self.ws.send_str(json.dumps({
            "op": "deliver", "seq": 1, "msg_id": "m-42", "from": "owner",
            "target": {"profile": "default"}, "text": "hello through the base class",
        }))


async def main():
    gw = FakeGateway()
    app = web.Application()
    app.router.add_get("/node", gw.handler)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", PORT).start()

    adapter = HermesLinkAdapter(FakeConfig({
        "server": f"ws://127.0.0.1:{PORT}", "token": TOKEN, "node": NODE,
        "reconnect_backoff": "0.2",
    }))

    seen = []

    async def runner_like_handler(event):
        """Stands in for GatewayRunner._handle_message: returns reply text, like the runner."""
        seen.append(event)
        RESULTS["text"] = event.text
        RESULTS["chat_id"] = event.source.chat_id
        RESULTS["chat_type"] = event.source.chat_type
        RESULTS["platform"] = str(getattr(event.source.platform, "value", event.source.platform))
        RESULTS["session_key"] = adapter._event_session_key(event)
        RESULTS["accepted"] = bool(getattr(event, "_gateway_accepted", False))
        return "reply from the real base path"

    # The real gateway installs its handler this way; we do NOT touch handle_message.
    adapter.set_message_handler(runner_like_handler)

    assert await adapter.connect(), "connect failed"
    await asyncio.sleep(1.2)  # deliver -> background agent task -> send()

    print("handler saw:", {k: RESULTS.get(k) for k in
                           ("text", "chat_id", "chat_type", "platform", "session_key")})
    print("uplink ops:", [f.get("op") for f in RECEIVED])

    assert RESULTS.get("text") == "hello through the base class", RESULTS
    assert RESULTS.get("chat_id") == "default", RESULTS
    assert RESULTS.get("chat_type") == "dm", RESULTS
    assert RESULTS.get("platform") == "hermeslink", RESULTS
    assert RESULTS.get("session_key"), "session key derivation returned empty"
    assert RESULTS.get("accepted") is True, "base class did not accept the event"
    assert len(seen) == 1, f"handler called {len(seen)} times"

    replies = [f for f in RECEIVED if f.get("op") == "message"]
    assert replies, f"no reply frame reached the gateway; got {RECEIVED}"
    print("reply frame:", replies[0])
    assert replies[0]["text"] == "reply from the real base path", replies[0]
    assert replies[0]["target"]["profile"] == "default", replies[0]

    # The anchor comes from the BASE class (`_reply_anchor_for_event` uses the inbound
    # event's message_id), which the adapter must forward untouched. The adapter must not add
    # its own fallback: with several turns queued in one chat "the last msg_id I saw" is the
    # wrong anchor, so when the base sends none the gateway resolves it in delivery order.
    assert replies[0].get("reply_to") == "m-42", (
        f"expected the base-provided anchor to be forwarded, got {replies[0]}"
    )
    print("base-provided anchor forwarded unchanged (reply_to='m-42') ✅")

    # Regression: a raising dispatch must not kill the link (it used to look like a
    # reconnect: the reader loop unwound and every frame in flight was lost).
    boom = {"n": 0}
    original_dispatch = adapter._dispatch

    async def exploding_dispatch(frame):
        boom["n"] += 1
        if boom["n"] == 1:
            raise RuntimeError("simulated dispatch failure")
        await original_dispatch(frame)

    adapter._dispatch = exploding_dispatch
    await gw.ws.send_str(json.dumps({"op": "deliver", "seq": 9, "msg_id": "m-43",
                                     "target": {"profile": "default"}, "text": "second"}))
    await gw.ws.send_str(json.dumps({"op": "deliver", "seq": 10, "msg_id": "m-44",
                                     "target": {"profile": "default"}, "text": "third"}))
    await asyncio.sleep(1.0)
    adapter._dispatch = original_dispatch
    assert adapter._connected, "link dropped after a dispatch exception"
    assert boom["n"] >= 2, f"reader stopped after the failure (dispatch calls={boom['n']})"
    assert RESULTS.get("text") == "third", f"frame after the failure was lost: {RESULTS.get('text')!r}"
    print("dispatch failure survived, link still up, next frame delivered ✅")

    assert await adapter.send(chat_id="default", content="direct send ok")
    await adapter.disconnect()
    await runner.cleanup()

    print("\n✅ BASE-PATH DISPATCH OK — adapter.handle_message needs no change")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
