"""直连（IPv6）VNC 入口：节点上报 → 网关下发给客户端择优。

为什么单独一个模块：这段逻辑要能被**纯单元测试**覆盖（不连库、不起服务）。
网关重启后内存里的入口会消失，节点每 300s 心跳会把它带回来 —— 这是刻意的，
地址是**易变事实**（手机重新拨号即变），写进库只会留下一堆过期行。

上报方是**提供中继的那台机器**（当前是 m1），它读的是**手机的公网 IPv6**：
m1 自己在 USB 共享那条腿上没有公网 v6（NDP 不通，实测邻居一直 FAILED），
所以"上报自己的地址"这条老假设是错的，见 docs/REMOTE-DESKTOP.md。
"""
from __future__ import annotations

import base64
import binascii
import ipaddress
import time
from typing import Any, Dict, List, Optional

# 心跳 300s；三倍心跳没来就算过期。过期不是"删除"，只是不再下发 ——
# 一次网关重启或节点短暂离线不应该让客户端把直连入口记成永久可用。
HEARTBEAT_S = 300
TTL_S = 900

# 中继上 TLS websockify 对应的**内部**端口（m1 上 websockify 听 5902）。
WEBSOCKIFY_INTERNAL_PORT = "5902"


def _bad(reason: str) -> tuple[None, str]:
    return None, reason


def _valid_pin(value: str) -> bool:
    """sha256 的 base64：32 字节 -> 44 字符（含一个 '='）。"""
    try:
        raw = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        return False
    return len(raw) == 32


def parse_announce(
    body: Dict[str, Any],
    *,
    bound_node: str = "",
    default_pin: str = "",
    now: Optional[float] = None,
) -> tuple[Optional[Dict[str, Any]], str]:
    """校验一条上报。返回 (entry, "") 或 (None, 原因)。

    只接受**全局单播** IPv6：ULA/link-local/回环/组播一律拒绝 —— 它们在公网上到不了，
    收下来只会让客户端去连一个必然失败的地址，把"择优"变成"变慢"。
    """
    if not isinstance(body, dict):
        return _bad("body is not an object")

    device = str(body.get("device") or bound_node or "").strip()
    if not device:
        return _bad("device required")
    # 每节点凭据只能代表自己；地址是这台机器自己提供的中继，别嘴替别人。
    if bound_node and device != bound_node:
        return _bad(f"device {device!r} != credential node {bound_node!r}")

    raw_v6 = str(body.get("ipv6") or "").strip()
    try:
        addr = ipaddress.IPv6Address(raw_v6)
    except ValueError:
        return _bad("ipv6 invalid")
    if addr.ipv4_mapped or not addr.is_global or addr.is_multicast or addr.is_link_local:
        return _bad("ipv6 not a global unicast address")

    ports = body.get("ports") or {}
    if not isinstance(ports, dict):
        return _bad("ports must be an object")
    ext_raw = ports.get(WEBSOCKIFY_INTERNAL_PORT)
    try:
        port = int(str(ext_raw))
    except (TypeError, ValueError):
        return _bad(f"ports[{WEBSOCKIFY_INTERNAL_PORT!r}] required")
    if not 1 <= port <= 65535:
        return _bad("port out of range")

    pin = str(body.get("pin") or default_pin or "").strip()
    if pin and not _valid_pin(pin):
        return _bad("pin is not a sha256 base64 digest")

    return {
        "device": device,
        "ipv6": str(addr),
        "port": port,
        "pin": pin,
        "maps": str(body.get("maps") or "")[:120],
        "lan_v4": str(body.get("lan_v4") or "")[:64],
        "reported_at": str(body.get("updated_at") or "")[:40],
        "at": time.time() if now is None else now,
    }, ""


def ws_for(entry: Dict[str, Any]) -> str:
    """直连的 WS 地址（页面在网关域下，只有画面这一条流走直连）。

    为什么不让页面也搬到 m1 上：页面是本仓库的资产（手势分层、软键盘转 keysym、遥测），
    放到 m1 就得再维护一份同步；而它只有几百 KB，走网关那几跳的开销在打开一次的成本里
    可以忽略。真正贵的是 VNC 流（几 Mbps、秒级），那条走直连。
    """
    return f"wss://[{entry['ipv6']}]:{entry['port']}/websockify"


def probe_for(entry: Dict[str, Any]) -> str:
    """可达性探针：走同一条 TCP/TLS 路径，HTTP 200 就说明"这条腿通"。

    中继按**源前缀**放行，前缀变了它会先接受 TCP 再断开 —— 只连 TCP 是探测不出来的，
    必须真的发一个 HTTPS 请求（实测过：允许列表不含 B 的 /64 时，连接被立刻拒绝）。
    """
    return f"https://[{entry['ipv6']}]:{entry['port']}/"


def entries_for(
    entries: Dict[str, Dict[str, Any]],
    *,
    now: Optional[float] = None,
    ttl: int = TTL_S,
) -> List[Dict[str, Any]]:
    """把内存表摊平成客户端能直接用的列表，最新的排最前。"""
    at_now = time.time() if now is None else now
    out: List[Dict[str, Any]] = []
    for entry in entries.values():
        age = at_now - float(entry.get("at") or 0)
        if age < 0 or age > ttl:
            continue
        item = {
            "device": entry.get("device", ""),
            "ws": ws_for(entry),
            "health": probe_for(entry),
            "pin": entry.get("pin", ""),
            "age_s": int(age),
            "heartbeat_s": HEARTBEAT_S,
        }
        out.append(item)
    out.sort(key=lambda e: e["age_s"])
    return out
