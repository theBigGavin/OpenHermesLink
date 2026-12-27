#!/usr/bin/env python3
"""跨节点隔离门禁：两台 node 用同名 profile 时，聊天内容不得互相串台。

这是 v0.4 crosstalk 的客观判据，不是"看界面感觉对"。三个断言：
  1. node A 发的消息只到达订阅 (A, default) 的 App 连接；
  2. typing 帧同理（client 现在按 (node, profile) 显示"正在输入"）；
  3. 已读游标只推进 (A, default)，不影响 (B, default)。

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/multinode_isolation_test.py
"""

import asyncio
import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
# The tree under test: whatever worktree this file lives in (same 口径 as pairing_test.py:26-31).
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

    `ops/checks/multinode_isolation_test.sh` picks the *tree's* `.venv` and falls back to
    `command -v python3` when it is missing. A lane worktree has no `.venv`, so the fallback python3
    lacks aiohttp and the gate dies with `ModuleNotFoundError` in 0.2s — a red shaped like a product
    failure that is really the launch interpreter (measured: run 20261203-145255-d616).
    Same class/fix as pairing_test.py (M-819) and e2e_test.py (M-786).
    """
    if _deps_ok(sys.executable):
        return
    if os.environ.get("HERMESLINK_MULTINODE_BOOTSTRAPPED") == "1":
        return  # already re-exec'd once — never loop
    # Compare the venv *bin path*, not realpath: both venvs symlink to the same base interpreter,
    # so realpath() collapses them and wrongly skips the fallback.
    me = os.path.abspath(sys.executable)
    for cand in (VENV_PY, SRC_REPO / ".venv" / "bin" / "python"):
        if not cand.exists() or os.path.abspath(str(cand)) == me:
            continue
        if not _deps_ok(str(cand)):
            continue
        env = dict(os.environ, HERMESLINK_MULTINODE_BOOTSTRAPPED="1")
        env.pop("PYTHONPATH", None)  # an inherited PYTHONPATH is what mis-resolves the tree
        sys.stderr.write(f"multinode_isolation_test: {sys.executable} lacks aiohttp — "
                         f"re-exec under {cand}\n")
        sys.stderr.flush()
        os.execve(str(cand), [str(cand), "-u", str(Path(__file__).resolve()), *sys.argv[1:]], env)


_bootstrap()

import aiohttp  # noqa: E402
import devhost  # noqa: E402

BASE = "http://127.0.0.1:9890"
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
RUN = uuid.uuid4().hex[:8]
NODE_A = f"iso-a-{RUN}"
NODE_B = f"iso-b-{RUN}"
PROFILE = "default"
TOKENS = {}

results = []


def check(label, ok, detail=""):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def env() -> dict:
    out = {}
    for line in ENV_FILE.read_text().splitlines():
        if "=" in line and line.startswith("HERMESLINK_"):
            k, v = line.split("=", 1)
            out[k] = v.strip()
    return out


async def app_link(session, node):
    ws = await session.ws_connect(f"{BASE}/app", headers={"Authorization": f"Bearer {TOKENS['app']}"})
    await ws.send_str(json.dumps({
        "op": "hello", "protocol": 1,
        "profiles": [{"node": node, "profile": PROFILE}], "since_seq": 0,
    }))
    return ws


async def drain(ws, seconds: float) -> list:
    seen = []
    end = asyncio.get_running_loop().time() + seconds
    while asyncio.get_running_loop().time() < end:
        try:
            msg = await asyncio.wait_for(ws.receive(), timeout=0.4)
        except asyncio.TimeoutError:
            continue
        if msg.type == aiohttp.WSMsgType.TEXT:
            seen.append(json.loads(msg.data))
    return seen


async def main() -> int:
    global TOKENS
    cfg = env()
    # 每个一次性节点各自 mint 一个凭据：共享 node token 在 STRICT=1 下被拒，
    # 而且一个凭据只对一个 node_id 有效。
    TOKENS = {"app": cfg["HERMESLINK_APP_TOKEN"],
              "node": devhost.node_credential(NODE_A),
              "node_b": devhost.node_credential(NODE_B)}

    async with aiohttp.ClientSession() as session:
        ws_a = await app_link(session, NODE_A)
        ws_b = await app_link(session, NODE_B)
        await asyncio.sleep(0.8)
        await drain(ws_a, 0.5)
        await drain(ws_b, 0.5)

        node = await session.ws_connect(f"{BASE}/node",
                                        headers={"Authorization": f"Bearer {TOKENS['node']}"})
        await node.send_str(json.dumps({
            "op": "hello", "protocol": 1, "node": NODE_A,
            "profiles": [PROFILE], "since_seq": 0,
        }))
        await asyncio.sleep(0.6)

        marker = f"isolation-probe-{RUN}"
        await node.send_str(json.dumps({
            "op": "typing", "target": {"profile": PROFILE}, "active": True,
        }))
        await node.send_str(json.dumps({
            "op": "message", "target": {"profile": PROFILE},
            "msg_id": f"iso-{RUN}", "text": marker,
        }))

        got_a = await drain(ws_a, 2.5)
        got_b = await drain(ws_b, 0.6)

        a_texts = [f for f in got_a if f.get("op") == "message" and marker in str(f.get("text"))]
        b_texts = [f for f in got_b if f.get("op") == "message" and marker in str(f.get("text"))]
        check("the message reaches its own node's chat", len(a_texts) == 1,
              f"a={len(a_texts)} b={len(b_texts)}")
        check("the same-named chat on ANOTHER node never sees it", not b_texts,
              f"leaked={len(b_texts)}")

        a_typing = [f for f in got_a if f.get("op") == "typing"]
        b_typing = [f for f in got_b if f.get("op") == "typing"]
        check("typing follows the node too", bool(a_typing) and not b_typing,
              f"a={len(a_typing)} b={len(b_typing)}")

        # Read cursor: report on A, then ask each node's contacts row.
        async with session.post(
            f"{BASE}/api/v1/read",
            headers={"Authorization": f"Bearer {TOKENS['app']}"},
            json={"node": NODE_A, "profile": PROFILE, "seq": 424242},
        ) as resp:
            body = await resp.json()
        check("a read report is accepted for one (node, profile)", body.get("read_seq") == 424242,
              str(body))

        async with session.get(
            f"{BASE}/api/v1/contacts",
            headers={"Authorization": f"Bearer {TOKENS['app']}"},
        ) as resp:
            rows = (await resp.json()).get("contacts", [])
        a_row = next((r for r in rows if r["node_id"] == NODE_A and r["profile"] == PROFILE), None)
        b_row = next((r for r in rows if r["node_id"] == NODE_B and r["profile"] == PROFILE), None)
        check("the cursor lands on its own row only",
              a_row is not None and a_row["read_seq"] == 424242 and (b_row is None or b_row["read_seq"] != 424242),
              f"a={a_row and a_row['read_seq']} b={b_row and b_row['read_seq']}")

        await ws_a.close()
        await ws_b.close()
        await node.close()

        # Cleanup: these probe nodes must not linger in the owner's list.
        try:
            async with session.delete(
                f"{BASE}/api/v1/conversation?node={NODE_A}&profile={PROFILE}",
                headers={"Authorization": f"Bearer {TOKENS['app']}"},
            ) as resp:
                await resp.read()
            async with session.delete(
                f"{BASE}/api/v1/conversation?node={NODE_B}&profile={PROFILE}",
                headers={"Authorization": f"Bearer {TOKENS['app']}"},
            ) as resp:
                await resp.read()
            print("cleanup: probe conversations dropped")
        except Exception as exc:  # noqa: BLE001
            print(f"cleanup failed (non-fatal): {exc}")

    ok = all(results)
    print("\n", "✅ MULTI-NODE ISOLATION OK" if ok else "❌ FAILURES ABOVE")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
