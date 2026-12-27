#!/usr/bin/env python3
"""Stream guard: chat streams render, internal runs file to syslog (leak fix, 2026-10-23).

The self-improvement review forks the agent AFTER the turn ends and inherits its session —
its stream used to grow as a chat bubble and ghost-vanish 10 s later. The guard arms on
message delivery and registers the reply's turn key; anything else is internal and is
filed to the syslog profile instead of rendering. Runs the real module functions against
a fake adapter; no gateway needed.

    <hermes venv>/bin/python gw/tests/stream_guard_test.py
"""

import sys
import time

sys.path.insert(0, "/home/user/hermes_space/hermeslink/plugin")
import hermeslink.adapter as A  # noqa: E402

results = []


def check(label, ok, detail=""):
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}")


class FakeAdapter:
    def __init__(self):
        self.streams = []
        self.syslogs = []

    def submit_stream(self, profile, text, *, final, msg_id=""):
        # 同 stream_buffer_test：少收 msg_id 会让每次 submit 抛 TypeError（被适配器内部的
        # except 吞掉），帧数恒为 0，门禁读成"没渲染"。
        assert msg_id, "stream frames must carry the message id"
        self.streams.append((profile, text, bool(final)))

    def submit_syslog(self, text):
        self.syslogs.append(text)


fake = FakeAdapter()
A._LIVE_ADAPTERS.clear()
A._LIVE_ADAPTERS.add(fake)  # WeakSet; the `fake` global keeps it alive for the run
A._profile_from_session = lambda sid: "default"  # every session routes to our chat


def arm():
    A._expect_reply["default"] = time.monotonic()


def start(key, **kw):
    A._on_stream_start(turn_id=key, session_id="s1", **kw)


def delta(key, text):
    A._on_stream_delta(turn_id=key, session_id="s1", delta=text, kind="text")


def end(key):
    A._on_stream_end(turn_id=key, session_id="s1", final_text="", finished=True, error=None)


LONG = "self-review body " * 10  # >= 80 chars: the syslog sink's floor

# A: an armed stream renders — deltas broadcast, the end closes with final=True.
arm()
start("T1")
delta("T1", "hello ")
delta("T1", "world")
end("T1")
check("armed chat stream renders in chat",
      fake.streams and fake.streams[-1] == ("default", "hello world", True) and not fake.syslogs,
      str(fake.streams[-2:]))

# B: the SECOND model call of the same turn (stream_end fired, no new arm) stays live —
# stream_end is per model call, so the registration must survive it.
n_before = len(fake.streams)
start("T1")
delta("T1", "second call")
end("T1")
check("tool-loop second call stays live", len(fake.streams) > n_before and not fake.syslogs)

# C: a different turn key with no arm (the review fork) files to syslog and never renders.
start("T2")
delta("T2", LONG)
end("T2")
check("unarmed fork files to syslog, no chat frames",
      fake.syslogs == [LONG.strip()] and all(t != LONG for _, t, _ in fake.streams),
      f"syslogs={len(fake.syslogs)}")

# D: a redirect re-arms — the new turn owns the bubble. (The superseded turn was flagged
# live at its start, so its tail final-broadcasts and ghost-self-destructs; it is NOT
# syslog material — its content was already superseded, not internal.)
arm()
start("T3")
delta("T3", "new turn")
arm()
start("T4")
delta("T4", "redirected answer")
end("T4")
end("T3")
check("redirect re-arms; the new turn renders",
      any(t == "redirected answer" for _, t, _ in fake.streams))

# E: an async-event continuation (delegation result injected as a message) has no platform
# delivery to arm on, but the turn persists a user message — has_user_message marks it as
# a chat answer, so its stream renders instead of filing to syslog (2026-10-23: the guard
# misfiled a delegation-completion reply because the payload carried no turn origin).
n_sys_before = len(fake.syslogs)
start("T5", has_user_message=True)
delta("T5", "delegation continuation answer")
end("T5")
check("async continuation (has_user_message) renders in chat",
      any(t == "delegation continuation answer" for _, t, _ in fake.streams)
      and len(fake.syslogs) == n_sys_before,
      f"syslogs={len(fake.syslogs)}")

# F: the fork explicitly says has_user_message=False — same verdict as C, pinned by field.
start("T6", has_user_message=False)
delta("T6", LONG + "6")
end("T6")
check("fork with has_user_message=False files to syslog",
      fake.syslogs[-1] == (LONG + "6").strip() if fake.syslogs else False)

bad = results.count(False)
print(f"\n{len(results) - bad}/{len(results)} passed")
sys.exit(0 if not bad else 1)
