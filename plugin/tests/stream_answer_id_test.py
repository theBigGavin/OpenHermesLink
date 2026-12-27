#!/usr/bin/env python3
"""开流时铸的 id 必须交给"就是这条流"的最终消息，且只交一次。

判据（每条都是一个能让改动变红的断言）：
1. 文本与流式累计一致 → 返回同一个 id（客户端才能同 key 就地替换）；
2. 同一轮的第二条消息 → 返回空串（不许整轮共享一个 id，那是撞 id 的老 bug）；
3. 文本对不上（比如一条 Working 通知）→ 空串（退回铸新 id）；
4. internal（自省 fork / 非本会话的 run）→ 空串（内部分支不该占用公开气泡的 id）。
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, "/home/user/.hermes/hermes-agent")  # gateway.* / hermes_yaml live here
from hermeslink import adapter as A  # noqa: E402

FAILED = []


def check(label, ok, detail=""):
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}")
    if not ok:
        FAILED.append(label)


def seed(text, *, internal=False, msg_id="n-abc123456789", key="turn-1", profile="p1"):
    A._stream_turns.clear()
    A._live_turn.clear()
    A._stream_turns[key] = {"profile": profile, "parts": [text], "chars": len(text),
                            "last_flush": 0.0, "at": 0.0, "internal": internal, "msg_id": msg_id}
    A._live_turn[profile] = key


def main():
    answer = "这是一段完整回答，长度足够用来比较前后缀是否一致。" * 3

    seed(answer)
    check("同一条回答沿用开流时铸的 id",
          A._take_streamed_answer_id("p1", answer) == "n-abc123456789")
    check("同一轮的后续消息拿不到同一个 id（只让一次）",
          A._take_streamed_answer_id("p1", answer) == "")

    seed(answer)
    check("对不上的文本不占用这个 id",
          A._take_streamed_answer_id("p1", "⏳ Working — iteration 3/150") == "")
    check("不占用之后，真正的回答仍能拿到 id",
          A._take_streamed_answer_id("p1", answer) == "n-abc123456789")

    seed(answer, internal=True)
    check("internal run 不交出公开气泡的 id",
          A._take_streamed_answer_id("p1", answer) == "")

    seed(answer, msg_id="")
    check("没有铸过 id 时返回空串", A._take_streamed_answer_id("p1", answer) == "")

    seed(answer)
    check("别的 profile 拿不到这条 id", A._take_streamed_answer_id("other", answer) == "")

    print(f"\n{0 if FAILED else 1}/{1 if not FAILED else 1} … {len(FAILED)} failed")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
