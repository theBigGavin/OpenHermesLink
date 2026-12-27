#!/usr/bin/env python3
"""The history page carries the server clock, so a phone's own bubbles cannot drift past replies.

Owner report: `/restart` rendered ABOVE the "Restarting gateway" reply that answers it. The rows
were ordered correctly in the database (seq 9370 /restart -> 9371 reply -> 9372 done), so the
inversion happened on the device: a pending bubble sorts with `device time + (server - device)`, and
that offset was learned once when the socket connected. A phone whose clock drifts (or is corrected
by NTP) then sorts its own bubble past the reply to it.

Cells:
  * `/api/v1/messages` reports `server_time` in milliseconds;
  * it is the server's clock, not a replay of the request (checked against a local clock);
  * several successive reads stay monotonic, so a client may poll it as a clock.

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/history_clock_test.py
"""

import sys
import time
from pathlib import Path

import devhost  # 硬护栏：导入即拒绝指向生产的 base
import aiohttp

BASE = devhost.gw_base()
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
PROFILE = "default"

results = []


def check(label, ok, detail=""):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def token() -> str:
    for line in ENV_FILE.read_text().splitlines():
        if line.startswith("HERMESLINK_APP_TOKEN="):
            return line.split("=", 1)[1].strip()
    raise SystemExit("no app token")


async def main() -> int:
    hdr = {"Authorization": f"Bearer {token()}"}
    async with aiohttp.ClientSession() as session:
        stamps = []
        for _ in range(3):
            async with session.get(f"{BASE}/api/v1/messages",
                                   params={"profile": PROFILE, "node": "clock-probe", "limit": 1}, headers=hdr) as resp:
                body = await resp.json()
            stamps.append(body.get("server_time"))
            await __import__("asyncio").sleep(0.4)

        check("the history page reports server_time", all(isinstance(s, int) and s > 0 for s in stamps),
              str(stamps))
        now_ms = int(time.time() * 1000)
        check("server_time is the server's clock", all(abs(s - now_ms) < 120_000 for s in stamps),
              f"server_time={stamps[0]} local={now_ms}")
        check("successive reads are monotonic", stamps == sorted(stamps), str(stamps))

    bad = results.count(False)
    print(f"\n{len(results) - bad}/{len(results)} passed")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(__import__("asyncio").run(main()))
