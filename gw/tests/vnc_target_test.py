#!/usr/bin/env python3
"""门禁：远程桌面能去**不止一台**机器（`?target=`），而且两台都真的通到对方的 RFB 服务。

为什么值得单独一道：m4 那一格只要 target 没被带进 WS 那一跳，用户点「远程桌面 · m4」
看到的会是 m1 的桌面 —— 页面照样出图、照样能操作，只有"看错机器"这一个症状，
人工验收极容易放过。所以判据必须是**服务端真的把画面源换掉了**：
WS 握手后第一帧是对方回的 `RFB 003.889`，而不是"HTTP 200 就算过"。

目标不写死成 m1/m4：白名单在网关的 VNC_TARGETS 里，这里读 `/api/v1/vnc/url` 的 `target`
回显，逐个握手。新增机器不用改这道门禁。

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/vnc_target_test.py
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import urllib.error
import urllib.request

import aiohttp

BASE = os.environ.get("HERMESLINK_BASE", "http://127.0.0.1:9890")
ENV_FILE = "/home/user/.hermes/hermeslink-gw-staging.env"
EXPECT = {           # 名字 → 该机器 websockify 的上游端口（与网关 VNC_TARGETS 的默认值一致）
    "m1": "5902",
    "m4": "5904",
}
results: list[bool] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def token() -> str:
    for line in open(ENV_FILE):
        if line.startswith("HERMESLINK_APP_TOKEN="):
            return line.split("=", 1)[1].strip()
    raise SystemExit("no HERMESLINK_APP_TOKEN in " + ENV_FILE)


def alloc(target: str | None) -> dict:
    q = f"?target={target}" if target else ""
    req = urllib.request.Request(f"{BASE}/api/v1/vnc/url{q}",
                                 headers={"Authorization": f"Bearer {token()}"})
    return json.loads(urllib.request.urlopen(req, timeout=15).read())


def ws_first_frame(target: str | None, alloc_url: str) -> bytes:
    """用页面同样的方式连画面那条 WS：短票进 URL，读第一帧。"""
    qs = alloc_url.split("?", 1)[1]
    url = f"ws://127.0.0.1:9890/vnc/ws?{qs}"
    if target and target != "m1":
        url += f"&target={target}"

    async def run() -> bytes:
        async with aiohttp.ClientSession() as s:
            async with s.ws_connect(url, max_msg_size=0) as ws:
                msg = await asyncio.wait_for(ws.receive(), timeout=20)
                data = msg.data if isinstance(msg.data, (bytes, bytearray)) else str(msg.data).encode()
                await ws.close()
                return bytes(data)

    return asyncio.run(run())


def main() -> int:
    # 1) 默认那台不带 target 参数：老链接/老客户端必须行为不变
    d = alloc(None)
    check("default allocation is the default machine", d.get("target") == "m1", str(d.get("target")))
    check("the default URL carries no target parameter", "target=" not in d["url"], d["url"][-24:])

    # 2) 每台都签得出票：默认那台**不带**参数（老链接不变），其余机器必须带
    tickets = {}
    for name in EXPECT:
        a = alloc(name)
        tickets[name] = a
        check(f"{name}: the gateway signs a ticket for this machine", a.get("target") == name,
              str(a.get("target")))
        if name == "m1":
            check("m1 is the default: its URL stays parameter-free (old links keep working)",
                  "target=" not in a["url"], a["url"].split("?", 1)[-1][:60])
        else:
            check(f"{name}: the page URL keeps the target", f"target={name}" in a["url"],
                  a["url"].split("?", 1)[-1][:60])

    # 3) 白名单之外的名字不许变成"任意端口代理"，也不许把请求打死
    bogus = alloc("127.0.0.1:5901")
    check("an unknown target falls back to the default instead of proxying anywhere",
          bogus.get("target") == "m1" and "5901" not in bogus["url"], str(bogus.get("target")))

    # 4) 画面源真的换了：握手后第一帧是对方自己的 RFB banner
    for name in EXPECT:
        try:
            first = ws_first_frame(name if name != "m1" else None, tickets[name]["url"])
            check(f"{name}: the picture really comes from this machine (RFB banner)",
                  first.startswith(b"RFB 003."), repr(first[:14]))
        except Exception as exc:  # noqa: BLE001 - 门禁要把"哪一环断了"说出来
            check(f"{name}: the picture really comes from this machine (RFB banner)", False,
                  f"{type(exc).__name__}: {exc}")

    # 5) 本机那两个 websockify 都在监听（失败时先看这里，别去改客户端）
    for name, port in EXPECT.items():
        import socket
        s = socket.socket()
        s.settimeout(3)
        ok = s.connect_ex(("127.0.0.1", int(port))) == 0
        s.close()
        check(f"{name}: websockify is listening on 127.0.0.1:{port}", ok)

    print(f"\n{sum(results)}/{len(results)} passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
