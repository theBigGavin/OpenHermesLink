#!/usr/bin/env python
"""`send_document` really delivers a file (report §9-3, outbound half).

The plugin used to inherit the base class's `send_document`, which logs
"native file send unavailable" and sends prose instead — so a report the agent wrote could only
reach the phone as a path. This test uses the shipped adapter against the live gateway:

    cd ~/.hermes/hermes-agent && ./venv/bin/python \\
        ~/hermes_space/hermeslink/gw/tests/plugin_send_document_test.py

It asserts the whole chain: upload with the node token → message frame with `attachments` →
stored row carrying name/mime/size → the bytes are downloadable from /m/<id>.

Run it as (the interpreter is chosen for you — the script sets HERMES_DISABLE_LAZY_INSTALLS and
re-execs itself under the first venv that can import the whole chain, `aiohttp` + `asyncpg` + the
gateway's `ruamel.yaml`; a lane worktree's minimal `.venv` is rescued by the main repo's complete one):
    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/plugin_send_document_test.py

The env var is not optional: importing hermes_cli from a script outside the repo makes
hermes_bootstrap.prepare_launch re-exec into the store interpreter, which has none of this
project's venv packages (ruamel/aiohttp), so the import dies with a ModuleNotFoundError that looks
like a dependency gap in the install but is only a launcher decision.
"""

import asyncio
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
# The tree under test: whatever worktree this file lives in. Importing the *tree's* plugin rather
# than a hardcoded main-repo checkout means a lane worktree exercises its own adapter + gateway
# (running from a lane worktree used to import `/home/user/hermes_space/hermeslink/plugin`, i.e.
# the unmodified main repo). Same 口径 as e2e_test.py / plugin_send_video_test.py.
REPO = HERE.parent.parent
VENV_PY = REPO / ".venv" / "bin" / "python"
HERMES = "/home/user/.hermes/hermes-agent"
# Complete checkout used only as an interpreter fallback (see _bootstrap).
SRC_REPO = Path("/home/user/hermes_space/hermeslink")


def _deps_ok(python: str) -> bool:
    """Can *this* interpreter import everything the gate's import chain needs?

    Probe the full third-party set the chain actually imports, not just aiohttp: the adapter pulls
    `gateway.config` → `hermes_cli.config` → `hermes_yaml` → `ruamel.yaml`, and a lane worktree's
    minimal `.venv` lacks `ruamel` — same class as plugin_send_video_test.py / e2e_test.py.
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

    The ops check shell `ops/checks/plugin_send_document_test.sh` always picks the *tree's* `.venv`;
    a lane worktree's is minimal (aiohttp + asyncpg, no `ruamel`), so `from hermeslink.adapter import …`
    dies at ruamel with ModuleNotFoundError (run 20261202-172219-54b7). Same class/fix as
    plugin_send_video_test.py / e2e_test.py: set the env var and fall back to a venv with the full
    stack. The full sweep (`run_device_gates.sh`) exports HERMES_DISABLE_LAZY_INSTALLS and uses a
    complete interpreter, so it never saw this — only the standalone check did.
    """
    os.environ["HERMES_DISABLE_LAZY_INSTALLS"] = "1"
    if str(HERE) not in sys.path:
        sys.path.insert(0, str(HERE))
    if _deps_ok(sys.executable):
        return
    if os.environ.get("HERMESLINK_DOC_TEST_BOOTSTRAPPED") == "1":
        return  # already re-exec'd once — never loop
    # Compare the venv *bin path*, not realpath: both venvs symlink to the same base interpreter,
    # so realpath() collapses them and wrongly skips the fallback (see e2e_test.py 2026-12-02).
    me = os.path.abspath(sys.executable)
    for cand in (VENV_PY, SRC_REPO / ".venv" / "bin" / "python"):
        if not cand.exists() or os.path.abspath(str(cand)) == me:
            continue
        if not _deps_ok(str(cand)):
            continue
        env = dict(os.environ, HERMESLINK_DOC_TEST_BOOTSTRAPPED="1")
        env.pop("PYTHONPATH", None)  # an inherited PYTHONPATH is what mis-resolves the agent tree
        sys.stderr.write(f"plugin_send_document_test: {sys.executable} lacks "
                         f"aiohttp/asyncpg/ruamel — re-exec under {cand}\n")
        sys.stderr.flush()
        os.execve(str(cand), [str(cand), "-u", str(Path(__file__).resolve()), *sys.argv[1:]], env)


_bootstrap()

sys.path.insert(0, HERMES)
sys.path.insert(0, str(REPO / "plugin"))
if os.environ.get("HERMESLINK_PLUGIN_DIR"):
    sys.path.insert(0, os.environ["HERMESLINK_PLUGIN_DIR"])

import aiohttp  # noqa: E402

from hermeslink.adapter import HermesLinkAdapter  # noqa: E402
import devhost

BASE = os.environ.get("HERMESLINK_GW_BASE", "http://127.0.0.1:9890")
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
RUN = str(int(time.time()))
NODE = f"doc-node-{RUN}"
PROFILE = f"doc-{RUN}"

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

    payload = (b"%PDF-1.4\n% hermeslink send_document probe " + RUN.encode() + b"\n")
    path = Path(f"/tmp/hermeslink-probe-{RUN}.pdf")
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
    async with aiohttp.ClientSession() as session:
        assert await adapter.connect(), "adapter failed to connect"
        await asyncio.sleep(0.8)

        result = await adapter.send_document(
            PROFILE, str(path), caption="这是 agent 生成的文件", metadata={"profile": PROFILE}
        )
        check("send_document reports success", result.success, str(result.error or ""))
        await asyncio.sleep(0.8)

        async with session.get(f"{BASE}/api/v1/messages", params={"profile": PROFILE, "node": NODE},
                               headers=app_hdr) as resp:
            body = await resp.json()
        row = next((r for r in body.get("messages", []) if (r.get("attachments") or [])), None)
        check("the message was stored with an attachment", row is not None)
        att = (row or {}).get("attachments", [{}])[0] if row else {}
        check("filename survives the round trip", att.get("name") == path.name, str(att.get("name")))
        check("mime is the file's real type", att.get("mime") == "application/pdf", str(att.get("mime")))
        check("size matches the bytes sent", att.get("size") == len(payload), str(att.get("size")))
        check("caption travels as the text", (row or {}).get("text") == "这是 agent 生成的文件",
              str((row or {}).get("text")))

        uri = str(att.get("uri") or "")
        got = b""
        if uri:
            async with session.get(uri) as resp:
                got = await resp.read()
        check("the file downloads byte-for-byte from /m/", got == payload,
              f"{len(got)} bytes vs {len(payload)}")

        await adapter.disconnect()

    # Cleanup: rows + the uploaded media, so the owner's chat surface stays clean. The short
    # sleep matters: a frame still in flight makes the gateway ensure_profile() the node we are
    # deleting, and the contact then shows up in the App's chat list again.
    import subprocess
    import time as _time

    _time.sleep(0.8)

    subprocess.run(
        ["docker", "exec", "hermeslink-pg", "psql", "-U", "hermeslink", "-d", devhost.db_name(), "-qc",
         f"DELETE FROM messages WHERE node_id = '{NODE}';"
         f"DELETE FROM profiles WHERE node_id = '{NODE}';"
         f"DELETE FROM nodes WHERE node_id = '{NODE}';"
         f"DELETE FROM media_hashes WHERE media_id = '{att.get('media_id', '')}';"],
        check=False, capture_output=True,
    )
    media_id = att.get("media_id", "")
    if media_id:
        for suffix in ("", ".pdf", ".name"):
            Path(f"/home/user/hermeslink/media/{media_id}{suffix}").unlink(missing_ok=True)
    path.unlink(missing_ok=True)
    print("cleanup: probe rows, media and temp file removed")

    ok = all(results)
    print("\n", "✅ PLUGIN SEND_DOCUMENT OK" if ok else "❌ FAILURES ABOVE")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
