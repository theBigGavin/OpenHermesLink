#!/usr/bin/env python3
"""Load the gateway the way the phone does, and report where it bends.

Three phases, each at several concurrency levels:

  read   GET  /api/v1/messages      — what opening a chat does
  send   POST /api/v1/send          — the only write path (store row, then push)
  media  GET  /m/<id>?exp&sig       — what opening a picture does

Everything runs against a probe node (`probe-load`), never a real conversation; `--cleanup`
removes the rows afterwards. Reported numbers are measured wall-clock latencies
(p50/p95/p99), not one average that hides the tail — the tail is what a phone feels.

Usage: loadtest.py --levels 1,8,32,64 --per-level 200 [--cleanup]
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import ssl
import subprocess
import sys
import time

import aiohttp

GW = "https://127.0.0.1:50191"
NODE = "probe-load"
PROFILE = "default"


def env(name: str) -> str:
    v = os.environ.get(name)
    if v:
        return v
    path = os.path.expanduser("~/.hermes/hermeslink-gw.env")
    for line in open(path, encoding="utf-8"):
        if line.startswith(name + "="):
            return line.split("=", 1)[1].strip().strip('"')
    return ""


def pct(xs: list[float], q: float) -> float:
    if not xs:
        return 0.0
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(q * (len(xs) - 1))))]


async def drive(session: aiohttp.ClientSession, conc: int, total: int, call) -> dict:
    sem = asyncio.Semaphore(conc)
    lat: list[float] = []
    errors = 0
    started = time.perf_counter()

    async def one(i: int) -> None:
        nonlocal errors
        async with sem:
            t0 = time.perf_counter()
            method, url, *rest = call(i)
            try:
                async with session.request(method, url, **(rest[0] if rest else {})) as resp:
                    await resp.read()
                    ok = 200 <= resp.status < 300
            except Exception:
                ok = False
            lat.append(time.perf_counter() - t0)
            if not ok:
                errors += 1

    await asyncio.gather(*(one(i) for i in range(total)))
    elapsed = max(time.perf_counter() - started, 1e-9)
    return {
        "n": total, "ok": len(lat) - errors, "err": errors,
        "p50": pct(lat, 0.5), "p95": pct(lat, 0.95), "p99": pct(lat, 0.99),
        "rps": total / elapsed,
    }


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--levels", default="1,8,32,64")
    ap.add_argument("--per-level", type=int, default=200)
    ap.add_argument("--gw", default=GW)
    ap.add_argument("--cleanup", action="store_true")
    ap.add_argument("--media-id", default="")
    args = ap.parse_args()

    token = env("HERMESLINK_APP_TOKEN")
    if not token:
        print("no app token", file=sys.stderr)
        return 2
    headers = {"Authorization": f"Bearer {token}"}
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE

    async with aiohttp.ClientSession(headers=headers, connector=aiohttp.TCPConnector(ssl=ctx)) as s:
        if args.media_id:
            path = f"/api/v1/media/url?media_id={args.media_id}"
            async with s.get(args.gw + path) as r:
                media_url = (await r.json())["url"]
        else:
            async with s.get(args.gw + "/api/v1/app-version") as r:
                media_url = (await r.json())["url"]
    # The manifest points at the direct listener; keep whatever host it names but talk to the
    # local one so the router/firewall is not part of the measurement.
    media_url = media_url.replace("203.0.113.10", "127.0.0.1")

    rows: list[dict] = []
    for conc in [int(x) for x in args.levels.split(",")]:
        connector = aiohttp.TCPConnector(limit=conc + 8, ssl=ctx)
        async with aiohttp.ClientSession(
            connector=connector, headers=headers, timeout=aiohttp.ClientTimeout(total=180)
        ) as session:
            phases = (
                ("read", args.per_level * 2,
                 lambda i: ("GET", f"{args.gw}/api/v1/messages?node={NODE}&profile={PROFILE}&limit=50")),
                ("send", args.per_level,
                 lambda i: ("POST", f"{args.gw}/api/v1/send", {"json": {"node": NODE, "profile": PROFILE, "text": f"load {i}"}})),
                ("media", max(4, args.per_level // 10),
                 lambda i: ("GET", media_url)),
            )
            for name, total, mk in phases:
                row = await drive(session, conc, total, mk)
                row.update(phase=name, conc=conc)
                rows.append(row)
                print(f"{name:6} conc={conc:<3} n={total:<4} err={row['err']:<3} "
                      f"p50={row['p50']*1000:.0f}ms p95={row['p95']*1000:.0f}ms "
                      f"p99={row['p99']*1000:.0f}ms {row['rps']:.1f}/s", flush=True)

    print(json.dumps(rows))
    if args.cleanup:
        subprocess.run(
            ["sudo", "-n", "docker", "exec", "hermeslink-pg", "psql", "-U", "hermeslink",
             "-d", "hermeslink", "-c", "delete from messages where node_id='probe-load';"],
            capture_output=True,
        )
        print("cleaned probe-load rows")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
