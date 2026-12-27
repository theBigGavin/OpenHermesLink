#!/usr/bin/env python3
"""Stream frames are ephemeral (§11.12 / §13-④): broadcast, never stored.

The typewriter bubble is rendered from the live frame only. The contract this test pins:

  node op=stream -> app clients get an op=stream frame carrying kind="stream" (the App's parser
  defaults a missing kind to "message" — an unlabelled frame would render as a real bubble on
  every installed build), the cumulative text, the final flag, and the resolved anchor;
  the frame carries NO seq and leaves NO row: REST history and replay batches stay clean, and
  the final op=message frame is the only persisted answer.

    ~/hermes_space/hermeslink/.venv/bin/python ~/hermes_space/hermeslink/gw/tests/stream_broadcast_test.py
"""

import asyncio
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
# The tree under test: whatever worktree this file lives in (same 口径 as pairing_test.py / multinode_isolation_test.py).
REPO = HERE.parent.parent
VENV_PY = REPO / ".venv" / "bin" / "python"
# Complete checkout kept only as an interpreter fallback (see _bootstrap).
SRC_REPO = Path("/home/user/hermes_space/hermeslink")


def _deps_ok(python: str) -> bool:
    """Can *python* import what this gate needs? This is a live WS gate, so it needs aiohttp."""
    try:
        return subprocess.run(
            [python, "-c", "import aiohttp"], capture_output=True, timeout=90,
        ).returncode == 0
    except Exception:
        return False


def _bootstrap() -> None:
    """Re-exec under an interpreter that can import aiohttp, however we were launched.

    `ops/checks/stream_broadcast_test.sh` picks the *tree's* `.venv` and falls back to
    `command -v python3` when it is missing. A lane worktree has no `.venv`, so the fallback python3
    lacks aiohttp and the gate dies with `ModuleNotFoundError` in 0.2s — a red shaped like a product
    failure that is really the launch interpreter (measured: M-833 worktree run 20261203-152635-2bc3
    stream_broadcast_test fails=1 / 0.2s, while the main-repo run was green).
    Same class/fix as pairing_test.py (M-819), e2e_test.py (M-786), multinode_isolation_test.py (M-830).
    """
    if _deps_ok(sys.executable):
        return
    if os.environ.get("HERMESLINK_STREAM_BOOTSTRAPPED") == "1":
        return  # already re-exec'd once — never loop
    # Compare the venv *bin path*, not realpath: both venvs symlink to the same base interpreter,
    # so realpath() collapses them and wrongly skips the fallback.
    me = os.path.abspath(sys.executable)
    for cand in (VENV_PY, SRC_REPO / ".venv" / "bin" / "python"):
        if not cand.exists() or os.path.abspath(str(cand)) == me:
            continue
        if not _deps_ok(str(cand)):
            continue
        env = dict(os.environ, HERMESLINK_STREAM_BOOTSTRAPPED="1")
        env.pop("PYTHONPATH", None)  # an inherited PYTHONPATH is what mis-resolves the tree
        sys.stderr.write(f"stream_broadcast_test: {sys.executable} lacks aiohttp — "
                         f"re-exec under {cand}\n")
        sys.stderr.flush()
        os.execve(str(cand), [str(cand), "-u", str(Path(__file__).resolve()), *sys.argv[1:]], env)


_bootstrap()

import aiohttp  # noqa: E402
import devhost  # noqa: E402

BASE = os.environ.get("HERMESLINK_GW_BASE", "http://127.0.0.1:9890")
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
RUN = str(int(time.time()))
NODE = f"stream-probe-{RUN}"
PROFILE = f"stream-probe-{RUN}"

results = []


def check(label, ok, detail=""):
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}")


def tokens():
    out = {}
    for line in ENV_FILE.read_text().splitlines():
        if "=" in line and line.startswith("HERMESLINK_"):
            k, v = line.split("=", 1)
            out[k] = v.strip()
    return out


async def recv_op(ws, want, timeout=8):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    last = None
    while loop.time() < deadline:
        try:
            msg = await asyncio.wait_for(ws.receive(), max(0.05, deadline - loop.time()))
        except asyncio.TimeoutError:
            break
        frame = json.loads(msg.data)
        last = frame
        if frame.get("op") in want:
            return frame
    raise TimeoutError(f"wanted {want}, last: {str(last)[:140]}")


async def main():
    env = tokens()
    app_tok = env.get("HERMESLINK_APP_TOKEN", "")
    node_tok = devhost.node_credential(NODE)
    if not app_tok or not node_tok:
        print("!! tokens missing")
        return 1

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from hermeslink_gateway.store import Store

    store = Store(env.get("HERMESLINK_DB_URL", ""))
    await store.connect()
    await store.upsert_node(NODE, "test", [PROFILE])

    try:
        async with aiohttp.ClientSession() as session:
            node = await session.ws_connect(
                BASE.replace("http", "ws") + "/node",
                headers={"Authorization": f"Bearer {node_tok}"},
            )
            await node.send_str(json.dumps({
                "op": "hello", "protocol": 1, "node": NODE,
                "profiles": [PROFILE], "since_seq": 0,
            }))
            app = await session.ws_connect(
                BASE.replace("http", "ws") + "/app",
                headers={"Authorization": f"Bearer {app_tok}"},
            )
            await app.send_str(json.dumps({
                "op": "hello", "profiles": [{"node": NODE, "profile": PROFILE}], "since_seq": 0, "client_id": "stream-test",
            }))
            await recv_op(app, {"hello.ack"})

            # One app message, so the anchor has something to point at.
            msg_id = f"stream-q-{RUN}"
            req = urllib.request.Request(
                f"{BASE}/api/v1/send",
                data=json.dumps({"node": NODE, "profile": PROFILE, "text": "question", "msg_id": msg_id}).encode(),
                headers={"Authorization": f"Bearer {app_tok}", "Content-Type": "application/json"},
                method="POST",
            )
            urllib.request.urlopen(req, timeout=15).read()
            await recv_op(app, {"message"})

            await node.send_str(json.dumps({
                "op": "stream", "target": {"profile": PROFILE}, "node": NODE,
                "text": "partial answ", "final": False, "msg_id": "n-streamanswer01",
            }))
            frame = await recv_op(app, {"stream"})
            check("stream frame reaches app clients", frame.get("op") == "stream")
            check("stream frame is labelled kind=stream", frame.get("kind") == "stream",
                  f"kind={frame.get('kind')}")
            check("stream frame carries no seq", "seq" not in frame, str(frame.get("seq")))
            check("stream frame carries the text", frame.get("text") == "partial answ")
            check("stream frame anchors on the unanswered question",
                  frame.get("reply_to") == msg_id, str(frame.get("reply_to")))
            # 客户端拿这个 id 当草稿气泡的 key：正式消息沿用同一 id 才能就地替换（不销毁重建）。
            check("stream frame forwards the answer id", frame.get("msg_id") == "n-streamanswer01",
                  str(frame.get("msg_id")))

            await node.send_str(json.dumps({
                "op": "stream", "target": {"profile": PROFILE}, "node": NODE,
                "text": "partial answer", "final": True, "msg_id": "n-streamanswer01",
            }))
            fin = await recv_op(app, {"stream"})
            check("final stream frame keeps final=true", fin.get("final") is True)
            check("final stream frame keeps the same answer id",
                  fin.get("msg_id") == "n-streamanswer01", str(fin.get("msg_id")))

            # Nothing of the stream was stored: history holds exactly the two real rows.
            rows = await store.history(PROFILE, 0, 50, node_id=NODE)
            kinds = [r["kind"] for r in rows]
            check("no stream rows in history", "stream" not in kinds, str(kinds))
            check("history holds only the question so far", len(rows) == 1, f"{len(rows)} rows")

            # The final answer persists as a message row and nothing else grows.
            await node.send_str(json.dumps({
                "op": "message", "target": {"profile": PROFILE}, "node": NODE,
                "text": "partial answer", "msg_id": f"stream-a-{RUN}",
            }))
            await recv_op(app, {"message"})
            rows = await store.history(PROFILE, 0, 50, node_id=NODE)
            check("exactly two persisted rows after the answer", len(rows) == 2, str(len(rows)))
            check("replay stays stream-free",
                  all(r["kind"] != "stream" for r in rows))

            await app.close()
            await node.close()
    finally:
        async with store.pool.acquire() as conn:
            await conn.execute("DELETE FROM messages WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM profiles WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM nodes WHERE node_id = $1", NODE)
        await store.close()

    bad = results.count(False)
    print(f"\n{len(results) - bad}/{len(results)} passed")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
