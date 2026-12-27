#!/usr/bin/env python
"""`send_video` really delivers a video (devbox, 2026-11-03).

The plugin implemented `send_document` and `send_image_file` but NOT `send_video`, so the core's
base class answered "native video send unavailable" and the owner saw
`⚠️ Couldn't deliver the video attachment.` on devbox — every product video the agent rendered there
was undeliverable, while images and files worked. The log line that pinned it:

    WARNING gateway.platforms.base: [hermeslink] send_video fallback: native video send unavailable
    for /home/gavin/h3-test/out_hermeslink/r01.mp4

This test uses the shipped adapter against the live gateway and asserts the whole chain:
upload with the node token → message frame with `attachments` → stored row carrying name/mime/size →
the bytes download from /m/<id> unchanged, with mime recorded as `video/mp4`.

P-379 (2026-11-21, devbox) added the second half: the **return verdict**. A healthy ack makes
`send_video` return success even with the bug, which is why this gate stayed green while the
owner saw `⚠️ Couldn't deliver the video attachment.` on a video that WAS in the chat. The false
negative lives in the ack-TIMEOUT branch (ack lost to a reconnect race; the read-only reconcile
then unreadable). The gate now drives that branch for real — write the frame, swallow the ack,
force the reconcile to "unknown" — and asserts both `send_video`'s success and that the row +
bytes really landed. Reverting the adapter's unconfirmed→success fix turns this gate red.

Run it as (the interpreter is chosen for you — the script re-execs itself under the first venv that
can import the whole chain, `aiohttp` + `asyncpg` + the gateway's `ruamel.yaml`; a lane worktree's
minimal `.venv` is rescued by the main repo's complete one):
    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/plugin_send_video_test.py

It imports the tree it lives in (`REPO = HERE/../..`), not a hardcoded checkout, so a lane
worktree run exercises that worktree's plugin + gateway.
"""

import asyncio
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
# The tree under test: whatever worktree this file lives in. The gate must exercise *that* tree,
# not a hardcoded main-repo checkout (running from a lane worktree used to import
# `/home/user/hermes_space/hermeslink/plugin`, i.e. the unmodified main repo).
REPO = HERE.parent.parent
VENV_PY = REPO / ".venv" / "bin" / "python"
HERMES = "/home/user/.hermes/hermes-agent"
# The canonical main-repo checkout. Only used as an interpreter fallback: a lane worktree gets a
# minimal `.venv` (aiohttp + asyncpg, no `ruamel`) while the main repo's `.venv` is complete, so
# a worktree run re-execs into this one to get the full import stack.
SRC_REPO = Path("/home/user/hermes_space/hermeslink")


def _deps_ok(python: str) -> bool:
    """Can *this* interpreter import everything the gate's import chain needs?

    `aiohttp`/`asyncpg` are not the whole story: the adapter imports `gateway.config`
    (adapter.py:64), which pulls the Hermes core's `hermes_cli.config` → `hermes_yaml` →
    `ruamel.yaml`. A lane worktree's minimal `.venv` has the first two but not `ruamel`, so a
    bare `import aiohttp, asyncpg` returned True and the live segment then died at import with
    `ModuleNotFoundError: No module named 'ruamel'` (run 20261130-044344-e1e8). Probe the full
    third-party set the chain actually imports.
    """
    try:
        return subprocess.run(
            [python, "-c", "import aiohttp, asyncpg, ruamel.yaml"],
            capture_output=True, timeout=90,
        ).returncode == 0
    except Exception:
        return False


def _bootstrap() -> None:
    """Start under an interpreter that already has the deps, however we were launched.

    This gate gets launched four ways: `python3 <path>`, `.venv/bin/python <path>`,
    `run_device_gates.sh` (which, because the script matches `hermeslink\\.adapter`, runs it
    under the *tools* python with PYTHONPATH pointing at the repo venv), and the check shell
    `ops/checks/plugin_send_video_test.sh`, which always picks the *tree's* `.venv`. All of them
    must land on an interpreter that can import the whole chain. A lane worktree's `.venv` is
    minimal (aiohttp + asyncpg, no `ruamel`), so the probe below also checks `ruamel.yaml` and
    falls back to the main repo's complete venv (run 20261130-044344-e1e8 died here).

    What breaks them is the test's own import of `hermeslink.adapter`: the adapter imports
    `gateway.run` (adapter.py:811, inside the model-catalogue worker), `gateway.run` does
    `import hermes_bootstrap` (gateway/run.py:8), and hermes_bootstrap then either

      * `os.execv`s this whole script under the PM-managed interpreter with `-I`
        (hermes_bootstrap.py:588-599) — `-I` drops PYTHONPATH, so the restarted script dies at
        `import aiohttp` (reproduced 2026-11-03, rc=1, 6 PASS then traceback), or
      * with lazy installs disabled, `activate_dependencies()` replaces sys.path
        (hermes_bootstrap.py:613) — the repo venv disappears from it, so whatever the gate
        imports next resolves against the agent tree instead. The 08:46:40 sweep recorded the
        asyncpg form of that (`ModuleNotFoundError: asyncpg.protocol.protocol`) right after the
        aiohttp form was fixed by running under the tools python; both are this one breakage.

    Both are harness problems, not product problems: the gate only needs the deps present
    *before* anything rewrites sys.path.
    """
    # Keeps hermes_bootstrap from exec'ing us mid-run. The runner exports this too; the
    # standalone invocations documented in the docstring did not, and that is what made
    # `python3 <path>` red.
    os.environ["HERMES_DISABLE_LAZY_INSTALLS"] = "1"
    # `devhost` lives next to this file. `python <path>` puts that directory on sys.path for us,
    # but a `python -c "…runpy.run_path(…)"` wrapper does not, so pin it.
    if str(HERE) not in sys.path:
        sys.path.insert(0, str(HERE))

    if _deps_ok(sys.executable):
        return
    if os.environ.get("HERMESLINK_VIDEO_TEST_BOOTSTRAPPED") == "1":
        return  # already re-exec'd once — never loop
    # First interpreter with the complete stack wins. The tree's own venv comes first (identical
    # to the main repo's when that is the tree); the main repo's venv is the fallback that rescues
    # a lane worktree whose (missing or minimal) `.venv` cannot import the gateway stack.
    #
    # Compare the venv *bin path*, not realpath: every venv's `bin/python` is a symlink to the
    # same base interpreter, so `realpath()` collapses the tools python and the main-repo venv
    # onto one path and *wrongly skips the fallback* whenever the gate is launched under the
    # tools python (the lane-worktree case, where the check shell's `$WT/.venv` is absent). The
    # live leg then died at `import aiohttp` in ~0.4s and the gate went red (issue #589) — the
    # sibling plugin/e2e gates fixed this the same way (plugin_send_document_test.py:77,
    # stream_broadcast_test.py:56, multinode_isolation_test.py:52, e2e_test.py 2026-12-02).
    me = os.path.abspath(sys.executable)
    for cand in (VENV_PY, SRC_REPO / ".venv" / "bin" / "python"):
        if not cand.exists() or os.path.abspath(str(cand)) == me:
            continue
        if not _deps_ok(str(cand)):
            continue
        env = dict(os.environ, HERMESLINK_VIDEO_TEST_BOOTSTRAPPED="1")
        # Drop an inherited PYTHONPATH: it is what makes asyncpg resolve to the wrong tree.
        env.pop("PYTHONPATH", None)
        sys.stderr.write(f"plugin_send_video_test: {sys.executable} lacks aiohttp/asyncpg/ruamel "
                         f"— re-exec under {cand}\n")
        sys.stderr.flush()
        os.execve(str(cand), [str(cand), "-u", str(Path(__file__).resolve()), *sys.argv[1:]], env)
    # Nothing usable: fall through and let the import error name the missing module.


_bootstrap()

sys.path.insert(0, HERMES)
sys.path.insert(0, str(REPO / "plugin"))
if os.environ.get("HERMESLINK_PLUGIN_DIR"):
    sys.path.insert(0, os.environ["HERMESLINK_PLUGIN_DIR"])

import aiohttp  # noqa: E402
# Pin asyncpg too: `hermeslink_gateway.store` imports it later, i.e. *after* the adapter has
# already pulled in hermes_bootstrap and possibly rewritten sys.path.
import asyncpg  # noqa: E402,F401

from hermeslink.adapter import HermesLinkAdapter  # noqa: E402
import devhost  # noqa: E402

BASE = os.environ.get("HERMESLINK_GW_BASE", "http://127.0.0.1:9890")
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
RUN = str(int(time.time()))
NODE = f"vid-node-{RUN}"
PROFILE = f"vid-{RUN}"

results: list[bool] = []
__NODE_CRED: str = ""


def node_cred() -> str:
    """一次性节点凭据（重复 mint 会轮换 secret，第一次拿到的 token 立刻失效）。"""
    global __NODE_CRED
    if not __NODE_CRED:
        __NODE_CRED = devhost.node_credential(NODE)
    return __NODE_CRED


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


class FakeConfig:
    def __init__(self, extra):
        self.extra = extra


def mp4_bytes() -> bytes:
    """A minimal but structurally real MP4 header: ftyp box + mdat, so sniffing sees video/mp4."""
    ftyp = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom"
    body = b"\x00" * 4096
    mdat = (8 + len(body)).to_bytes(4, "big") + b"mdat" + body
    return ftyp + mdat


async def main() -> int:
    cfg = env()
    app_hdr = {"Authorization": f"Bearer {cfg['HERMESLINK_APP_TOKEN']}"}

    payload = mp4_bytes()
    path = Path(f"/tmp/hermeslink-probe-{RUN}.mp4")
    path.write_bytes(payload)

    # 先把 (node, profile) 注册进网关：没有 profile 行时消息帧会被丢弃/不落库，
    # 测试就会"发送成功但查不到"，看起来像插件的问题。
    sys.path.insert(0, str(REPO / "gw"))
    from hermeslink_gateway.store import Store

    store = Store(cfg["HERMESLINK_DB_URL"])
    await store.connect()
    await store.upsert_node(NODE, "test", [PROFILE])

    adapter = HermesLinkAdapter(
        FakeConfig({
            "server": BASE.replace("http://", "ws://"),
            "token": node_cred(),
            "node": NODE,
            "profiles": [PROFILE],
            "reconnect_backoff": "0.5",
        })
    )
    async with aiohttp.ClientSession() as session:
        assert await adapter.connect(), "adapter failed to connect"
        await asyncio.sleep(0.8)

        result = await adapter.send_video(
            PROFILE, str(path), caption="这是 agent 生成的视频", metadata={"profile": PROFILE}
        )
        check("send_video reports success (not the base-class failure notice)", result.success,
              str(result.error or ""))

        await asyncio.sleep(0.8)
        async with session.get(f"{BASE}/api/v1/messages", params={"profile": PROFILE, "node": NODE},
                               headers=app_hdr) as resp:
            body = await resp.json()
        # 按文件名挑本次那条：/api/v1/messages 在同 profile 下会带回历史行，取"第一条有附件"
        # 会拿到别的运行留下的记录（实测拿到 1793637511 那一轮的 probe.mp4，判据假红）。
        # 用 caption 认领本次那条：媒体按内容 sha256 去重，附件记录会沿用第一次上传时的
        # 文件名（实测后续运行拿到的 name 仍是 1793637511 那一轮的），按文件名挑会认错。
        rows_with_att = [r for r in body.get("messages", []) if (r.get("attachments") or [])]
        row = next((r for r in rows_with_att if r.get("text") == "这是 agent 生成的视频"), None)
        check("the message was stored with an attachment", row is not None)
        att = (row or {}).get("attachments", [{}])[0] if row else {}
        check("the attachment carries a name and a media id",
              bool(att.get("name")) and bool(att.get("media_id")),
              f"{att.get('name')} / {att.get('media_id')}")
        check("mime is video/mp4", str(att.get("mime")).startswith("video/"), str(att.get("mime")))
        check("size matches the bytes sent", att.get("size") == len(payload), str(att.get("size")))
        check("caption travels as the text", (row or {}).get("text") == "这是 agent 生成的视频",
              str((row or {}).get("text")))

        uri = str(att.get("uri") or "")
        got = b""
        if uri:
            async with session.get(uri) as resp:
                got = await resp.read()
        check("the video downloads byte-for-byte from /m/", got == payload,
              f"{len(got)} bytes vs {len(payload)}")

        # --- P-379 · the healthy ack above is not enough -------------------------------
        # P-379 shipped because this gate only ever exercised a healthy ack: in that case
        # `send_video` returns success even with the bug, so the gate stayed green while the
        # owner saw `⚠️ Couldn't deliver the video attachment.` on a video that WAS delivered.
        # The false negative lives in the ack-TIMEOUT branch: the ack can be lost (reconnect
        # race, #45) and the read-only reconcile can itself be unreadable (no session / a
        # shared-token node's lookup is 401). The frame was still written, so the video is
        # delivered — send_video must say so. Drive that branch for real (write the frame,
        # swallow the ack, force the reconcile to "unknown") and prove both the verdict and
        # that the bytes really landed.
        lost_caption = "P-379 丢 ack 也必须判成功"

        async def _lost_ack(payload_frame):
            # Write for real — the gateway stores + fans out — but never resolve the future,
            # so send_document sees a timeout: the supersede race without a mock gateway.
            await adapter._send_frame(payload_frame)
            await asyncio.sleep(1.0)
            return None

        async def _unreadable_reconcile(profile, msg_id):
            # The reconcile read failing is "couldn't read", NOT "didn't land".
            return ("unknown", None)

        _orig_ack = adapter._send_frame_await_ack
        _orig_reconcile = adapter._reconcile_sent_message
        adapter._send_frame_await_ack = _lost_ack
        adapter._reconcile_sent_message = _unreadable_reconcile
        try:
            result2 = await adapter.send_video(
                PROFILE, str(path), caption=lost_caption, metadata={"profile": PROFILE}
            )
        finally:
            adapter._send_frame_await_ack = _orig_ack
            adapter._reconcile_sent_message = _orig_reconcile

        check("send_video reports success when the ack is lost and the reconcile is unreadable",
              result2.success, str(result2.error or ""))

        await asyncio.sleep(0.8)
        async with session.get(f"{BASE}/api/v1/messages",
                               params={"profile": PROFILE, "node": NODE},
                               headers=app_hdr) as resp:
            body2 = await resp.json()
        row2 = next((r for r in body2.get("messages", [])
                     if (r.get("attachments") or []) and r.get("text") == lost_caption), None)
        check("the lost-ack video really was delivered (stored row with its attachment)",
              row2 is not None)
        att2 = (row2 or {}).get("attachments", [{}])[0] if row2 else {}
        uri2 = str(att2.get("uri") or "")
        got2 = b""
        if uri2:
            async with session.get(uri2) as resp:
                got2 = await resp.read()
        check("the lost-ack video downloads byte-for-byte (真送达)", got2 == payload,
              f"{len(got2)} bytes vs {len(payload)}")

        await adapter.disconnect()

    passed = sum(results)
    # `N/M passed` is the shape the runner prefers (run_device_gates.sh:367): it shows 7/7 in the
    # summary instead of the "PASS count: 7" line, which the runner *also* counted as a PASS line
    # and made a 7-check gate read as 8P.
    print(f"\n{passed}/{len(results)} passed")
    if passed != len(results):
        print(f"❌ FAILURES ABOVE ({len(results) - passed} of {len(results)})")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
