#!/usr/bin/env python3
"""Device WS frames must not be capped at the 64 KB POST-body limit (M-808).

Why this exists: the App sends its whole subscribed ``(node, profile)`` set in ONE ``hello`` frame
(``Link.kt`` ``profiles = subscriptions.map { … }``; there is no chunking), and a ``subscribe``
resends the whole set too. With a large chat set either frame exceeds ``MAX_TEXT_LEN`` (65536,
``app.py``). Every device socket used to set ``max_msg_size=MAX_TEXT_LEN`` — a *POST body* limit —
so aiohttp answered the oversized frame with close code **1009** ("message too big") before the
handler ever ran, the App never reached ``hello.ack``, and every device gate read "not ready".
Measured on staging 2026-12-11 (mini1/emulator-5554 logcat): ``link ended: closed 1009; retry in
2s`` on a loop; ``device_approval_shade`` read ``actions=0``.

This pins the mechanism at aiohttp's real ``max_msg_size`` contract with an in-process server and
client, using the product constants: the old cap rejects a ``MAX_TEXT_LEN + 1``-byte frame with
1009 and the server receives nothing; ``MAX_WS_MSG`` accepts it whole. It also asserts all three
device/relay/node handlers use ``MAX_WS_MSG`` so the family is cleared in one place.

    .venv/bin/python gw/tests/app_ws_msg_size_test.py
"""

from __future__ import annotations

import asyncio
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from aiohttp import ClientSession, WSMsgType, web  # noqa: E402

from hermeslink_gateway.app import MAX_TEXT_LEN, MAX_WS_MSG  # noqa: E402

APP_PY = Path(__file__).resolve().parent.parent / "hermeslink_gateway" / "app.py"

_results: list[bool] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    _results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f" — {detail}" if detail else ""), flush=True)


async def _server(cap: int):
    """A WS endpoint with the given frame cap; records the byte length of each TEXT frame it reads."""
    received: list[int] = []

    async def handler(request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(max_msg_size=cap)
        await ws.prepare(request)
        async for msg in ws:
            if msg.type == WSMsgType.TEXT:
                received.append(len(msg.data))
        return ws

    app = web.Application()
    app.router.add_get("/app", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]
    return runner, port, received


async def _send(cap: int, payload: str) -> tuple[int | None, list[int]]:
    """Connect, send one oversized TEXT frame, return (server-close code the client saw, bytes read)."""
    runner, port, received = await _server(cap)
    close_code: int | None = None
    try:
        async with ClientSession() as session:
            async with session.ws_connect(
                    f"http://127.0.0.1:{port}/app", max_msg_size=0) as ws:
                await ws.send_str(payload)
                try:
                    await asyncio.wait_for(ws.receive(), timeout=3)
                except asyncio.TimeoutError:
                    pass  # server kept the socket open: it accepted the frame
                close_code = ws.close_code
    finally:
        await runner.cleanup()
        await asyncio.sleep(0.1)
    return close_code, received


async def main() -> int:
    check("MAX_WS_MSG is above the POST-body limit",
          MAX_WS_MSG > MAX_TEXT_LEN, f"MAX_WS_MSG={MAX_WS_MSG} MAX_TEXT_LEN={MAX_TEXT_LEN}")
    check("MAX_WS_MSG is MB-level (the story's '提到 MB 级')",
          MAX_WS_MSG >= 1024 * 1024, f"MAX_WS_MSG={MAX_WS_MSG}")

    payload = "x" * (MAX_TEXT_LEN + 1)

    close_code, received = await _send(MAX_TEXT_LEN, payload)
    check("the old 64 KB cap rejects the frame with close 1009 (the field symptom)",
          close_code == 1009, f"close_code={close_code}")
    check("...and the handler never receives it (stored-but-never-delivered)",
          received == [], f"received={received}")

    close_code, received = await _send(MAX_WS_MSG, payload)
    check("MAX_WS_MSG delivers the same frame whole (App can reach hello.ack)",
          received == [MAX_TEXT_LEN + 1], f"received={received} close_code={close_code}")

    # Family-cleared structural check: all three device/relay/node sockets use the raised cap.
    src = APP_PY.read_text()
    raised = len(re.findall(r"max_msg_size=MAX_WS_MSG", src))
    old = len(re.findall(r"max_msg_size=MAX_TEXT_LEN", src))
    check("all three device/relay/node WS handlers use MAX_WS_MSG",
          raised == 3, f"max_msg_size=MAX_WS_MSG sites={raised}")
    check("no device/relay/node WS handler still uses MAX_TEXT_LEN",
          old == 0, f"max_msg_size=MAX_TEXT_LEN sites={old}")

    failed = _results.count(False)
    print(f"fails={failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
