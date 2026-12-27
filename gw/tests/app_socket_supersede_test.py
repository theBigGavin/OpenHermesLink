#!/usr/bin/env python
"""One install, one socket: a second hello from the same (device, client_id) closes the first.

The owner's diagnostics showed two `receipt persist` / `cache write` lines for one message. Cause:
a reconnect can overlap the old connection — the phone gives up on a silent socket after ~50 s and
dials again, while the old TCP stays half-open here and never gets a write to fail on. Both sockets
then handle the same inbound frames.

Contract proven here:
  * the second socket of the same install gets `hello.ack` and stays open;
  * the first socket is closed by the gateway (code 4409, "superseded");
  * `/api/v1/diagnostics` lists ONE client for that install afterwards;
  * a *different* client_id on the same device is NOT closed (two installs stay independent);
  * seven reconnects in a row still leave exactly ONE registration for the install — the flap guard
    (5 supersedes/60s) may stop *closing* older sockets, but it must not leave them in the fan-out
    registry (measured 2026-11-04: a stale link stayed registered for the gateway's whole lifetime).

    .venv/bin/python -u gw/tests/app_socket_supersede_test.py

Needs hermeslink-gw.service up. Uses the shared app token, throwaway subscriptions, and a made-up
client_id so it cannot disturb a real phone.
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import devhost  # noqa: E402  (硬护栏：导入即拒绝指向生产的 base)

import aiohttp  # noqa: E402

ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
BASE_HTTP = devhost.gw_base()
BASE_WS = BASE_HTTP.replace("http://", "ws://").replace("https://", "wss://")

passed = 0
failed = 0


def check(ok: bool, what: str, detail: str = "") -> None:
    global passed, failed
    if ok:
        passed += 1
        print(f"PASS {what}" + (f" — {detail}" if detail else ""))
    else:
        failed += 1
        print(f"FAIL {what}" + (f" — {detail}" if detail else ""))


def env() -> dict:
    data = {}
    for line in ENV_FILE.read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            k, _, v = line.partition("=")
            data[k.strip()] = v.strip()
    return data


AUTH = {"Authorization": ""}


async def hello(session, client_id: str, node: str, profile: str):
    ws = await session.ws_connect(f"{BASE_WS}/app", headers=AUTH, heartbeat=None)
    await ws.send_str(json.dumps({
        "op": "hello",
        "profiles": [{"node": node, "profile": profile}],
        "since_seq": 0,
        "client_id": client_id,
        "app_version": "0.0.0-gate",
        "app_build": 1,
        "platform": "gate",
    }))
    return ws


async def expect_ack(ws, timeout: float = 10.0) -> bool:
    """Read until hello.ack; True if it arrives."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            msg = await ws.receive(timeout=max(0.1, deadline - time.time()))
        except asyncio.TimeoutError:
            return False
        if msg.type != aiohttp.WSMsgType.TEXT:
            if msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.CLOSE):
                return False
            continue
        frame = json.loads(msg.data)
        if frame.get("op") == "hello.ack":
            return True
    return False


async def wait_closed(ws, timeout: float = 10.0) -> tuple[bool, int | None]:
    """True once the socket is closed; returns the close code the gateway sent."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            msg = await ws.receive(timeout=max(0.1, deadline - time.time()))
        except asyncio.TimeoutError:
            return False, None
        if msg.type == aiohttp.WSMsgType.CLOSE:
            return True, msg.data
        if msg.type == aiohttp.WSMsgType.CLOSED:
            return True, ws.close_code
        if msg.type == aiohttp.WSMsgType.ERROR:
            return True, ws.close_code
    return False, None


async def still_open(ws, seconds: float = 2.0) -> bool:
    """True if the socket sends nothing and stays open for `seconds` (i.e. it was not kicked)."""
    try:
        msg = await ws.receive(timeout=seconds)
    except asyncio.TimeoutError:
        return True
    return msg.type not in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED,
                            aiohttp.WSMsgType.ERROR)


async def main() -> int:
    cfg = env()
    AUTH["Authorization"] = f"Bearer {cfg['HERMESLINK_APP_TOKEN']}"
    run = str(int(time.time()))
    node = f"supersede-gate-{run}"
    profile = f"supersede-{run}"
    install = f"gate-{run}"
    other_install = f"gate-{run}-b"

    async with aiohttp.ClientSession() as session:
        # 1) first socket of the install
        first = await hello(session, install, node, profile)
        check(await expect_ack(first), "first hello acked", "socket 1 registered")
        check(await still_open(first, 1.0), "first socket open while it is the only one")

        # 2) same install, second socket -> the first must be closed by the gateway
        second = await hello(session, install, node, profile)
        check(await expect_ack(second), "second hello acked", "socket 2 registered")
        closed, code = await wait_closed(first, 10.0)
        check(closed, "older socket of the same install is closed", f"close code={code}")
        check(code == 4409, "close code says superseded (4409)", f"got {code}")
        check(await still_open(second, 1.5), "newer socket stays open")

        # 3) one client in the diagnostics inventory for that install
        async with session.get(f"{BASE_HTTP}/api/v1/diagnostics", headers=AUTH) as resp:
            check(resp.status == 200, "diagnostics reachable", f"HTTP {resp.status}")
            diag = await resp.json()
        mine = [c for c in diag.get("clients") or [] if (c.get("id") or "") == install[:8]]
        check(len(mine) == 1, "exactly one socket listed for the install", f"count={len(mine)}")

        # 4) a different install on the same device row is NOT kicked
        other = await hello(session, other_install, node, profile)
        check(await expect_ack(other), "second install hello acked")
        check(await still_open(second, 1.5), "other install does not kick the first install's socket")

        # 5) 重连风暴：连开 7 条必须仍然只有一条注册
        # 防抖闸门（同一安装 5 次/60s 就不再关旧连接）命中后，旧实现只是"不再关"，把它们留在
        # app_clients 里 —— 那是扇出收件人，等于该安装每条消息发两遍（2026-11-04 实测：风暴停了
        # 之后僵尸连接永久挂着）。这里要求闸门命中后仍然只剩一条注册。
        flap_install = f"flap{run[-4:]}"
        socks = []
        for _ in range(7):
            s = await hello(session, flap_install, node, profile)
            await expect_ack(s)
            socks.append(s)
            await asyncio.sleep(0.05)
        await asyncio.sleep(1.0)
        async with session.get(f"{BASE_HTTP}/api/v1/diagnostics", headers=AUTH) as resp:
            flap_diag = await resp.json()
        mine_flap = [c for c in flap_diag.get("clients") or []
                     if (c.get("id") or "") == flap_install[:8]]
        check(len(mine_flap) == 1,
              "flap guard keeps exactly one registered socket (7 reconnects in a row)",
              f"count={len(mine_flap)}")

        for ws in (second, other, *socks):
            await ws.close()

    print(f"\nPASS count: {passed}")
    if failed:
        print(f"FAIL count: {failed}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
