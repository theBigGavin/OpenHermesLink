#!/usr/bin/env python3
"""Concurrency checks the earlier load run did not cover.

  seq      50 parallel sends into ONE conversation must produce 50 distinct, gapless seq numbers.
           A duplicate seq silently reorders the chat or overwrites a row on the client.
  blocking a node that stops reading must not slow down everybody else. If the gateway awaits a
           socket whose peer is not draining, one wedged phone/laptop takes the whole fan-out down.

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/concurrency_test.py
"""
from __future__ import annotations

import asyncio
import json
import os
import ssl
import sys
import time
import urllib.request

import devhost  # 硬护栏：导入即拒绝指向生产的 base（排在 aiohttp 之前，先于任何网关连接）
import aiohttp

# 被测网关 = devhost 选中的那个。原值写死生产直连口 https://127.0.0.1:50191：
# 于是一轮 50 并发写进的是**生产库**，而第 118 行按 devhost.db_name()（staging）数行 →
# 数出 db=0 判红；同时每跑一次往生产写 220 行 probe-conc-* 测试数据（2026-11-04 实测残留 2 个节点 440 行）。
BASE = devhost.gw_base().rstrip("/")
CONC = 50
results: list[tuple[str, bool, str]] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    results.append((label, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}")


def env() -> dict[str, str]:
    out = {}
    for line in open(os.path.expanduser("~/.hermes/hermeslink-gw-staging.env")):
        if "=" in line and not line.strip().startswith("#"):
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip().strip('"')
    return out


def psql(sql: str) -> str:
    import subprocess
    return subprocess.run(
        ["sudo", "-n", "docker", "exec", "hermeslink-pg", "psql", "-U", "hermeslink",
         "-d", devhost.db_name(), "-tAc", sql],
        capture_output=True, text=True,
    ).stdout.strip()


def credential(node: str) -> str:
    req = urllib.request.Request(
        BASE + "/api/v1/nodes/credential",
        data=json.dumps({"node_id": node}).encode(), method="POST",
        headers={"Authorization": "Bearer " + env()["HERMESLINK_APP_TOKEN"],
                 "Content-Type": "application/json"},
    )
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    with urllib.request.urlopen(req, timeout=20, context=ctx) as r:
        return json.loads(r.read())["credential"]


async def main() -> int:
    e = env()
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    headers = {"Authorization": "Bearer " + e["HERMESLINK_APP_TOKEN"]}
    node = f"probe-conc-{int(time.time())}"
    cred = credential(node)
    # A credential alone does not register the node: /api/v1/send answers 409 "unknown node" until a
    # link has said hello once. Register it the way a real node does, then drop the link.
    async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=ctx)) as reg:
        async with reg.ws_connect(BASE + "/node",
                                  headers={"Authorization": "Bearer " + cred}) as ws0:
            await ws0.send_json({"op": "hello", "protocol": 1, "node": node,
                                 "profiles": ["default"], "instance": "register"})
            await ws0.receive()
    await asyncio.sleep(0.3)

    async with aiohttp.ClientSession(headers=headers, connector=aiohttp.TCPConnector(ssl=ctx)) as s:
        # ---- seq allocation under parallel writes -------------------------------
        async def send(i: int):
            async with s.post(BASE + "/api/v1/send",
                              json={"node": node, "profile": "default", "text": f"conc {i}"}) as r:
                return r.status, (await r.json() if r.content_type == "application/json" else {})

        t0 = time.perf_counter()
        replies = await asyncio.gather(*(send(i) for i in range(CONC)))
        elapsed = time.perf_counter() - t0

        codes = [c for c, _ in replies]
        seqs = sorted(int(p["seq"]) for c, p in replies if c == 200 and p.get("seq") is not None)
        check(f"{CONC} parallel sends all accepted",
              codes.count(200) == CONC, f"{codes.count(200)}/{CONC} in {elapsed:.1f}s")
        check("every send got a seq", len(seqs) == CONC, f"{len(seqs)} seq values")
        check("seq values are unique", len(set(seqs)) == len(seqs),
              f"{len(set(seqs))} distinct")
        check("seq range is gapless", seqs and (seqs[-1] - seqs[0] + 1) == len(seqs),
              f"{seqs[0]}..{seqs[-1]}" if seqs else "none")

        # `/new` is relayed as ordinary text (the reset itself happens inside Hermes on the node).
        # What the gateway owes us is that 50 of them in flight neither error nor collide.
        t0 = time.perf_counter()
        new_replies = await asyncio.gather(*(
            s.post(BASE + "/api/v1/send", json={"node": node, "profile": "default", "text": "/new"})
            for _ in range(CONC)))
        new_codes = [r.status for r in new_replies]
        for r in new_replies:
            await r.read()
        check(f"{CONC} parallel /new relays all accepted",
              new_codes.count(200) == CONC,
              f"{new_codes.count(200)}/{CONC} in {time.perf_counter() - t0:.1f}s")

        rows = psql(f"select count(*) from messages where node_id='{node}'")
        check("stored rows match sends", rows == str(CONC * 2), f"db={rows}")

        # ---- does one wedged reader slow the broadcast? ------------------------
        async def measure_send_latency(tag: str) -> float:
            lat = []
            for i in range(60):
                t = time.perf_counter()
                async with s.post(BASE + "/api/v1/send",
                                  json={"node": node, "profile": "default",
                                        "text": "x" * 2000}) as r:
                    await r.read()
                lat.append(time.perf_counter() - t)
            lat.sort()
            p95 = lat[int(len(lat) * 0.95) - 1]
            print(f"      {tag}: p50 {lat[len(lat) // 2] * 1000:.0f}ms p95 {p95 * 1000:.0f}ms")
            return p95

        baseline = await measure_send_latency("no stalled reader")

        wedged = aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=ctx))
        ws = await wedged.ws_connect(
            BASE + "/node", headers={"Authorization": "Bearer " + credential(node)})
        await ws.send_json({"op": "hello", "protocol": 1, "node": node,
                            "profiles": ["default"], "instance": "wedged"})
        # Deliberately never read: the peer stops draining and the socket backs up.
        await asyncio.sleep(0.5)
        stalled = await measure_send_latency("one wedged node attached")

        check("a wedged reader does not stall other sends",
              stalled < max(0.5, baseline * 4),
              f"p95 {baseline * 1000:.0f}ms -> {stalled * 1000:.0f}ms")
        await ws.close()
        await wedged.close()

    psql(f"delete from messages where node_id='{node}';"
         f"delete from profiles where node_id='{node}';"
         f"delete from nodes where node_id='{node}';"
         f"delete from node_credentials where node_id='{node}'")

    failed = [label for label, ok, _ in results if not ok]
    print(f"\n{len(results) - len(failed)} passed, {len(failed)} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
