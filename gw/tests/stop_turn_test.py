#!/usr/bin/env python3
"""§15 A2: the chat can stop the turn that is running in it.

`POST /api/v1/stop {profile}` asks the owning node to interrupt that chat's turn. The important part
is the answer: a stop that silently did nothing is worse than one that says so, so the gateway waits
for the node's `stop.ack` and reports `stopped` honestly.

Cells (real gateway, real adapter in this process, real session guard):
  * with a turn registered in the adapter's session map, a stop sets its interrupt event and the
    endpoint reports stopped=true;
  * the interrupt is scoped: only that chat's guard is set;
  * with nothing running, the endpoint reports stopped=false instead of a fake success;
  * an unknown profile is refused (no node publishes it).

Run it as:
    cd ~/hermes_space/hermeslink/gw/tests
    HERMES_DISABLE_LAZY_INSTALLS=1 ~/hermes_space/hermeslink/.venv/bin/python stop_turn_test.py
"""

import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERMES = "/home/user/.hermes/hermes-agent"
sys.path.insert(0, HERMES)
sys.path.insert(0, "/home/user/hermes_space/hermeslink/plugin")

import aiohttp  # noqa: E402

from hermeslink import adapter as adapter_module  # noqa: E402
import devhost

BASE = os.environ.get("HERMESLINK_GW_BASE", "http://127.0.0.1:9890")
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
RUN = str(int(time.time()))
NODE = f"st-node-{RUN}"
BUSY = f"st-busy-{RUN}"
IDLE = f"st-idle-{RUN}"

results = []


def _node_cred() -> str:
    """本测试的一次性节点凭据（共享 node token 在 STRICT=1 下被拒）。

    缓存一次：重复 mint 会轮换同一个 node_id 的 secret，第一次拿到的 token 立刻失效。
    """
    global __NODE_CRED
    try:
        return __NODE_CRED
    except NameError:
        pass
    __NODE_CRED = devhost.node_credential(NODE)
    return __NODE_CRED


def check(label, ok, detail=""):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def env() -> dict:
    data = {}
    for line in ENV_FILE.read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            k, _, v = line.partition("=")
            data[k.strip()] = v.strip()
    return data


class FakeConfig:
    def __init__(self, extra):
        self.extra = extra


async def main() -> int:
    cfg = env()
    hdr = {"Authorization": f"Bearer {cfg['HERMESLINK_APP_TOKEN']}"}

    adapter = adapter_module.HermesLinkAdapter(FakeConfig({
        "server": BASE.replace("http://", "ws://"),
        "token": _node_cred(),
        "node": NODE,
        "profiles": [BUSY, IDLE],
        "reconnect_backoff": "0.5",
    }))
    assert await adapter.connect(), "adapter failed to connect"
    await asyncio.sleep(1.0)

    async with aiohttp.ClientSession() as session:
        # A turn is running in BUSY: the same guard object the core installs per session.
        source = adapter.build_source(chat_id=BUSY, chat_name=BUSY, chat_type="dm",
                                      user_id="owner", user_name="owner")
        busy_key = adapter._source_session_key(source)
        idle_source = adapter.build_source(chat_id=IDLE, chat_name=IDLE, chat_type="dm",
                                           user_id="owner", user_name="owner")
        idle_key = adapter._source_session_key(idle_source)
        busy_guard = asyncio.Event()
        idle_guard = asyncio.Event()
        adapter._active_sessions[busy_key] = busy_guard
        adapter._active_sessions[idle_key] = idle_guard

        async with session.post(f"{BASE}/api/v1/stop", headers=hdr,
                               json={"profile": BUSY, "node": NODE}) as resp:
            body = await resp.json()
        check("a stop on a running turn reports stopped=true",
              resp.status == 200 and body.get("stopped") is True, f"{resp.status} {body}")
        check("the running turn's interrupt event is set", busy_guard.is_set(), "event not set")
        check("the other chat is untouched", not idle_guard.is_set(), "neighbour guard was set")

        # Nothing running in IDLE: dropping its guard first.
        adapter._active_sessions.pop(idle_key, None)
        async with session.post(f"{BASE}/api/v1/stop", headers=hdr,
                               json={"profile": IDLE, "node": NODE}) as resp:
            body = await resp.json()
        check("an idle chat is told nothing was running",
              resp.status == 200 and body.get("stopped") is False, f"{resp.status} {body}")

        async with session.post(f"{BASE}/api/v1/stop", headers=hdr,
                               json={"profile": "nobody-publishes-this"}, ) as resp:
            body = await resp.json()
        check("an unpublished profile is refused", resp.status == 409 and body.get("ok") is False,
              f"{resp.status} {body}")

        async with session.post(f"{BASE}/api/v1/stop",
                               json={"profile": BUSY}) as resp:
            check("the endpoint needs the app token", resp.status == 401, str(resp.status))

    await adapter.disconnect()

    subprocess.run(
        ["docker", "exec", "hermeslink-pg", "psql", "-U", "hermeslink", "-d", devhost.db_name(), "-qc",
         f"DELETE FROM messages WHERE node_id = '{NODE}';"
         f"DELETE FROM profiles WHERE node_id = '{NODE}';"
         f"DELETE FROM manifest WHERE node_id = '{NODE}';"
         f"DELETE FROM nodes WHERE node_id = '{NODE}';"],
        check=False, capture_output=True,
    )
    print("cleanup: probe rows removed")

    bad = results.count(False)
    print(f"\n{len(results) - bad}/{len(results)} passed")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
