#!/usr/bin/env python3
"""Outbound attachments: the node (agent) can deliver a real file to the App (report §9-3).

The half that was missing: the agent produced a file, but `send_document` fell through to a
"native file send unavailable" notice, and the node's `op=message` frame had no attachments at
all — so a report could only reach the phone as a path in prose.

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/node_attachment_test.py

Needs hermeslink-gw.service up. Uses a throwaway node/profile and removes everything it created.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import sys
import time
from pathlib import Path
from urllib import request as urlrequest
from urllib.error import HTTPError

import aiohttp
import devhost

BASE_HTTP = os.environ.get("HERMESLINK_GW_BASE", "http://127.0.0.1:9890")
BASE_WS = BASE_HTTP.replace("http://", "ws://").replace("https://", "wss://")
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
# 媒体目录跟被测网关走：staging 有自己的 staging-media，写死生产路径会去改生产的文件。
MEDIA_DIR = devhost.media_dir()

results: list[bool] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f" — {detail}" if detail else ""))


def env() -> dict:
    data = {}
    for line in ENV_FILE.read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            k, _, v = line.partition("=")
            data[k.strip()] = v.strip()
    return data


def upload(token: str, body: bytes, name: str, mime: str) -> tuple[int, dict]:
    req = urlrequest.Request(
        BASE_HTTP + "/api/v1/media", data=body,
        headers={
            "Authorization": f"Bearer {token}",
            "X-SHA256": hashlib.sha256(body).hexdigest(),
            "X-Filename": name,
            "Content-Type": mime,
        },
        method="POST",
    )
    try:
        with urlrequest.urlopen(req, timeout=30) as resp:
            return resp.status, json.loads(resp.read())
    except HTTPError as exc:
        return exc.code, {}


async def wait_for(predicate, timeout: float, what: str):
    deadline = time.time() + timeout
    while time.time() < deadline:
        got = predicate()
        if got:
            return got
        await asyncio.sleep(0.1)
    raise TimeoutError(f"never saw {what}")


async def main() -> int:
    cfg = env()
    app_token = cfg["HERMESLINK_APP_TOKEN"]
    run = str(int(time.time()))
    node_id = f"att-node-{run}"
    node_token = devhost.node_credential(node_id)
    profile = f"att-{run}"

    body = b"%PDF-1.4 probe report " + run.encode()
    code, up = upload(node_token, body, "agent-report.pdf", "application/pdf")
    check("node upload accepted", code == 200 and bool(up.get("media_id")), f"{code} {up.get('media_id')}")
    media_id = up.get("media_id", "")

    events: list[dict] = []
    acks: list[dict] = []
    async with aiohttp.ClientSession() as session:
        app_ws = await session.ws_connect(
            f"{BASE_WS}/app", headers={"Authorization": f"Bearer {app_token}"}, heartbeat=None
        )
        await app_ws.send_str(json.dumps({"op": "hello", "profiles": [{"node": node_id, "profile": profile}], "since_seq": 0}))

        async def app_reader():
            async for msg in app_ws:
                if msg.type == aiohttp.WSMsgType.TEXT:
                    events.append(json.loads(msg.data))

        app_task = asyncio.create_task(app_reader())
        await wait_for(lambda: next((e for e in events if e["op"] == "hello.ack"), None),
                       10, "app hello.ack")

        node_ws = await session.ws_connect(
            f"{BASE_WS}/node", headers={"Authorization": f"Bearer {node_token}"}, heartbeat=None
        )
        await node_ws.send_str(json.dumps({
            "op": "hello", "protocol": 1, "node": node_id, "profiles": [profile], "since_seq": 0,
        }))

        async def node_reader():
            async for msg in node_ws:
                if msg.type == aiohttp.WSMsgType.TEXT:
                    acks.append(json.loads(msg.data))

        node_task = asyncio.create_task(node_reader())
        await wait_for(lambda: next((a for a in acks if a.get("op") == "hello.ack"), None),
                       10, "node hello.ack")

        # An id the server never issued must be refused, not stored as a dead URL.
        await node_ws.send_str(json.dumps({
            "op": "message", "target": {"profile": profile}, "text": "bogus",
            "attachments": [{"media_id": "never-issued-" + run}],
        }))
        refused = await wait_for(
            lambda: next((a for a in acks if a.get("error") == "unknown media_id"), None),
            10, "refusal of an unknown media_id",
        )
        check("unknown media_id is refused", refused is not None, refused.get("error", ""))

        await node_ws.send_str(json.dumps({
            "op": "message", "target": {"profile": profile},
            "text": "报告写好了", "attachments": [{"media_id": media_id}],
        }))
        pushed = await wait_for(
            lambda: next((e for e in events
                          if e["op"] == "message" and e.get("text") == "报告写好了"), None),
            10, "pushed attachment message",
        )
        att = (pushed.get("attachments") or [{}])[0]
        check("live frame carries the attachment", bool(pushed.get("attachments")),
              json.dumps(att, ensure_ascii=False)[:160])
        check("name survives", att.get("name") == "agent-report.pdf", str(att.get("name")))
        check("mime survives", att.get("mime") == "application/pdf", str(att.get("mime")))
        check("size is the stored byte count", att.get("size") == len(body), str(att.get("size")))
        # 媒体 URL 现在带签名（`?exp=…&sig=…`），断言只看路径段，不看 query。
        check("uri points at the media route",
              str(att.get("uri", "")).split("?")[0].endswith(f"/m/{media_id}"), str(att.get("uri")))
        check("legacy `media` mirrors the first attachment",
              str(pushed.get("media", "")).split("?")[0].endswith(f"/m/{media_id}"), str(pushed.get("media")))

        # The row must carry the same content on a cold start, not only in the live frame.
        app_ws2 = await session.ws_connect(
            f"{BASE_WS}/app", headers={"Authorization": f"Bearer {app_token}"}, heartbeat=None
        )
        events.clear()
        await app_ws2.send_str(json.dumps({"op": "subscribe", "profiles": [{"node": node_id, "profile": profile}], "since_seq": 0}))

        async def app_reader2():
            async for msg in app_ws2:
                if msg.type == aiohttp.WSMsgType.TEXT:
                    events.append(json.loads(msg.data))

        task2 = asyncio.create_task(app_reader2())
        batch = await wait_for(lambda: next((e for e in events if e["op"] == "replay"), None),
                               10, "replay batch")
        row = next((r for r in batch["messages"] if r.get("text") == "报告写好了"), None)
        check("replay keeps the attachment", bool(row and row.get("attachments")),
              json.dumps((row or {}).get("attachments") or [], ensure_ascii=False)[:160])

        await app_ws2.close()
        task2.cancel()
        await node_ws.close()
        await app_ws.close()
        node_task.cancel()
        app_task.cancel()

    # Cleanup: rows, profile/node, media. The store is the owner's real chat surface.
    # Wait for the gateway to finish with the frames we just sent: a `deliver`/`broadcast`
    # still in flight calls ensure_profile() and recreates the row we are about to delete
    # (measured: the contact reappeared in the App's chat list after a "clean" run).
    await asyncio.sleep(0.8)
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    import asyncpg

    conn = await asyncpg.connect(cfg["HERMESLINK_DB_URL"])
    try:
        await conn.execute("DELETE FROM messages WHERE node_id = $1", node_id)
        await conn.execute("DELETE FROM audit WHERE node_id = $1", node_id)
        await conn.execute("DELETE FROM profiles WHERE node_id = $1", node_id)
        await conn.execute("DELETE FROM nodes WHERE node_id = $1", node_id)
        await conn.execute("DELETE FROM media_hashes WHERE media_id = $1", media_id)
    finally:
        await conn.close()
    for suffix in ("", ".pdf", ".name"):
        (MEDIA_DIR / f"{media_id}{suffix}").unlink(missing_ok=True)
    print("cleanup: probe rows, node/profile and media removed")

    ok = all(results)
    print("\n", "✅ NODE ATTACHMENT OK" if ok else "❌ FAILURES ABOVE")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
