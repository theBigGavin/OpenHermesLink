#!/usr/bin/env python
"""`send_document` reconciles a lost ack instead of failing (story #45/#48).

The gateway stores a node message and fans it out, then writes its ack onto a socket a reconnect
is about to supersede — the plugin's ack future never resolves even though the row is live. Before
this fix `send_document` returned ``delivery unconfirmed (no ack)`` and the agent re-sent the same
picture. Now the timeout triggers a read-only reconcile against ``/api/v1/node/messages/lookup``
(using the node's own credential), and a hit means ``success=True`` with the stored seq.

    cd ~/.hermes/hermes-agent && ./venv/bin/python \\
        ~/hermes_space/hermeslink/gw/tests/plugin_ack_reconcile_test.py

Run it as:
    cd ~/hermes_space/hermeslink/gw/tests
    HERMES_DISABLE_LAZY_INSTALLS=1 <hermes venv python> plugin_ack_reconcile_test.py

The env var is not optional (same reason as plugin_send_document_test.py): importing hermes_cli
from a script outside the repo makes hermes_bootstrap.prepare_launch re-exec into the store
interpreter, which lacks this project's packages.
"""

import asyncio
import os
import sys
import time
from pathlib import Path

HERMES = "/home/user/.hermes/hermes-agent"
sys.path.insert(0, HERMES)
sys.path.insert(0, "/home/user/hermes_space/hermeslink/plugin")
if os.environ.get("HERMESLINK_PLUGIN_DIR"):
    sys.path.insert(0, os.environ["HERMESLINK_PLUGIN_DIR"])

import aiohttp  # noqa: E402

from hermeslink.adapter import HermesLinkAdapter, ACK_TIMEOUT_S  # noqa: E402
import devhost

BASE = os.environ.get("HERMESLINK_GW_BASE", "http://127.0.0.1:9890")
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
RUN = str(int(time.time()))
NODE = f"reconcile-node-{RUN}"
PROFILE = f"reconcile-{RUN}"

results = []


def _node_cred() -> str:
    """One-shot per-node credential, cached: re-minting rotates the secret and kills the first."""
    global __NODE_CRED
    try:
        return __NODE_CRED
    except NameError:
        pass
    __NODE_CRED = devhost.node_credential(NODE)
    return __NODE_CRED


def check(label, ok, detail=""):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f" — {detail}" if detail else ""))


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
    app_hdr = {"Authorization": f"Bearer {cfg['HERMESLINK_APP_TOKEN']}"}

    payload = (b"%PDF-1.4\n% hermeslink reconcile probe " + RUN.encode() + b"\n")
    path = Path(f"/tmp/hermeslink-reconcile-{RUN}.pdf")
    path.write_bytes(payload)

    adapter = HermesLinkAdapter(
        FakeConfig({
            "server": BASE.replace("http://", "ws://"),
            "token": _node_cred(),
            "node": NODE,
            "profiles": [PROFILE],
            "reconnect_backoff": "0.5",
        })
    )
    media_id = ""
    async with aiohttp.ClientSession() as session:
        assert await adapter.connect(), "adapter failed to connect"
        await asyncio.sleep(0.8)

        # Swallow the ack: write the frame for real (the gateway stores it and acks), but return
        # None so send_document sees a timeout — exactly the supersede race. It must then
        # reconcile read-only, not re-send.
        async def send_without_ack(payload_frame):
            await adapter._send_frame(payload_frame)
            await asyncio.sleep(1.0)  # let the gateway store + fan out before we "time out"
            return None

        original = adapter._send_frame_await_ack
        adapter._send_frame_await_ack = send_without_ack
        try:
            result = await adapter.send_document(
                PROFILE, str(path), caption="reconcile probe", metadata={"profile": PROFILE}
            )
        finally:
            adapter._send_frame_await_ack = original

        check("send_document reports success despite the lost ack",
              result.success, str(result.error or ""))

        # The row must actually be stored, and the reconciled seq must equal that row's seq.
        await asyncio.sleep(0.6)
        async with session.get(f"{BASE}/api/v1/messages",
                               params={"profile": PROFILE, "node": NODE},
                               headers=app_hdr) as resp:
            body = await resp.json()
        row = next((r for r in body.get("messages", []) if (r.get("attachments") or [])), None)
        check("the message was stored with its attachment", row is not None)
        stored_seq = (row or {}).get("seq")
        reconciled_seq = getattr(result, "seq", None)
        check("reconciled seq equals the stored row's seq",
              bool(stored_seq) and reconciled_seq == stored_seq,
              f"reconciled={reconciled_seq} stored={stored_seq}")
        if row:
            media_id = str(((row.get("attachments") or [{}])[0] or {}).get("media_id") or "")

        await adapter.disconnect()

    # Cleanup: rows + the uploaded media, so the owner's chat surface stays clean.
    time.sleep(0.8)
    import subprocess

    subprocess.run(
        ["docker", "exec", "hermeslink-pg", "psql", "-U", "hermeslink", "-d", devhost.db_name(),
         "-qc",
         f"DELETE FROM messages WHERE node_id = '{NODE}';"
         f"DELETE FROM profiles WHERE node_id = '{NODE}';"
         f"DELETE FROM nodes WHERE node_id = '{NODE}';"
         f"DELETE FROM media_hashes WHERE media_id = '{media_id}';"],
        check=False, capture_output=True,
    )
    if media_id:
        media_dir = devhost.media_dir()
        for suffix in ("", ".pdf", ".name"):
            (media_dir / f"{media_id}{suffix}").unlink(missing_ok=True)
    path.unlink(missing_ok=True)
    print("cleanup: probe rows, media and temp file removed")

    ok = all(results)
    print("\n", "✅ PLUGIN ACK RECONCILE OK" if ok else "❌ FAILURES ABOVE")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
