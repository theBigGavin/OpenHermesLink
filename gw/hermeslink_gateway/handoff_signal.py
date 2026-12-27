"""什么时候该把「该交接了」告诉用户。

为什么单独成文件：这个判断以前写在收帧的内联条件里，要求文案**同时**含
`context is over the compression threshold` 与 `compression is currently blocked` 两条英文。
2026-11-01 m4 的实况是「⚠️ 精简对话历史失败，已保持原样…」——一条都不匹配，交接横幅从未弹过，
用户在 3561 条消息、168,877 tokens 的会话里反复收到压缩失败提示，只能自己 /new。

判据（纯函数，便于用真实日志文案钉住）：
- ``blocked``：上下文超阈值且压缩被禁止 —— 一句话就够，立刻提示（这是确定要走交接的状态）；
- ``failed``：压缩失败/中止（额度、401、超时都算）—— 偶发一次不值得打扰，连续出现才提示；
- ``None``：普通消息，哪怕正文里出现了"压缩"两个字。

`SignalGate` 负责"连续几次才算数"，与 classify 分开，两者都可单测。
"""
from __future__ import annotations

import time
from typing import Dict, Optional, Tuple

#: 上下文超阈值 + 压缩被禁止：单个即触发。
_BLOCKED_PAIRS = (
    ("context is over the compression threshold", "compression is currently blocked"),
    ("上下文已超过压缩阈值", "压缩当前被禁止"),
)

#: 一出现就是系统在报故障的文案（不需要另找语气证据）。
_SELF_VOICED = (
    "compression aborted",
    "compression attempt aborted",
    "session hygiene compression aborted",
    "failed to generate context summary",
    "summary generation failed",
)

#: 需要语气证据才算故障的文案（人也会说这几个词）。
_SOFT_MARKERS = (
    "精简对话历史失败",
    "compression failed",
)

#: 出现这些词说明是用户在讨论压缩，不是系统在报故障。
_DISCUSSION_MARKERS = (
    "怎么", "为什么", "是什么", "请问", "建议", "文档",
)


def classify(text: str) -> Optional[str]:
    """``"blocked"`` / ``"failed"`` / ``None``。"""
    body = (text or "").strip()
    if not body:
        return None
    lowered = body.lower()
    for first, second in _BLOCKED_PAIRS:
        if first in lowered and second in lowered:
            return "blocked"
    if any(marker in lowered for marker in _SELF_VOICED):
        return "failed"
    if any(marker in lowered for marker in _SOFT_MARKERS):
        # 人也会说"精简对话历史失败了"，所以要求它是系统口吻的告警：
        # 带警告符号，或带"已保持原样 / retry"这类动作句。
        warning_voiced = ("⚠" in body) or ("已保持原样" in body) or ("retry" in lowered)
        if warning_voiced:
            return "failed"
    return None


class SignalGate:
    """连续失败才值得打扰：``failed`` 需要 ``need`` 次落在 ``window_s`` 内。

    ``blocked`` 是确定的终局状态，第一次就通过（用户越早知道越好）。
    """

    def __init__(self, need: int = 2, window_s: float = 900.0) -> None:
        self.need = need
        self.window_s = window_s
        self._seen: Dict[Tuple[str, str], list] = {}
        self._raised: Dict[Tuple[str, str], float] = {}

    def note(self, node_id: str, profile: str, kind: Optional[str], now: Optional[float] = None) -> bool:
        """记一次信号；返回 ``True`` 表示现在应当提示用户。"""
        if kind is None:
            return False
        key = (node_id, profile)
        now = time.time() if now is None else now
        if kind == "blocked":
            self._raised[key] = now
            return True
        stamps = [t for t in self._seen.get(key, []) if now - t <= self.window_s]
        stamps.append(now)
        self._seen[key] = stamps
        if len(stamps) < self.need:
            return False
        # 提示过就重新计数：用户已经看到了，不靠下一次失败再刷一遍。
        self._seen[key] = []
        self._raised[key] = now
        return True

    def raised_at(self, node_id: str, profile: str) -> Optional[float]:
        return self._raised.get((node_id, profile))
