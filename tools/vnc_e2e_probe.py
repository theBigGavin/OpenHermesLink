#!/usr/bin/env python3
"""端到端体检：客户端那条 WebView 链路，用机器代替手机走一遍。

1. 用 app token 换 5 分钟短票（/api/v1/vnc/url）
2. 带票取页面（/vnc/），拿 cookie
3. 用 cookie 连 /vnc/ws，读第一条二进制帧 —— 应该是 RFB 版本横幅

任何一步失败都打印实际读数，不猜。
"""
import asyncio
import os
import pathlib
import ssl
import sys

import aiohttp


def token() -> str:
    p = pathlib.Path(os.path.expanduser("~/.hermes/hermeslink-gw.env"))
    for line in p.read_text().splitlines():
        if line.startswith("HERMESLINK_APP_TOKEN="):
            return line.split("=", 1)[1].strip()
    raise SystemExit("no HERMESLINK_APP_TOKEN")


async def main() -> int:
    base = "https://127.0.0.1:50191"
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    t = token()
    async with aiohttp.ClientSession() as s:
        async with s.get(f"{base}/api/v1/vnc/url", headers={"Authorization": f"Bearer {t}"}, ssl=ctx) as r:
            body = await r.json()
            print(f"1) ticket: {r.status} url={body.get('url', '')[:70]}… expires_in={body.get('expires_in')}")
            if r.status != 200:
                print("   FAIL", await r.text())
                return 1
            url = body["url"]
        async with s.get(url, ssl=ctx) as r:
            page = await r.text()
            print(f"2) page: {r.status} bytes={len(page)} cookie={('hl_vnc' in r.cookies)} "
                  f"novnc={'RFB' in page or 'noVNC' in page}")
            if r.status != 200:
                return 1
            cookie = r.cookies.get("hl_vnc")
        ws_url = url.split("/vnc/?")[0].replace("https://", "wss://") + "/vnc/ws"
        cookies = {"hl_vnc": cookie.value} if cookie else {}
        async with s.ws_connect(ws_url, ssl=ctx, protocols=["binary"], timeout=20,
                                headers={"Cookie": f"hl_vnc={cookie.value}"} if cookie else {}) as ws:
            print(f"3) ws: handshake ok protocol={ws.protocol!r}")
            msg = await asyncio.wait_for(ws.receive(), timeout=15)
            if msg.type == aiohttp.WSMsgType.BINARY:
                banner = msg.data[:32]
                print(f"4) first frame: {len(msg.data)} bytes {banner!r}")
                ok = b"RFB" in banner
                print("RESULT:", "PASS — 屏幕那端已经回了 RFB 握手" if ok else "FAIL — 收到的不是 RFB")
                return 0 if ok else 1
            print(f"4) FAIL: frame type {msg.type} data={msg.data!r}")
            return 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
