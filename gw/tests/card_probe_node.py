#!/usr/bin/env python3
"""Fake node that publishes one of each card type, then records what the device tapped.

Paired with app/tools/verify_cards.py (which drives the emulator). Kept as a script because the
sequence needs a live socket held open while a human/script taps the phone:
the node must still be connected when the tap comes back, or the resolve lands nowhere.

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/card_probe_node.py <profile>

Prints `CARD <subkind> <card_id>` lines, then `RESOLVED <card_id> <value>` per tap, and exits
after both expected taps or after --timeout seconds (default 300).
"""

import argparse
import asyncio
import hashlib
import json
import sys
import time
import uuid
from pathlib import Path

import aiohttp
import devhost

BASE = "http://127.0.0.1:9890"
ENV = Path("/home/user/.hermes/hermeslink-gw-staging.env")


def tokens():
    out = {}
    for line in ENV.read_text().splitlines():
        if line.startswith("HERMESLINK_") and "=" in line:
            k, v = line.split("=", 1)
            out[k] = v.strip()
    return out


def exec_card(card_id):
    return {
        "op": "approval", "card_id": card_id, "subkind": "exec",
        "target": {"profile": None},  # filled by caller
        "session_key": f"sk-{card_id}",
        # 固定 msg_id：网关对 approval 按 msg_id 幂等（reusing seq），所以"再发一次"不是第二张卡，
        # 而是把同一张卡推给**后来才订阅上的**设备。
        "msg_id": f"probe-{card_id}",
        # The real node sends Hermes' own approvals.timeout as an absolute deadline and the gateway
        # stamps `resolved_choice='timeout'` past it. A probe that omits it leaves a card in the
        # owner's 待决 queue FOREVER — measured 2026-11-01: seven probe cards from earlier gate runs
        # were still sitting there, and every one of them read as "待决没有超时".
        "expires_at_ms": int((time.time() + 600) * 1000),
        "command": "rm -rf /var/tmp/build && ./gradlew assembleRelease",
        "description": "The agent wants to clean the build directory before packaging.",
        "smart_denied": False,
        "text": "Approve running this command?",
        "actions": [
            {"label": "Approve once", "choice": "once", "style": "primary"},
            {"label": "Allow for session", "choice": "session", "style": ""},
            {"label": "Always allow", "choice": "always", "style": ""},
            {"label": "Deny", "choice": "deny", "style": "danger"},
        ],
    }


def model_card(card_id):
    return {
        "op": "card", "card_id": card_id, "subkind": "model",
        "title": "Choose a model", "text": "Current: deepseek-flash · q_lqai_cn",
        "options": [],
        "payload": {
            "current_model": "deepseek-flash", "current_provider": "q_lqai_cn",
            "total_models": 2,
            "providers": [
                {"provider": "q_lqai_cn", "label": "LQ AI", "total_models": 2,
                 "models": [{"model": "deepseek-flash", "current": True},
                            {"model": "deepseek-pro", "current": False}]},
                {"provider": "local", "label": "Local (llama.cpp)", "total_models": 1,
                 "models": [{"model": "qwen3-8b", "current": False}]},
            ],
        },
    }


def slash_card(card_id):
    return {
        "op": "card", "card_id": card_id, "subkind": "slash_confirm",
        "title": "Reload MCP servers?", "text": "This restarts every MCP connection.",
        "options": [
            {"value": "once", "label": "Approve once", "style": "primary"},
            {"value": "always", "label": "Always approve", "style": ""},
            {"value": "cancel", "label": "Cancel", "style": "danger"},
        ],
    }


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("profile", nargs="?", default="uiprobe-card")
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--expect-taps", type=int, default=2)
    # R2 §13-③: the approval's command decides whether the shade may approve it, so the probe has to be
    # able to send a specific one instead of only its built-in destructive sample.
    ap.add_argument("--command", default="")
    ap.add_argument("--only", default="", help="send just one card kind: exec | model | slash")
    # A client only receives chat content for the (node, profile) pairs it subscribed to at hello
    # (gateway `Client.wants()`, the crosstalk fix). A card sent the instant the probe connects is
    # therefore stored but never pushed, because no App has that pair yet. Waiting here lets the
    # App link (and pick the pair up into its subscriptions) before the card goes out.
    ap.add_argument("--delay", type=float, default=0.0,
                    help="seconds to hold after hello.ack before sending the card")
    # Deterministic version of --delay: wait until some connected App actually subscribes to
    # (node, profile) before sending. The gateway fans chat content out per subscribed pair only
    # (Client.wants()), so a card sent before any App picked the pair up is stored and silently
    # NOT delivered — which reads on the phone as "no notification", i.e. as a product bug.
    ap.add_argument("--resend-after", type=float, default=0.0,
                    help="秒数：首轮发完后再补发一次同一张卡（同一 msg_id，网关幂等）。"
                         "多设备在线时 '某台 App 已订阅' 不等于 '这一台已订阅'，"
                         "补发一次才让门禁在看得到的那台设备上确定成立。")
    ap.add_argument("--subscribed-device", default="",
                    help="只认这个设备（diagnostics 的 clients[].device）订阅上才算过。"
                         "多设备在线时，别的设备抢先订阅会让等待提前满足，被测那台其实还没订阅。")
    ap.add_argument("--wait-subscribed", type=float, default=0.0,
                    help="seconds to wait for an App to subscribe to this (node, profile) pair")
    # Let the gate pick the exact send moment (after it has confirmed the device link is up AND the
    # app's inbound reader is idle). Without this the card is sent on a fixed 9 s delay that lands
    # in the middle of a cold-start replay burst on a busy staging gateway, where the single live
    # frame is buried behind hundreds of replay batches and never renders (M-808, 2026-12-10).
    ap.add_argument("--await-go", action="store_true",
                    help="after SUBSCRIBED and the 9 s screen-clear hold, block until the gate writes "
                         "one line to stdin before sending the card")
    args = ap.parse_args()

    # Never publish under a REAL profile name. This probe registers its own node, so a real name
    # (`default` / `ada` / `syslog`) makes a second chat with that title appear — the owner saw
    # "两个 syslog 会话" after a run used `syslog`. Real profiles belong to the live node only; the
    # client-side prune used to miss it too (fixed in ContactMerge.staleConversations).
    if args.profile in {"default", "ada", "syslog", "uiprobe", "main"}:
        raise SystemExit(
            f"refusing to probe under the real profile name {args.profile!r} — "
            f"use a fixture name like 'card-probe-<what>'"
        )

    env = tokens()
    # 唯一：同一秒里起两个探针（read-only 卡 + destructive 卡）曾共用一个 node_id，
    # 后连上的把先连上的踢下线（hub 判为 reconnected），第一张卡于是落在了一个已断的会话上。
    node_id = "card-probe-%d-%s" % (int(time.time()), hashlib.sha1(args.profile.encode()).hexdigest()[:6])
    cards = {}

    async with aiohttp.ClientSession() as session:
        ws = await session.ws_connect(
            BASE.replace("http", "ws") + "/node",
            headers={"Authorization": f"Bearer {devhost.node_credential(node_id)}"},
            heartbeat=30,
        )
        await ws.send_str(json.dumps({
            "op": "hello", "protocol": 1, "node": node_id,
            "profiles": [args.profile], "since_seq": 0,
        }))
        ack = json.loads((await ws.receive()).data)
        if ack.get("op") != "hello.ack":
            print("FAIL handshake:", ack)
            return 1
        print(f"NODE {node_id} PROFILE {args.profile}", flush=True)

        if args.delay > 0:
            deadline_hold = time.time() + args.delay
            while time.time() < deadline_hold:
                try:
                    await asyncio.wait_for(ws.receive(), 2)
                except asyncio.TimeoutError:
                    pass

        if args.wait_subscribed > 0:
            pair = f"{node_id}/{args.profile}"
            deadline_hold = time.time() + args.wait_subscribed
            subscribed = False
            while time.time() < deadline_hold:
                try:
                    async with session.get(
                        BASE + "/api/v1/diagnostics",
                        headers={"Authorization": f"Bearer {env['HERMESLINK_APP_TOKEN']}"},
                    ) as resp:
                        inv = await resp.json()
                    for c in inv.get("clients") or []:
                        if args.subscribed_device and c.get("device") != args.subscribed_device:
                            continue
                        if pair in (c.get("profiles") or []):
                            subscribed = True
                            break
                except Exception:  # noqa: BLE001 - a failed poll is "not yet", not "failed"
                    pass
                if subscribed:
                    break
                # Keep draining the node socket while we wait, or the connection stalls on a
                # full buffer.
                try:
                    await asyncio.wait_for(ws.receive(), 1.5)
                except asyncio.TimeoutError:
                    pass
            print(f"SUBSCRIBED {pair} {subscribed}", flush=True)
            # The App suppresses notifications while it is on screen (`Link.appVisible`): it updates
            # the list live instead. A card that lands in the second between "subscribed" and "the
            # gate pressed HOME" is delivered and then silently NOT notified — measured 2026-11-01,
            # which read as "the approval notification is missing". Hold long enough for the screen
            # to be gone.
            await asyncio.sleep(9)
            if args.await_go:
                print("AWAITGO", flush=True)
                line = await asyncio.get_running_loop().run_in_executor(None, sys.stdin.readline)
                print(f"GO {bool(line)}", flush=True)

        kinds = [("exec", exec_card), ("model", model_card), ("slash", slash_card)]
        if args.only:
            kinds = [k for k in kinds if k[0] == args.only]
        for sub, builder in kinds:
            cid = uuid.uuid4().hex[:16]
            frame = builder(cid)
            if args.command and sub == "exec":
                frame["command"] = args.command
            frame["target"] = {"profile": args.profile}
            if sub == "exec":
                # The approval op carries session_key; the plugin's card op carries card_id.
                frame["op"] = "approval"
            else:
                frame["op"] = "card"
            await ws.send_str(json.dumps(frame))
            cards[cid] = sub
            print(f"CARD {sub} {cid}", flush=True)
            await asyncio.sleep(0.4)
            if args.resend_after > 0 and sub == "exec":
                await asyncio.sleep(args.resend_after)
                await ws.send_str(json.dumps(frame))
                print(f"RESEND {sub} {cid}", flush=True)
                await asyncio.sleep(0.4)

        deadline = time.time() + args.timeout
        taps = 0
        while time.time() < deadline and taps < args.expect_taps:
            try:
                msg = await asyncio.wait_for(ws.receive(), 5)
            except asyncio.TimeoutError:
                continue
            if msg.type != aiohttp.WSMsgType.TEXT:
                break
            frame = json.loads(msg.data)
            if frame.get("op") not in ("card.resolve", "approval.resolve"):
                continue
            taps += 1
            cid = str(frame.get("card_id") or frame.get("session_key") or "").replace("sk-", "")
            value = str(frame.get("value") or frame.get("choice") or "")
            print(f"RESOLVED {cid} {value}", flush=True)
            # Echo the outcome the way the real plugin does.
            if frame.get("op") == "card.resolve":
                await ws.send_str(json.dumps({
                    "op": "card.resolved", "card_id": cid, "value": value,
                    "ok": True, "result_text": f"applied {value}",
                }))
        print(f"TAPS {taps}", flush=True)
        await ws.close()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
