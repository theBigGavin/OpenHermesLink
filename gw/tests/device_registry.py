#!/usr/bin/env python3
"""v0.3 §1 门禁：设备级凭证 —— 配对签发独立身份、旧 token 仍能连、单台吊销立刻生效、
多设备同时收广播且 last_seen 各自更新。

服务器侧，不需要模拟器；跑完自清理（它创建的设备行全部删除），可反复执行。

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_registry.py
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
import devhost
from pathlib import Path

ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
BASE = "http://127.0.0.1:9890"
BASE_WS = "ws://127.0.0.1:9890"
results: list[bool] = []
created: list[str] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def env() -> dict:
    out = {}
    for line in ENV_FILE.read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            k, _, v = line.partition("=")
            out[k.strip()] = v.strip()
    return out


def call(path: str, token: str, body: dict | None = None) -> tuple[int, dict]:
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(
        f"{BASE}{path}", data=data, method="POST" if body is not None else "GET",
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}")


def pair(app_token: str) -> dict:
    """Mint a code with the shared token, redeem it, return the new credential."""
    code = call("/api/v1/pairing", app_token, {})[1]["code"]
    status, body = call("/api/v1/pairing/redeem", "", {"code": code})
    assert status == 200, (status, body)
    created.append(body["device_id"])
    return body


def mac(secret: str, nonce: str, ts: int) -> str:
    return hmac.new(secret.encode(), f"{nonce}|{ts}".encode(), hashlib.sha256).hexdigest()


async def drain_until(ws, predicate, timeout: float, what: str) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            msg = await asyncio.wait_for(ws.receive(), timeout=max(0.1, deadline - time.time()))
        except asyncio.TimeoutError:
            break
        if msg.type.name != "TEXT":
            continue
        frame = json.loads(msg.data)
        if predicate(frame):
            return frame
    raise TimeoutError(f"never saw {what}")


async def device_link(session, device_id: str, secret: str, *, bad_mac: bool = False,
                      stale_ts: bool = False, hello: bool = True):
    """Open /app the way the App does: id in the header, proof inside the socket."""
    ws = await session.ws_connect(f"{BASE_WS}/app",
                                  headers={"Authorization": f"Bearer {device_id}"}, heartbeat=None)
    challenge = await drain_until(ws, lambda f: f.get("op") == "auth.challenge", 10, "auth.challenge")
    ts = int(time.time() * 1000) - (120_000 if stale_ts else 0)
    proof = mac(secret, challenge["nonce"], ts)
    if bad_mac:
        proof = mac("wrong-secret", challenge["nonce"], ts)
    await ws.send_str(json.dumps({"op": "auth", "nonce": challenge["nonce"], "ts": ts, "mac": proof}))
    if bad_mac or stale_ts:
        return ws, None
    ok = await drain_until(ws, lambda f: f.get("op") == "auth.ok", 10, "auth.ok")
    if hello:
        await ws.send_str(json.dumps({
            "op": "hello", "profiles": [{"node": NODE_NAME, "profile": "default"}],
            "since_seq": 0,
            "client_id": f"gate-{device_id}", "app_version": "0.3.0-dev", "app_build": 990,
            "platform": "android", "model": "GateTest", "device_name": "门禁设备",
            "os_version": "14",
        }))
        await drain_until(ws, lambda f: f.get("op") == "hello.ack", 10, "hello.ack")
    return ws, ok


# app WS 的 hello 契约（2026-11 起）：profiles 是对象数组 [{"node","profile"}]，
# 不是字符串数组 —— 传字符串会被网关以 fatal error 关掉（实测 2026-11-02：
# "profiles must be objects"，门禁的 legacy/设备握手两条一起超时）。
NODE_NAME = (env().get("HERMESLINK_MAINTENANCE_NODE") or "node-1").strip()


async def run() -> None:
    import aiohttp

    cfg = env()
    app_token = cfg["HERMESLINK_APP_TOKEN"]

    # ---- 1) two pairings -> two independent identities --------------------------------
    a = pair(app_token)
    b = pair(app_token)
    check("pairing mints a device_id per device", a["device_id"] != b["device_id"],
          f"{a['device_id']} vs {b['device_id']}")
    check("device_id shape (d_ + 12)", all(len(d["device_id"]) == 14 and d["device_id"].startswith("d_")
                                           for d in (a, b)))
    check("secrets are independent", a["device_secret"] != b["device_secret"])
    # 配对**故意**不再下发共享令牌：客户端拿到的只有自己的设备身份（2026-10-31 改的契约，
    # 这样一台设备被移除时不会牵动别人）。断言反过来写：token 必须缺席。
    check("配对只给设备身份、不下发共享令牌",
          not a.get("token") and bool(a.get("device_id")) and bool(a.get("device_secret")),
          f"keys={sorted(a.keys())}")

    # ---- 2) a device credential works over REST, a wrong secret does not -------------
    status, body = call("/api/v1/devices", f"{a['device_id']}.{a['device_secret']}")
    ids = [d["device_id"] for d in body.get("devices", [])]
    check("REST accepts id.secret", status == 200 and a["device_id"] in ids, f"HTTP {status}")
    status, _ = call("/api/v1/devices", f"{a['device_id']}.not-the-secret")
    check("REST refuses a wrong secret (401)", status == 401, f"HTTP {status}")
    status, _ = call("/api/v1/devices", "d_000000000000.deadbeef")
    check("REST refuses an unknown device (401)", status == 401, f"HTTP {status}")

    # ---- 3) 共享令牌还能连（0.2.x 不至于一夜失效），但它**不是一个设备** -----------
    # 2026-10-27 owner 定的规则：legacy 行是共享令牌的脚印（任何一次 curl 都会mint一个），
    # 撤不掉、名字还是旧的，所以它留在表里给运维查，但不进设备列表 —— Settings 里那条
    # "既不能用到也删不掉"的行就是这么消失的。门禁曾断言"必须列成 kind=legacy"，那是过时的。
    status, body = call("/api/v1/devices", app_token)
    legacy = [d for d in body.get("devices", []) if d["kind"] == "legacy"]
    check("共享令牌仍然可以认证（0.2.x 不失效）", status == 200, f"HTTP {status}")
    check("legacy 不是一个设备：共享令牌不进设备列表", len(legacy) == 0,
          f"{len(legacy)} legacy row(s)")
    check("列表里的每一行都是可辨认的真设备",
          all(str(d.get("device_id", "")).startswith("d_") for d in body.get("devices", [])),
          str([d.get("device_id") for d in body.get("devices", [])][:4]))

    async with aiohttp.ClientSession() as session:
        # legacy socket: no challenge, straight to hello.ack
        legacy_ws = await session.ws_connect(f"{BASE_WS}/app",
                                             headers={"Authorization": f"Bearer {app_token}"})
        await legacy_ws.send_str(json.dumps({
            "op": "hello", "profiles": [{"node": NODE_NAME, "profile": "default"}], "since_seq": 0,
        }))
        ack = await drain_until(legacy_ws, lambda f: f.get("op") == "hello.ack", 10, "legacy hello.ack")
        check("legacy socket connects without a challenge", ack["op"] == "hello.ack")

        # ---- 4) the HMAC handshake is what actually authenticates --------------------
        bad_ws, _ = await device_link(session, a["device_id"], a["device_secret"], bad_mac=True)
        msg = await asyncio.wait_for(bad_ws.receive(), timeout=10)
        check("a wrong HMAC closes the socket (4401)",
              msg.type.name == "CLOSE" and msg.data == 4401, f"{msg.type.name} {msg.data}")
        old_ws, _ = await device_link(session, a["device_id"], a["device_secret"], stale_ts=True)
        msg = await asyncio.wait_for(old_ws.receive(), timeout=10)
        check("a timestamp outside ±60s is refused (4401)",
              msg.type.name == "CLOSE" and msg.data == 4401, f"{msg.type.name} {msg.data}")

        ws_a, _ = await device_link(session, a["device_id"], a["device_secret"])
        ws_b, _ = await device_link(session, b["device_id"], b["device_secret"])
        check("two devices hold their own links", not ws_a.closed and not ws_b.closed)

        # ---- 5) list: current device badged, the other revocable ---------------------
        status, body = call("/api/v1/devices", f"{a['device_id']}.{a['device_secret']}")
        mine = {d["device_id"]: d for d in body.get("devices", [])}
        check("list marks the caller as current",
              mine.get(a["device_id"], {}).get("current") is True)
        check("list does not mark the other device as current",
              mine.get(b["device_id"], {}).get("current") is False)
        check("the other device is revocable, the current one is not",
              mine.get(b["device_id"], {}).get("revocable") is True
              and mine.get(a["device_id"], {}).get("revocable") is False)

        # a third device exists only to be revoked, so the broadcast has a subject
        c = pair(app_token)
        status, body = call("/api/v1/devices/revoke",
                            f"{a['device_id']}.{a['device_secret']}", {"device_id": c["device_id"]})
        check("revoking another device returns ok", status == 200, f"HTTP {status}")
        # both live sockets must hear the same event
        got_a = await drain_until(ws_a, lambda f: f.get("op") == "device.revoked", 10, "revoked on A")
        got_b = await drain_until(ws_b, lambda f: f.get("op") == "device.revoked", 10, "revoked on B")
        check("both devices receive the same broadcast",
              got_a["device_id"] == c["device_id"] == got_b["device_id"], got_a["device_id"])

        # ---- 6) the revoked device is cut off, the others are not --------------------
        status, _ = call("/api/v1/devices", f"{c['device_id']}.{c['device_secret']}")
        check("revoked device's next request is 401", status == 401, f"HTTP {status}")
        try:
            await session.ws_connect(f"{BASE_WS}/app",
                                     headers={"Authorization": f"Bearer {c['device_id']}"})
            handshake = 0
        except aiohttp.WSServerHandshakeError as exc:
            handshake = exc.status
        check("revoked device cannot open a socket", handshake == 401, f"HTTP {handshake}")
        status, _ = call("/api/v1/devices", f"{b['device_id']}.{b['device_secret']}")
        check("the other device is unaffected", status == 200, f"HTTP {status}")
        check("revoking the current device is refused",
              call("/api/v1/devices/revoke", f"{b['device_id']}.{b['device_secret']}",
                   {"device_id": b["device_id"]})[0] == 400)

        # ---- 7) per-device last_seen moves on its own -------------------------------
        _, body = call("/api/v1/devices", f"{a['device_id']}.{a['device_secret']}")
        before = {d["device_id"]: d["last_seen"] for d in body["devices"]}
        await asyncio.sleep(1.2)
        await ws_b.close()
        ws_b2, _ = await device_link(session, b["device_id"], b["device_secret"])
        _, body = call("/api/v1/devices", f"{a['device_id']}.{a['device_secret']}")
        after = {d["device_id"]: d["last_seen"] for d in body["devices"]}
        check("B's last_seen advanced on reconnect", after.get(b["device_id"]) != before.get(b["device_id"]),
              f"{before.get(b['device_id'])} -> {after.get(b['device_id'])}")
        check("A's last_seen did not move with it", after.get(a["device_id"]) == before.get(a["device_id"]))
        await ws_b2.close()

        for ws in (ws_a, legacy_ws):
            await ws.close()

    # ---- 8) the list shrinks after the revoke ---------------------------------------
    status, body = call("/api/v1/devices", f"{a['device_id']}.{a['device_secret']}")
    listed = [d["device_id"] for d in body.get("devices", [])]
    check("a revoked device is gone from the list", c["device_id"] not in listed)
    check("the two live devices are still listed",
          a["device_id"] in listed and b["device_id"] in listed)


def cleanup() -> None:
    if not created:
        return
    ids = ",".join("'" + d.replace("'", "") + "'" for d in created)
    subprocess.run(["docker", "exec", "hermeslink-pg", "psql", "-U", "hermeslink", "-d", devhost.db_name(),
                    "-qc", f"DELETE FROM devices WHERE device_id IN ({ids});"],
                   check=False, capture_output=True)


def main() -> int:
    try:
        asyncio.run(run())
    except Exception:
        import traceback
        traceback.print_exc()
        return 1
    finally:
        cleanup()
    passed = sum(results)
    print(f"\n{passed}/{len(results)} passed · cleanup: {len(created)} test device(s) removed")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
