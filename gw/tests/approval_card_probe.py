#!/usr/bin/env python3
"""Approval-card chain test: act as a stub NODE against the real gateway.

Sends an exec-approval card for profile "uiprobe", then waits for the app to tap a button
(approval.resolve must come back through the gateway). Finally reports RESOLVED so the card
flips to its resolved state everywhere.

Run: .venv/bin/python gw/tests/approval_card_probe.py
Then, on the emulator, open the uiprobe chat and tap a button. Exit code 0 = the tap arrived
with a valid choice; the script prints each frame it receives.
"""
import asyncio
import json
import os
import sys

sys.path.insert(0, os.path.expanduser("~/hermes_space/hermeslink/gw"))
import aiohttp  # noqa: E402
import devhost

GW = "http://127.0.0.1:9890"
NODE_ID = "cardtest"
PROFILE = "uiprobe"
SESSION_KEY = "agent:main:hermeslink:dm:uiprobe"
TIMEOUT_S = 180


async def main() -> int:
    token = devhost.node_credential(NODE_ID)
    async with aiohttp.ClientSession() as sess:
        async with sess.ws_connect(
            f"{GW}/node", headers={"Authorization": f"Bearer {token}"}
        ) as ws:
            await ws.send_json({
                "op": "hello", "protocol": 1, "node": NODE_ID, "profiles": [PROFILE],
                "agent_version": "approval-probe", "since_seq": 0,
            })
            print("hello sent; waiting for ack…")
            async for msg in ws:
                frame = json.loads(msg.data)
                op = frame.get("op")
                print("RX", op, json.dumps(frame, ensure_ascii=False)[:200])
                if op == "hello.ack":
                    await ws.send_json({
                        "op": "approval",
                        "target": {"profile": PROFILE},
                        "msg_id": "approval-probe-1",
                        "session_key": SESSION_KEY,
                        "command": "rm -rf /tmp/example",
                        "text": "Allow `rm -rf /tmp/example`?",
                        "actions": [
                            {"label": "允许一次", "choice": "once", "style": "primary"},
                            {"label": "拒绝", "choice": "deny", "style": "danger"},
                        ],
                    })
                    print("approval card sent — go tap a button in the app")
                elif op == "approval.resolve":
                    choice = frame.get("choice")
                    print(f"RESOLVE received: session={frame.get('session_key')} choice={choice}")
                    if frame.get("session_key") != SESSION_KEY or choice not in ("once", "deny"):
                        print("FAIL: bad resolve frame")
                        return 1
                    await ws.send_json({
                        "op": "approval.resolved", "session_key": SESSION_KEY,
                        "choice": choice, "resolved": 1,
                    })
                    print("PASS: full chain (card -> tap -> resolve -> resolved broadcast)")
                    return 0
    return 1


if __name__ == "__main__":
    try:
        sys.exit(asyncio.run(asyncio.wait_for(main(), TIMEOUT_S)))
    except asyncio.TimeoutError:
        print(f"FAIL: no tap within {TIMEOUT_S}s")
        sys.exit(1)