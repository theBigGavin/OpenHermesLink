#!/usr/bin/env python3
"""交接信号判据：哪些文案该弹横幅、哪些只是用户在聊压缩。

每一条都是真实出现过的文本（2026-11-01 m4 的 agent.log / 会话记录），改坏任何一条就会红。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from hermeslink_gateway.handoff_signal import SignalGate, classify  # noqa: E402

FAILED = []


def check(label, ok, detail=""):
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}")
    if not ok:
        FAILED.append(label)


BLOCKED = ("⚠️ Context is over the compression threshold (168877 tokens) and compression "
           "is currently blocked until the next cycle.")
FAILED_ZH = ("⚠️ 精简对话历史失败，已保持原样。运行 /compress 重试，或用 /new 重新开始。"
             "如果反复出现，请在主机上运行 `hermes doctor`。")
FAILED_EN = ("Session hygiene compression aborted: Error code: 429 - {'error': "
             "{'type': 'rate_limit_error'}}")
DISCUSSION = "为什么精简对话历史失败会反复出现？我想看看压缩的逻辑。"

check("上下文超阈值+压缩被禁止 → blocked", classify(BLOCKED) == "blocked", str(classify(BLOCKED)))
check("m4 的中文失败提示 → failed", classify(FAILED_ZH) == "failed", str(classify(FAILED_ZH)))
check("网关的 compression aborted → failed", classify(FAILED_EN) == "failed", str(classify(FAILED_EN)))
check("用户在讨论压缩，不是故障 → None", classify(DISCUSSION) is None, str(classify(DISCUSSION)))
check("普通消息 → None", classify("好的，我这就去改。") is None)
check("空文本 → None", classify("") is None and classify(None) is None)

# 连续判定：偶发一次不打扰，连续两次才提示；blocked 立刻提示。
gate = SignalGate(need=2, window_s=900)
check("failed 第一次不提示", gate.note("m4", "default", "failed", now=1000.0) is False)
check("failed 第二次提示", gate.note("m4", "default", "failed", now=1100.0) is True)
check("提示后重新计数（第三次不提示）", gate.note("m4", "default", "failed", now=1200.0) is False)
check("blocked 立刻提示", gate.note("m1", "default", "blocked", now=1000.0) is True)
check("None 不提示", gate.note("m1", "default", None, now=1300.0) is False)

gate2 = SignalGate(need=2, window_s=60)
gate2.note("m4", "default", "failed", now=1000.0)
check("窗口外的旧失败不算连击", gate2.note("m4", "default", "failed", now=1200.0) is False)

print(f"\n{7 + 5 if not FAILED else 0}/12 … {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
