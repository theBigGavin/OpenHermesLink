#!/usr/bin/env python
"""End-to-end test: real gateway + real plugin adapter + real Postgres.

No fake gateway and no fake Hermes plumbing: the adapter under test is the shipped one,
the gateway is the one that serves gateway.example.com, and the store is hermeslink-pg.

    cd ~/.hermes/hermes-agent && ./venv/bin/python \
        ~/hermes_space/hermeslink/gw/tests/e2e_test.py

The only stand-in is the runner-level message handler: since the real Hermes gateway has
not been restarted with the plugin enabled yet, the handler that would be GatewayRunner's
is replaced here. Everything below it (handle_message, session key, send(), protocol,
store) is production code.

Tokens are read from ~/.hermes/hermeslink-gw-staging.env and never printed.

Run it as:
    cd ~/hermes_space/hermeslink/gw/tests
    HERMES_DISABLE_LAZY_INSTALLS=1 ~/hermes_space/hermeslink/.venv/bin/python <this file>

The env var is not optional: importing hermes_cli from a script outside the repo makes
hermes_bootstrap.prepare_launch re-exec into the store interpreter, which has none of this
project's venv packages (ruamel/aiohttp), so the import dies with a ModuleNotFoundError that looks
like a dependency gap in the install but is only a launcher decision.
"""

import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
# The tree under test: whatever worktree this file lives in. Importing the *tree's* plugin rather
# than a hardcoded main-repo checkout means a lane worktree exercises its own adapter + gateway.
REPO = HERE.parent.parent
VENV_PY = REPO / ".venv" / "bin" / "python"
HERMES = "/home/user/.hermes/hermes-agent"
# Complete checkout used only as an interpreter fallback (see _bootstrap).
SRC_REPO = Path("/home/user/hermes_space/hermeslink")


def _deps_ok(python: str) -> bool:
    """Can *this* interpreter import everything the gate's import chain needs?

    Probe the full third-party set the chain actually imports, not just aiohttp: the adapter pulls
    `gateway.config` (adapter.py:64) → `hermes_cli.config` → `hermes_yaml` → `ruamel.yaml`, and a
    lane worktree's minimal `.venv` lacks `ruamel` — same class as plugin_send_video_test.py.
    """
    try:
        return subprocess.run(
            [python, "-c", "import aiohttp, asyncpg, ruamel.yaml"],
            capture_output=True, timeout=90,
        ).returncode == 0
    except Exception:
        return False


def _bootstrap() -> None:
    """Re-exec under an interpreter that can import the whole chain, however we were launched.

    The ops check shell `ops/checks/e2e_test.sh` always picks the *tree's* `.venv`; a lane worktree's
    is minimal (aiohttp + asyncpg, no `ruamel`), so `from hermeslink.adapter import …` dies at
    ruamel with ModuleNotFoundError (run 20261202-161307-f4d3). The full sweep
    (`run_device_gates.sh`) exports HERMES_DISABLE_LAZY_INSTALLS and uses a complete interpreter, so
    it never saw this — only the standalone check did. Same class/fix as plugin_send_video_test.py
    (run 20261130-044344-e1e8): set the env var and fall back to a venv with the full stack.
    """
    os.environ["HERMES_DISABLE_LAZY_INSTALLS"] = "1"
    if str(HERE) not in sys.path:
        sys.path.insert(0, str(HERE))
    if _deps_ok(sys.executable):
        return
    if os.environ.get("HERMESLINK_E2E_BOOTSTRAPPED") == "1":
        return  # already re-exec'd once — never loop
    # Compare the venv *bin path*, not realpath: both venvs symlink to the same base interpreter,
    # so realpath() collapses them and wrongly skips the fallback (2026-12-02, run 20261202-162038).
    me = os.path.abspath(sys.executable)
    for cand in (VENV_PY, SRC_REPO / ".venv" / "bin" / "python"):
        if not cand.exists() or os.path.abspath(str(cand)) == me:
            continue
        if not _deps_ok(str(cand)):
            continue
        env = dict(os.environ, HERMESLINK_E2E_BOOTSTRAPPED="1")
        env.pop("PYTHONPATH", None)  # an inherited PYTHONPATH is what mis-resolves the agent tree
        sys.stderr.write(f"e2e_test: {sys.executable} lacks aiohttp/asyncpg/ruamel — "
                         f"re-exec under {cand}\n")
        sys.stderr.flush()
        os.execve(str(cand), [str(cand), "-u", str(Path(__file__).resolve()), *sys.argv[1:]], env)


_bootstrap()

sys.path.insert(0, HERMES)
sys.path.insert(0, str(REPO / "plugin"))
if os.environ.get("HERMESLINK_PLUGIN_DIR"):
    sys.path.insert(0, os.environ["HERMESLINK_PLUGIN_DIR"])

import aiohttp

from hermeslink.adapter import HermesLinkAdapter
import devhost

BASE = os.environ.get("HERMESLINK_GW_BASE", "http://127.0.0.1:9890")
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
# Per-run namespace: the store persists forever and drains the backlog into any node that
# reconnects, so a fixed node name would make the SECOND run receive the first run's
# leftovers. Each run gets its own node + profile and deletes its rows at the end.
RUN = os.environ.get("HERMESLINK_E2E_RUN") or str(int(time.time()))
NODE = f"e2e-node-{RUN}"
PROFILE = f"e2e-{RUN}"
MSG1 = f"e2e-{RUN}-1"
MSG2 = f"e2e-{RUN}-2"
# 每个 run 一个游标文件。默认那份是**真实节点**的（进程重启要接着读），测试节点往上写会把真节点的
# 位置推到测试自己的 seq 上，反过来也会被上一个 run 的游标污染（实测 2026-11-04：新 node 继承了
# since_seq=73903，backlog 一条不重放，看起来像网关坏了）。
os.environ.setdefault("HERMESLINK_NODE_STATE", f"/tmp/hermeslink-e2e-{RUN}.state.json")


_NODE_CRED = None


def _node_cred() -> str:
    """一次性节点凭据（共享 node token 在 STRICT=1 下被网关拒绝）。只 mint 一次：
    重复 mint 会轮换同一 node_id 的 secret，先前拿到的 token 立刻失效。"""
    global _NODE_CRED
    if _NODE_CRED is None:
        _NODE_CRED = devhost.node_credential(NODE)
    return _NODE_CRED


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


ENV = env()
APP_HDR = {"Authorization": f"Bearer {ENV['HERMESLINK_APP_TOKEN']}"}


async def api(session, method, path, **kwargs):
    async with session.request(method, BASE + path, headers=APP_HDR, **kwargs) as resp:
        body = await resp.json()
        return resp.status, body


def cleanup() -> None:
    """Delete this run's rows so repeated runs stay independent (dev DB hygiene)."""
    if os.environ.get("HERMESLINK_E2E_KEEP"):
        return
    # 库名从被测网关的 env 推导，不写死。写死 `-d hermeslink` 的那一版在门禁改指 staging 之后
    # 仍然删生产库、把测试行留在了 staging（2026-11-04 复核：staging 里躺着 7 个 e2e-node-*）。
    db_name = (ENV.get("HERMESLINK_DB_URL") or "").rsplit("/", 1)[-1].split("?")[0] or "hermeslink"
    sql = (
        f"DELETE FROM messages WHERE node_id = '{NODE}';"
        f"DELETE FROM profiles WHERE node_id = '{NODE}';"
        f"DELETE FROM manifest WHERE node_id = '{NODE}';"
        f"DELETE FROM nodes WHERE node_id = '{NODE}';"
    )
    subprocess.run(
        ["docker", "exec", "hermeslink-pg", "psql", "-U", "hermeslink", "-d", db_name, "-qc", sql],
        check=False, capture_output=True,
    )
    run_state = Path(os.environ.get("HERMESLINK_NODE_STATE", ""))
    if run_state.parent == Path("/tmp") and run_state.is_file():
        run_state.unlink(missing_ok=True)


async def main() -> int:
    seen = []

    async def runner_like_handler(event):
        """Stands in for GatewayRunner._handle_message."""
        seen.append(event.text)
        # A streamed partial plus the final reply, i.e. what the base class does for a
        # normal agent turn.
        await adapter.send_streaming_update(
            chat_id=event.source.chat_id, content="thinking…", is_final=False,
            metadata={"profile": event.source.chat_id},
        )
        return f"echo: {event.text}"

    adapter = HermesLinkAdapter(FakeConfig({
        "server": BASE.replace("http://", "ws://"),
        "token": _node_cred(),
        "node": NODE,
        "profiles": [PROFILE],
        "reconnect_backoff": "0.5",
    }))
    adapter.set_message_handler(runner_like_handler)

    async with aiohttp.ClientSession() as session:
        # --- step 1: node links up -----------------------------------------
        assert await adapter.connect(), "adapter failed to connect to the gateway"
        await asyncio.sleep(0.8)
        status, health = await api(session, "GET", "/api/v1/diagnostics")
        assert status == 200 and health["ok"], health
        assert NODE in health["nodes_online"], health
        print(f"[1] node linked: online={health['nodes_online']} profiles={adapter._profiles} ✅")

        # --- step 2: app message -> gateway -> plugin -----------------------
        status, sent = await api(session, "POST", "/api/v1/send", json={
            "node": NODE, "profile": PROFILE, "text": "e2e ping one", "msg_id": MSG1,
        })
        assert status == 200, (status, sent)
        assert sent["delivered"] is True, sent
        await asyncio.sleep(1.2)
        assert seen == ["e2e ping one"], seen
        print(f"[2] app -> gw -> plugin delivered: {sent} ✅")

        # --- step 3: reply -> gateway -> store ------------------------------
        # The base class sends the handler's return value asynchronously, so the stored reply row
        # can land a beat after the inbound frame (measured ~2s: app row 08:25:31.743 → reply row
        # 08:25:33.723, run 20261202-162528). Reading once at a fixed 1.2s offset was a race that
        # intermittently found only the app row (e2e_test FAIL, sweep 20261202-150122) — poll for
        # the reply instead of guessing the delay. The assertion is unchanged: a node message row
        # with the expected text/reply_to must exist.
        reply = None
        rows = []
        deadline = time.time() + 20
        while True:
            status, history = await api(session, "GET", f"/api/v1/messages?profile={PROFILE}&node={NODE}")
            assert status == 200, (status, history)
            rows = history["messages"]
            assert [r["direction"] for r in rows].count("app") == 1, rows
            msgs = [r for r in rows if r["direction"] == "node" and r["kind"] == "message"]
            if msgs:
                reply = msgs[-1]
                break
            if time.time() >= deadline:
                break
            await asyncio.sleep(1.0)
        assert reply is not None, f"reply not stored within 20s: rows={rows}"
        assert reply["text"] == "echo: e2e ping one", reply
        assert reply["reply_to"] == MSG1, reply
        node_rows = [r for r in rows if r["direction"] == "node"]
        print(f"[3] reply stored: seq={reply['seq']} text={reply['text']!r} "
              f"reply_to={reply['reply_to']!r} (stream rows: {len(node_rows) - 1}) ✅")

        # --- step 3b: contact list (the app's chat rows) ---------------------
        status, contacts = await api(session, "GET", "/api/v1/contacts")
        assert status == 200, (status, contacts)
        mine = [c for c in contacts["contacts"]
                if c["node_id"] == NODE and c["profile"] == PROFILE]
        assert mine, contacts
        assert mine[0]["online"] is True, mine
        assert mine[0]["preview"].startswith("echo:"), mine
        print(f"[3b] contact row: {mine[0]['node_id']}/{mine[0]['profile']} "
              f"online={mine[0]['online']} last_seq={mine[0]['last_seq']} ✅")

        # --- step 4: idempotent resend --------------------------------------
        status, again = await api(session, "POST", "/api/v1/send", json={
            "node": NODE, "profile": PROFILE, "text": "e2e ping one", "msg_id": MSG1,
        })
        assert status == 200 and again["duplicate"] is True, again
        await asyncio.sleep(0.4)
        assert seen == ["e2e ping one"], f"duplicate was re-delivered: {seen}"
        print(f"[4] duplicate msg_id not re-delivered, same seq={again['seq']} ✅")

        # --- step 5: manifest round trip ------------------------------------
        assert await adapter.upsert_manifest([
            {"slug": "stockscan", "title": "Stock Scan", "url": "https://ss.example.com"}
        ])
        await asyncio.sleep(0.5)
        status, apps = await api(session, "GET", "/api/v1/manifest")
        assert any(a["slug"] == "stockscan" for a in apps["apps"]), apps
        print(f"[5] manifest published: {[a['slug'] for a in apps['apps']]} ✅")

        # --- step 6: offline backlog drain ----------------------------------
        cursor_before = adapter._since_seq
        await adapter.disconnect()
        await asyncio.sleep(0.6)
        # /healthz answers liveness only since 2026-10-28 (ok/protocol/db): the client inventory
        # moved behind an app identity to /api/v1/diagnostics, after the anonymous endpoint was
        # found to hand out every node and profile name to the public internet. Reading
        # health["nodes_online"] here raised KeyError and the gate reported it as a test crash.
        status, health = await api(session, "GET", "/api/v1/diagnostics")
        assert status == 200, (status, health)
        assert NODE not in health["nodes_online"], health
        # The app always knows which contact it is writing to, so it names the node; that
        # also keeps the gateway from guessing when several nodes are known.
        status, queued = await api(session, "POST", "/api/v1/send", json={
            "node": NODE, "profile": PROFILE, "text": "queued while offline", "msg_id": MSG2,
        })
        assert status == 200, (status, queued)
        assert queued["delivered"] is False and queued["queued"] is True, queued
        print(f"[6a] node offline -> message stored but not pushed: seq={queued['seq']} "
              f"delivered={queued['delivered']} ✅")

        # Reconnect from the old cursor: the gateway must replay what was stored meanwhile.
        adapter3 = HermesLinkAdapter(FakeConfig({
            "server": BASE.replace("http://", "ws://"),
            "token": _node_cred(),
            "node": NODE, "profiles": [PROFILE], "reconnect_backoff": "0.5",
            "since_seq": cursor_before,
        }))
        adapter3.set_message_handler(runner_like_handler)
        assert await adapter3.connect()
        await asyncio.sleep(1.5)
        replayed = [t for t in seen if "queued while offline" in t]
        assert replayed, f"backlog was not replayed; seen={seen}"
        print(f"[6b] backlog replay: cursor={cursor_before} -> node received {replayed!r} ✅")
        await adapter3.disconnect()

    print(f"\n✅ E2E PASSED — app -> gateway -> plugin -> reply -> store, on the real stack")
    print(f"   run={RUN} node={NODE} profile={PROFILE}")
    return 0


if __name__ == "__main__":
    try:
        code = asyncio.run(main())
    finally:
        cleanup()
    sys.exit(code)
