#!/usr/bin/env python
"""Fan-out must never wait on a slow App link (backpressure gate).

Measured 2026-11-03 11:39: with ``broadcast()`` awaiting each socket, one backgrounded client
pushed the node ingest path from ~40 ms/message to 1–3 s/message and `device_cold_start_long_chat`
seeded 100 rows and landed 9. The invariant this gate pins:

    **client I/O never sits on the node ingest path** — a phone that stops reading can only
    lose its own frames.

Shape of the test (needs `hermeslink-gw.service` up):

  1. subscriber A connects, subscribes, then **never reads** (TCP window fills);
  2. subscriber B connects and reads normally;
  3. the node pushes 200 × 60 KB messages (fenced payload — see PAD for why);
  4. assert B got all 200 and the whole burst — including the gateway's own acks — finished
     within BURST_BUDGET (old code: B starves after the first few frames and the gate times out);
  5. `/api/v1/diagnostics` shows A's queue bounded and its drop counter accounting for what did not fit.

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/app_fanout_backpressure_test.py
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
import devhost
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

REPO = Path(__file__).resolve().parents[2]                    # <repo>
VENV_PY = REPO / ".venv" / "bin" / "python"
# 完整检出只作解释器兜底（同 device_stop_button / device_composer_typing 口径；不写死 /home/<user>）。
SRC_REPO = Path(os.environ.get("HERMESLINK_SRC_REPO") or (Path.home() / "hermes_space" / "hermeslink"))


def _venv_site_packages(repo: Path) -> str:
    """该检出 `.venv` 的 site-packages（aiohttp/asyncpg 的真身）。"""
    for d in sorted((repo / ".venv" / "lib").glob("python3.*/site-packages")):
        return str(d)
    return ""


VENV_SP = _venv_site_packages(REPO) or _venv_site_packages(SRC_REPO)


def _tool_python() -> str:
    """`~/.hermes/tools/python-3.*/bin/python3`（与 run_device_gates.sh 的 GATE_PYTHON 同源）。"""
    import glob as _g
    cands = sorted(_g.glob(str(Path.home() / ".hermes" / "tools" / "python-3.*" / "bin" / "python3")))
    return cands[-1] if cands else ""


def _exec_env() -> dict:
    """re-exec / 探测子进程的环境：关掉 lazy-install（AGENTS.md §6.0）。

    不开 `HERMES_DISABLE_LAZY_INSTALLS=1` 时，tool python 的 `prepare_launch` 会换掉解释器、丢掉 venv
    的 site-packages（`sys._hermes_relaunched = True; runpy.run_path(...)`）→ 仍报
    `ModuleNotFoundError: No module named 'aiohttp'`（M-817 实测 run 20261211-114451-d8df）。
    """
    env = dict(os.environ, HERMES_DISABLE_LAZY_INSTALLS="1")
    if VENV_SP:
        env["PYTHONPATH"] = VENV_SP + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    return env


def _deps_ok(python: str) -> bool:
    """这个解释器（配合 `_exec_env` 的 PYTHONPATH）能否导入门禁需要的第三方？缺任一即需自举。"""
    import subprocess as _sp
    try:
        return _sp.run(
            [python, "-c", "import aiohttp, asyncpg"], capture_output=True, timeout=90,
            env=_exec_env(),
        ).returncode == 0
    except Exception:
        return False


def _bootstrap() -> None:
    """按需 re-exec 到一个能导入 aiohttp/asyncpg 的解释器，无论我们是怎么被拉起来的。

    壳（ops/checks/app_fanout_backpressure_test.sh）取被测树 `.venv`，缺了回退 `command -v python3`；
    lane 工位 / 沙箱没有 `.venv`，回退的系统 python3 缺 aiohttp —— 本体以 `ModuleNotFoundError` 秒败
    （一道形如产品红、实为启动解释器的假红）。候选一律配 `_exec_env()`：`PYTHONPATH` 指向检出 venv 的
    site-packages（第三方真身）、并关掉 lazy-install（否则 `prepare_launch` 把解释器换掉、仍报
    `No module named 'aiohttp'`）。同类/同修：device_stop_button（M-817）、device_composer_typing（M-813）。
    """
    if _deps_ok(sys.executable):
        return
    if os.environ.get("HERMESLINK_FANOUT_BOOTSTRAPPED") == "1":
        return  # 已经 re-exec 过一次 —— 绝不循环
    me = os.path.abspath(sys.executable)
    cands = [VENV_PY, SRC_REPO / ".venv" / "bin" / "python"]
    _tool = _tool_python()
    if _tool:
        cands.append(Path(_tool))
    for cand in cands:
        if not cand.exists() or os.path.abspath(str(cand)) == me:
            continue
        if not _deps_ok(str(cand)):
            continue
        env = _exec_env()
        env["HERMESLINK_FANOUT_BOOTSTRAPPED"] = "1"
        sys.stderr.write(f"app_fanout_backpressure_test: {sys.executable} lacks aiohttp/asyncpg — "
                         f"re-exec under {cand} (PYTHONPATH={VENV_SP or '<none>'})\n")
        sys.stderr.flush()
        os.execve(str(cand), [str(cand), "-u", str(Path(__file__).resolve()), *sys.argv[1:]], env)


_bootstrap()

import aiohttp  # noqa: E402

from hermeslink_gateway.app import AppClient, PROTOCOL_VERSION  # noqa: E402
import devhost  # noqa: E402

ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
BASE = os.environ.get("HERMESLINK_GW_BASE", "http://127.0.0.1:9890")
BASE_WS = BASE.replace("http://", "ws://").replace("https://", "wss://")

BURST = int(os.environ.get("HERMESLINK_FANOUT_BURST", "200"))
# 200 × 60 KB ≈ 12 MB. Anything smaller fits in loopback socket buffers — this kernel allows
# ~6.3 MB rmem + ~4.2 MB wmem per connection (measured with sysctl), and a 12 KB × 200 burst
# (2.4 MB) was absorbed whole: the "stalled" client never stalled and the gate was green on the
# old awaiting broadcast too (measured 18:04, 4/5 with [5] red). Size the burst above the buffers.
#
# M-590 (2026-11-30): the payload must not itself be expensive to *process*. A single unbroken
# 60 KB run of "x" lands on the node-outbound normalizer's long-line hard-wrap path
# (M-440, gw/hermeslink_gateway/message_format.py): measured ~385 ms event-loop CPU per frame
# (+ ~37 ms for the M-429 block tree) ⇒ ~78 s for the burst, over BURST_BUDGET before fan-out even
# enters the picture. [2]/[3] then fail for a reason unrelated to a stalled reader (reproduced:
# 59/200 acked, elapsed=30.04s). So the payload is a fenced code block — the normalizer's own
# protected-content path, ~0.3 ms (+~0.1 ms blocks) — which keeps A's socket overflowing (>12 MB)
# while the gate measures the ingest path's **fan-out**, the invariant it is named for.
PAD = 60 * 1024
BURST_BUDGET = float(os.environ.get("HERMESLINK_FANOUT_BUDGET", "30"))

results: list[bool] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f" — {detail}" if detail else ""))


def env() -> dict:
    data = {}
    for line in ENV_FILE.read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            k, _, v = line.partition("=")
            data[k.strip()] = v.strip()
    return data


async def main() -> int:
    cfg = env()
    app_token = cfg["HERMESLINK_APP_TOKEN"]
    run = str(int(time.time()))
    node_id = f"fanout-node-{run}"
    node_token = devhost.node_credential(node_id)
    profile = f"fanout-{run}"
    # Fenced block: same bytes, but the normalizer's protected-content path (see PAD comment).
    pad = "```\n" + ("x" * (PAD - 8)) + "\n```"

    got: dict[int, str] = {}
    acks: list[int] = []
    a = b = None
    tasks: list[asyncio.Task] = []

    async with aiohttp.ClientSession() as session:
        headers = {"Authorization": f"Bearer {app_token}"}

        # A: subscribes and then deliberately never iterates its socket.
        a = await session.ws_connect(f"{BASE_WS}/app", headers=headers, heartbeat=None)
        await a.send_str(json.dumps({"op": "hello", "since_seq": 0,
                                     "profiles": [{"node": node_id, "profile": profile}]}))
        # Wait for its handshake without consuming the stream: peek the first frame only, which
        # is `auth`-free (token path) and arrives as hello.ack. One `receive` is not "reading":
        # the remaining 200 frames still hit a full window.
        first = await asyncio.wait_for(a.receive(), timeout=10)
        # Stop reading for real: aiohttp would otherwise keep draining the socket into its own
        # buffer, and the kernel would keep growing the window. This is the "backgrounded phone
        # that is not consuming" case, made deterministic instead of hoped-for.
        transport = a._response.connection.transport      # aiohttp 3.14: Connection.transport
        transport.pause_reading()
        check("[1] slow subscriber reached hello.ack",
              first.type == aiohttp.WSMsgType.TEXT and json.loads(first.data).get("op") == "hello.ack",
              f"type={first.type.name}")

        # B: a healthy subscriber; every frame it sees is recorded.
        b = await session.ws_connect(f"{BASE_WS}/app", headers=headers, heartbeat=None)
        await b.send_str(json.dumps({"op": "hello", "since_seq": 0,
                                     "profiles": [{"node": node_id, "profile": profile}]}))

        async def read_b() -> None:
            async for msg in b:
                if msg.type != aiohttp.WSMsgType.TEXT:
                    continue
                frame = json.loads(msg.data)
                if frame.get("op") == "message" and frame.get("seq"):
                    got[int(frame["seq"])] = frame.get("text") or ""

        tasks.append(asyncio.create_task(read_b()))
        await asyncio.sleep(0.5)   # both subscriptions live before the burst

        node = await session.ws_connect(f"{BASE_WS}/node",
                                        headers={"Authorization": f"Bearer {node_token}"},
                                        heartbeat=None)
        await node.send_str(json.dumps({"op": "hello", "protocol": PROTOCOL_VERSION,
                                        "node": node_id, "profiles": [profile], "since_seq": 0}))

        async def read_node() -> None:
            async for msg in node:
                if msg.type != aiohttp.WSMsgType.TEXT:
                    continue
                frame = json.loads(msg.data)
                if frame.get("op") == "ack" and frame.get("seq"):
                    acks.append(int(frame["seq"]))

        tasks.append(asyncio.create_task(read_node()))

        started = time.monotonic()
        for i in range(BURST):
            await node.send_str(json.dumps({
                "op": "message", "target": {"profile": profile},
                "text": f"fanout-{i:04d}\n{pad}",
            }))

        # The gateway acks each row after it is stored and fanned out: `BURST` acks means the
        # ingest path processed the whole burst. Under the old awaiting broadcast this stalls
        # once A's window fills.
        try:
            deadline = started + BURST_BUDGET
            while len(acks) < BURST and time.monotonic() < deadline:
                await asyncio.sleep(0.05)
            ingest = time.monotonic() - started
        except Exception:                                     # pragma: no cover - safety net
            ingest = time.monotonic() - started

        check(f"[2] node ingest stayed fast with a stalled subscriber "
              f"({len(acks)}/{BURST} rows acked, one frame is {PAD // 1024} KB)",
              len(acks) >= BURST and ingest <= BURST_BUDGET,
              f"elapsed={ingest:.2f}s budget={BURST_BUDGET}s")

        # Every row must also reach the healthy subscriber — ingest time alone would pass if the
        # gateway stored rows and quietly forgot to fan them out.
        deadline2 = time.monotonic() + 10
        while len(got) < BURST and time.monotonic() < deadline2:
            await asyncio.sleep(0.05)
        check("[3] healthy subscriber received every row",
              len(got) == BURST, f"{len(got)}/{BURST} message frames")

        # /healthz has to name the slow link, otherwise "phone misses frames" is invisible again.
        # The per-link fan-out counters live in /api/v1/diagnostics (the authenticated report the
        # app's own diagnostics page reads), not in the /healthz liveness probe.
        async with session.get(f"{BASE}/api/v1/diagnostics", headers=headers,
                               timeout=aiohttp.ClientTimeout(total=10)) as r:
            health = await r.json()
        # `.get` everywhere: on the old gateway these keys do not exist, and a KeyError here
        # crashed the gate after [2]/[3] had already gone red (measured 18:05 in the A/B run).
        clients = health.get("clients", [])
        slow = [c for c in clients if c.get("queue")]
        bounded = all(0 <= c.get("queue", -1) <= AppClient.QUEUE_MAX for c in clients)
        counted = all(c.get("dropped", -1) >= 0 for c in clients)
        check("[4] /api/v1/diagnostics exposes per-link queue + dropped, queue stays bounded",
              bounded and counted,
              f"clients={[(c.get('id'), c.get('queue'), c.get('dropped')) for c in clients]}")
        check("[5] the stalled link is visible (pending>0 while it refuses to read)",
              bool(slow), f"stalled={[c.get('id') for c in slow]}")

        await node.close()

    for t in tasks:
        t.cancel()
    for ws in (a, b):
        if ws is not None:
            try:
                await ws.close()
            except Exception:                                  # noqa: BLE001 - closing, best effort
                pass

    passed = sum(results)
    print(f"\n{passed}/{len(results)} passed")
    if passed != len(results):
        print("❌ FAN-OUT BACKPRESSURE FAILURES ABOVE")
        return 1
    print("✅ FAN-OUT OK — a stalled App link cannot slow the node ingest path")
    return 0


if __name__ == "__main__":
    try:
        code = asyncio.run(main())
    except Exception as exc:                                  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("gate crashed", False, f"{type(exc).__name__}: {exc}")
        code = 1
    finally:
        subprocess.run(
            ["docker", "exec", "hermeslink-pg", "psql", "-U", "hermeslink", "-d", devhost.db_name(), "-qc",
             "DELETE FROM messages WHERE node_id LIKE 'fanout-node-%';"
             "DELETE FROM profiles WHERE node_id LIKE 'fanout-node-%';"
             "DELETE FROM audit WHERE node_id LIKE 'fanout-node-%';"
             "DELETE FROM nodes WHERE node_id LIKE 'fanout-node-%';"],
            check=False, capture_output=True,
        )
    sys.exit(code)
