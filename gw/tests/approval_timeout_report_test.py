#!/usr/bin/env python3
"""Approval timeout must resolve the CARD, not just post a notice into the chat.

Hermes' own clock (`approvals.timeout`, default 300s, fail-closed) posts
``format_approval_timed_out_notice(...)`` through ``adapter.send`` when the window runs out. Before
this fix the card row stayed ``unresolved`` forever: the owner's Decisions queue kept offering
buttons for a command that will never run (measured on the live store: 9 pending, 4 of them
approvals whose "Approval timed out after 5 minutes" notice is in the chat).

No live gateway, no agent turn, no socket: the adapter's ``_send_frame`` is stubbed and the frames
are asserted directly.

Run:
    cd ~/hermes_space/hermeslink/gw/tests
    HERMES_DISABLE_LAZY_INSTALLS=1 ~/hermes_space/hermeslink/.venv/bin/python approval_timeout_report_test.py
"""

import asyncio
import os
import sys

HERMES = "/home/user/.hermes/hermes-agent"
sys.path.insert(0, HERMES)
sys.path.insert(0, os.environ.get("HERMESLINK_PLUGIN_DIR", "/home/user/.hermes/plugins"))

from hermeslink.adapter import HermesLinkAdapter  # noqa: E402
from gateway.platforms.base import ExecApprovalPrompt, SendResult  # noqa: E402
from gateway.platforms.base_exec_approval import (  # noqa: E402
    approval_timeout_seconds,
    format_approval_timed_out_notice,
)

RESULTS = []


def check(label, ok, detail=""):
    RESULTS.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}")


class FakeConfig:
    def __init__(self, extra):
        self.extra = extra
        self.enabled = True
        self.token = ""
        self.platform = None


class FakeWS:
    closed = False

    async def send_str(self, _payload):
        return None


def build_adapter():
    adapter = HermesLinkAdapter(FakeConfig({
        "server": "ws://127.0.0.1:1", "token": "t", "node": "timeout-probe",
        "profiles": ["default"], "reconnect_backoff": "0.5",
    }))
    frames = []

    async def fake_send_frame(payload):
        frames.append(payload)

    adapter._send_frame = fake_send_frame
    adapter._ws = FakeWS()
    adapter._connected = True
    return adapter, frames


def prompt(session_key="sess-timeout-1", chat="default"):
    return ExecApprovalPrompt(
        chat_id=chat,
        session_key=session_key,
        text="Approval required: rm -rf /tmp/x",
        actions=[("Approve once", "once", "primary"), ("Deny", "deny", "danger")],
        command="rm -rf /tmp/x",
        description="destructive command",
        smart_denied=False,
    )


async def main():
    adapter, frames = build_adapter()

    # 1) the prompt is registered as live and the card frame still goes out untouched
    sent = await adapter._send_exec_approval_prompt(prompt())
    check("approval card is sent", sent.success and frames and frames[0]["op"] == "approval")
    check("the pending approval is tracked", "sess-timeout-1" in adapter._live_approvals)

    # 2) an ordinary message must NOT resolve anything
    before = len(frames)
    await adapter.send("default", "普通的回复，里面顺便提到 Approval timed out 也不行")
    resolved = [f for f in frames[before:] if f.get("op") == "approval.resolved"]
    check("a normal message resolves nothing", not resolved, f"frames={len(frames) - before}")

    # 3) Hermes' timeout notice does resolve it, through the same frame a tap sends
    notice = format_approval_timed_out_notice(approval_timeout_seconds())
    before = len(frames)
    await adapter.send("default", notice, metadata={"_interim_send": True})
    new = frames[before:]
    res = [f for f in new if f.get("op") == "approval.resolved"]
    msg = [f for f in new if f.get("op") == "message"]
    check("the timeout notice still reaches the chat", len(msg) == 1)
    check("the timeout also resolves the card", len(res) == 1,
          str(res[0]) if res else f"frames={new}")
    if res:
        check("resolved as timeout, not as a user choice", res[0].get("choice") == "timeout")
        check("it names the same session as the card", res[0].get("session_key") == "sess-timeout-1")
    check("the approval is no longer tracked", "sess-timeout-1" not in adapter._live_approvals)

    # 4) a second notice (retry, duplicate) must not re-resolve
    before = len(frames)
    await adapter.send("default", notice, metadata={"_interim_send": True})
    again = [f for f in frames[before:] if f.get("op") == "approval.resolved"]
    check("a repeated notice resolves nothing", not again)

    # 5) notice for a profile with no live approval stays a plain message
    adapter2, frames2 = build_adapter()
    await adapter2.send("default", notice, metadata={})
    check("notice with no live approval is just a message",
          [f["op"] for f in frames2] == ["message"], str([f["op"] for f in frames2]))

    print(f"\n{sum(1 for r in RESULTS if r)}/{len(RESULTS)} passed")
    return 0 if all(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
