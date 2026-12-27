#!/usr/bin/env python3
"""Node-side stream buffering (§13-④): cumulative, throttled, ours-only.

The hooks fire on the core's dispatcher thread and the frames they produce must be:
  * CUMULATIVE — the dispatcher drops the oldest event under load, so a lost delta would
    corrupt the bubble forever while a lost cumulative flush self-heals on the next flush;
  * throttled — one frame per ~0.8 s per turn, not one per token;
  * final on stream end — the growth window closes even if the last flush was not due;
  * ours only — a Telegram/CLI/cron turn must not paint a bubble in a hermeslink chat;
  * text-only — reasoning deltas are the model's private scratchpad.

Runs the real module functions against a fake adapter; no gateway needed.

    HERMES_DISABLE_LAZY_INSTALLS=1 <hermes-runtime-venv>/bin/python \\
        ~/hermes_space/hermeslink/gw/tests/stream_buffer_test.py
"""

import os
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
        self.sent = []

    def submit_stream(self, profile, text, *, final, msg_id=""):
        # `msg_id` 必须收：适配器用它把草稿气泡与最终消息绑到同一个 key（就地替换）。
        # 假 Adapter 少了这个参数时 `_broadcast_stream` 每次 submit 都抛 TypeError 并被它自己的
        # `except Exception: logger.debug` 吞掉 —— 帧数恒为 0，门禁却在"throttled"一条上假绿
        # （实测 2026-11-02：5 条门禁全红，被误记成"解释器路径"问题）。
        assert msg_id, "stream frames must carry the message id"
        self.sent.append((profile, text, final, time.monotonic()))


def main():
    fake = FakeAdapter()
    A._LIVE_ADAPTERS.add(fake)
    # The session map is Hermes' sqlite; the unit under test only needs the mapping decision.
    A._profile_from_session = lambda sid: "ada" if sid == "sess-hl" else None

    # 1) Ours-only: a non-hermeslink session paints nothing.
    A._on_stream_start(session_id="sess-tg", turn_id="t-other")
    A._on_stream_delta(session_id="sess-tg", turn_id="t-other", delta="hello?", kind="text")
    A._on_stream_end(session_id="sess-tg", turn_id="t-other", final_text="hello?", finished=True, error=None)
    check("other-platform turns emit nothing", fake.sent == [], str(fake.sent))

    # 2) Cumulative + throttled: 200 fast deltas must NOT become 200 frames.
    # (Armed first: the stream guard renders only streams a delivered message armed —
    # stream_guard_test covers the internal-run routing.)
    A._expect_reply["ada"] = time.monotonic()
    A._on_stream_start(session_id="sess-hl", turn_id="t1")
    for i in range(200):
        A._on_stream_delta(session_id="sess-hl", turn_id="t1", delta=f"w{i} ", kind="text")
    mid = list(fake.sent)
    check("fast deltas are throttled, not per-token", len(mid) <= 2, f"{len(mid)} frames")
    A._on_stream_end(session_id="sess-hl", turn_id="t1", final_text="", finished=True, error=None)
    check("stream end emits exactly one final frame",
          len(fake.sent) == len(mid) + 1 and fake.sent[-1][2] is True, str(len(fake.sent)))
    full = "".join(f"w{i} " for i in range(200))
    check("the final frame carries the cumulative text", fake.sent[-1][1] == full,
          f"{len(fake.sent[-1][1])} vs {len(full)} chars")
    check("every frame is addressed to our profile",
          all(p == "ada" for p, _, _, _ in fake.sent))
    if len(fake.sent) >= 2:
        texts = [t for _, t, _, _ in fake.sent]
        check("frames grow monotonically (cumulative, never a delta)",
              all(b.startswith(a) for a, b in zip(texts, texts[1:])))

    # 3) Reasoning deltas never reach the bubble.
    fake.sent.clear()
    A._expect_reply["ada"] = time.monotonic()
    A._on_stream_start(session_id="sess-hl", turn_id="t2")
    A._on_stream_delta(session_id="sess-hl", turn_id="t2", delta="think hard", kind="reasoning")
    A._on_stream_end(session_id="sess-hl", turn_id="t2", final_text="", finished=True, error=None)
    check("reasoning deltas are dropped", all("think" not in t for _, t, _, _ in fake.sent),
          str(fake.sent))

    # 4) A turn that ends with no text emits nothing (no empty bubble).
    fake.sent.clear()
    A._expect_reply["ada"] = time.monotonic()
    A._on_stream_start(session_id="sess-hl", turn_id="t3")
    A._on_stream_end(session_id="sess-hl", turn_id="t3", final_text="", finished=True, error=None)
    check("an empty turn emits nothing", fake.sent == [], str(fake.sent))

    # 5) End without start (crashed start) is a no-op, not a crash.
    try:
        A._on_stream_end(session_id="sess-hl", turn_id="never-started", final_text="x",
                         finished=False, error="boom")
        check("end without start is a no-op", fake.sent == [], str(fake.sent))
    except Exception as exc:
        check("end without start is a no-op", False, repr(exc))

    A._LIVE_ADAPTERS.discard(fake)
    bad = results.count(False)
    print(f"\n{len(results) - bad}/{len(results)} passed")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
