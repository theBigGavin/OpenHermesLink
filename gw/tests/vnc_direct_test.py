#!/usr/bin/env python3
"""直连（IPv6）VNC 入口的纯单元测试 —— 不连库、不起服务、不改线上状态。

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/vnc_direct_test.py

为什么要这层：入口地址决定客户端连哪条链路，判错的两个方向都很难受 ——
把不可达的地址下发出去，客户端会先卡住再回退（比直接走网关更慢）；
把可达的地址拒掉，就等于白做。所以边界（非全局 v6、端口缺失、票据过期、
每节点凭据冒充别的 device）都要有用例钉住。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from hermeslink_gateway import vnc_direct  # noqa: E402

results: list[tuple[str, bool, str]] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    results.append((label, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}")


PIN = "zA0+AVE/SeIFqAKyNcbWIcpUaq5S4kmbmTrOT7aJQjM="
V6 = "2408:8459:450:bd9:1c22:ddff:fe34:f049"


def body(**over: object) -> dict:
    b = {
        "device": "m1",
        "ipv6": V6,
        "ports": {"5902": 8889, "5900": 8888},
        "maps": "8888=5900,8889=5902",
        "lan_v4": "192.168.32.111",
        "updated_at": "2026-10-31T00:05:25+0800",
    }
    b.update(over)
    return b


# ---------------------------------------------------------------- 接受
entry, why = vnc_direct.parse_announce(body(pin=PIN), bound_node="m1", now=1000.0)
check("合法上报被接受", entry is not None, why)
assert entry
check("ipv6 归一化", entry["ipv6"] == V6, entry["ipv6"])
check("端口取 5902 的外部映射", entry["port"] == 8889, str(entry["port"]))
check("pin 原样保留", entry["pin"] == PIN)
check("at 用注入的时间", entry["at"] == 1000.0)

ws = vnc_direct.ws_for(entry)
check("直连 WS 是 wss + 方括号 v6 + 中继端口 + /websockify",
      ws == f"wss://[{V6}]:8889/websockify", ws)
health = vnc_direct.probe_for(entry)
check("探针走同一条 TLS 路径", health == f"https://[{V6}]:8889/", health)

entry2, why = vnc_direct.parse_announce(body(), bound_node="m1", default_pin=PIN, now=1.0)
check("正文没带 pin 时用网关证书指纹兜底",
      entry2 is not None and entry2["pin"] == PIN, why)

# ---------------------------------------------------------------- 拒绝
cases = [
    ("非 v6（v4 地址）", body(ipv6="1.2.3.4")),
    ("ULA", body(ipv6="fd7a:115c:a1e0::1")),
    ("link-local", body(ipv6="fe80::1")),
    ("loopback", body(ipv6="::1")),
    ("v4-mapped", body(ipv6="::ffff:1.2.3.4")),
    ("缺 ports", body(ports={})),
    ("端口越界", body(ports={"5902": 70000})),
    ("pin 不是 sha256", body(pin="deadbeef")),
    ("每节点凭据冒充别人的 device", body(device="m4")),
    ("空 ipv6", body(ipv6="")),
]
for label, b in cases:
    got, reason = vnc_direct.parse_announce(b, bound_node="m1", now=1.0)
    check(f"拒绝：{label}", got is None and bool(reason), reason)

entry3, _ = vnc_direct.parse_announce(body(), bound_node="", now=1.0)
check("共享节点令牌时采信正文的 device", entry3 is not None and entry3["device"] == "m1")

# ---------------------------------------------------------------- 下发
table = {
    "m1": {"device": "m1", "ipv6": V6, "port": 8889, "pin": PIN, "at": 1000.0},
    "old": {"device": "old", "ipv6": "2408:1:2:3::9", "port": 8889, "pin": PIN, "at": 0.0},
}
fresh = vnc_direct.entries_for(table, now=1100.0, ttl=900)
check("只下发未过期的入口", [e["device"] for e in fresh] == ["m1"],
      str([e["device"] for e in fresh]))
check("age_s 是真实秒数", fresh and fresh[0]["age_s"] == 100, str(fresh[0]["age_s"] if fresh else ""))
check("条目带 ws 与 health", bool(fresh) and fresh[0]["ws"].startswith("wss://[2408:")
      and fresh[0]["health"].startswith("https://[2408:"))

both = vnc_direct.entries_for(
    {"m1": table["m1"], "m2": {"device": "m2", "ipv6": "2408:1:2:3::9", "port": 8889,
                               "pin": PIN, "at": 1090.0}},
    now=1100.0,
)
check("多个入口按新鲜度排序", [e["device"] for e in both] == ["m2", "m1"],
      str([e["device"] for e in both]))
check("每个条目都有 ws/health/pin", all(k in both[0] for k in ("ws", "health", "pin")))

failed = [r for r in results if not r[1]]
print(f"\n{len(results) - len(failed)}/{len(results)} passed")
sys.exit(1 if failed else 0)
