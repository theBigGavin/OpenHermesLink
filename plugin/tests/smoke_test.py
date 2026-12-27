#!/usr/bin/env python
"""End-to-end smoke test for the hermeslink platform adapter.

Runs a throwaway WebSocket gateway on 127.0.0.1, points the adapter at it, and drives
a real connect -> hello -> deliver -> reply -> ack cycle. No Hermes gateway required.

Run with Hermes' venv:
    cd ~/.hermes/hermes-agent && ./venv/bin/python \
        ~/hermes_space/hermeslink/plugin/tests/smoke_test.py
"""

import asyncio
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, "/home/user/.hermes/hermes-agent")  # gateway.* / hermes_yaml live here
# HERMESLINK_PLUGIN_DIR lets the same suite run against the installed copy
# (~/.hermes/plugins/hermeslink) instead of the source tree, to prove the deployed
# location imports cleanly too.
if os.environ.get("HERMESLINK_PLUGIN_DIR"):
    sys.path.insert(0, os.environ["HERMESLINK_PLUGIN_DIR"])

import aiohttp
from aiohttp import web

from hermeslink.adapter import HermesLinkAdapter, PROTOCOL_VERSION

PORT = 18890
TOKEN = "smoke-token-abc123"
NODE = "smoke-node"

# Frames the fake gateway has seen, appended live so assertions don't need the socket
# to be closed first.
RECEIVED: list = []


class FakeConfig:
    def __init__(self, extra):
        self.extra = extra


def make_adapter():
    return HermesLinkAdapter(FakeConfig({
        "server": f"ws://127.0.0.1:{PORT}",
        "token": TOKEN,
        "node": NODE,
        "reconnect_backoff": "0.2",
    }))


async def gateway_handler(request):
    """Accept one node link, assert auth, echo a deliver frame back."""
    auth = request.headers.get("Authorization", "")
    assert auth == f"Bearer {TOKEN}", f"bad auth header: {auth!r}"

    ws = web.WebSocketResponse()
    await ws.prepare(request)

    async def send_deliver():
        await asyncio.sleep(0.15)
        await ws.send_str(json.dumps({
            "op": "deliver",
            "seq": 7,
            "msg_id": "m-1",
            "from": "owner",
            "target": {"profile": "default"},
            "text": "ping from app",
        }))

    asyncio.create_task(send_deliver())

    async for msg in ws:
        if msg.type != aiohttp.WSMsgType.TEXT:
            continue
        frame = json.loads(msg.data)
        RECEIVED.append(frame)
        op = frame.get("op")

        if op == "hello":
            assert frame["protocol"] == PROTOCOL_VERSION, frame
            await ws.send_str(json.dumps({
                "op": "hello.ack", "protocol": PROTOCOL_VERSION,
                "node": NODE, "profiles": ["default", "main"], "since_seq": 7,
            }))
        elif op == "ack":
            await ws.send_str(json.dumps({"op": "ack", "msg_id": frame["msg_id"]}))
        elif op == "ping":
            await ws.send_str(json.dumps({"op": "pong"}))

    return ws


async def main():
    app = web.Application()
    app.router.add_get("/node", gateway_handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", PORT)
    await site.start()
    print(f"[gw] fake gateway on 127.0.0.1:{PORT}")

    global adapter
    adapter = make_adapter()

    inbound = []

    async def fake_handle_message(event):
        inbound.append(event.text)
        print(f"[node] inbound <- {event.text!r} "
              f"(chat={event.source.chat_id}, type={event.source.chat_type})")
        # Stand in for the agent: reply through the normal send() path.
        await adapter.send(
            chat_id=event.source.chat_id,
            content="pong from hermes",
            metadata={"profile": event.source.chat_id, "msg_id": "r-1"},
        )
    adapter.handle_message = fake_handle_message

    ok = await adapter.connect()
    print(f"[node] connect -> {ok}")
    assert ok and adapter._connected, "connect failed"

    await asyncio.sleep(0.6)  # let hello.ack + deliver land

    print("[node] inbound messages:", inbound)
    assert inbound == ["ping from app"], f"unexpected inbound: {inbound}"
    assert adapter._profiles == ["default", "main"], adapter._profiles
    assert adapter._since_seq == 7, adapter._since_seq
    print(f"[node] profiles={adapter._profiles} since_seq={adapter._since_seq} ✅")

    # Streaming frame
    r = await adapter.send_streaming_update(
        chat_id="default", content="partial…", is_final=False,
        metadata={"profile": "default"},
    )
    print(f"[node] send_streaming_update -> success={r.success}")
    assert r.success

    # Mini app manifest over the same link
    ok_manifest = await adapter.upsert_manifest([
        {"slug": "stockscan", "title": "Stock Scan", "url": "https://ss.example.com"}
    ])
    print(f"[node] upsert_manifest -> {ok_manifest}")
    assert ok_manifest

    # Offline send must be retryable, not a silent drop
    await adapter.disconnect()
    offline = await adapter.send(chat_id="default", content="while offline")
    print(f"[node] offline send -> success={offline.success} retryable={offline.retryable}")
    assert offline.success is False and offline.retryable is True, offline

    ops = [f.get("op") for f in RECEIVED]
    print("[gw] received ops:", ops)
    for needed in ("hello", "ack", "message", "stream", "manifest.upsert"):
        assert needed in ops, f"missing op {needed}; got {ops}"

    reply = [f for f in RECEIVED if f.get("op") == "message"][0]
    assert reply["text"] == "pong from hermes", reply
    assert reply["target"]["profile"] == "default", reply
    manifest = [f for f in RECEIVED if f.get("op") == "manifest.upsert"][0]
    assert manifest["apps"][0]["slug"] == "stockscan", manifest

    print("\n✅ ALL CHECKS PASSED")
    print(f"   协议版本={PROTOCOL_VERSION} ops={ops}")

    await runner.cleanup()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))