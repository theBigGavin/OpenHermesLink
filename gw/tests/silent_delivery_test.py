#!/usr/bin/env python3
"""静默投递：cron 脚本没输出时，不该在 App 里变成一条只有一个 `-` 的消息。

Hermes 在 cron 空输出时仍会把一份"文档"交给适配器：

    # Cron Job: proxy-autofix

    **Job ID:** 5a7cb3ec360f
    **Run Time:** 2026-11-02 21:07:26
    **Mode:** no_agent (script)
    **Status:** silent (empty output)

渲染层把 `**Status:** silent …` 当空状态行、把 `---` 当分隔线，最后只剩一个游离的 `-`。
根治在 hermes 核心的 cron/scheduler.py（空输出应返回空串）；这份门禁守的是适配器侧的兜底：
纯元数据文档不投递，而**正常报告和正常聊天**一个字都不能被吞。

    <hermes venv>/bin/python gw/tests/silent_delivery_test.py
"""

import asyncio
import sys

sys.path.insert(0, "/home/user/hermes_space/hermeslink/plugin")
import hermeslink.adapter as A  # noqa: E402

# 真实样本（devbox 的 ~/.hermes/cron/output/5a7cb3ec360f/2026-11-02_21-07-26.md 全文形态）
SAMPLE = """# Cron Job: proxy-autofix

**Job ID:** 5a7cb3ec360f
**Run Time:** 2026-11-02 21:07:26
**Mode:** no_agent (script)
**Status:** silent (empty output)"""

SAMPLE_WITH_RULE = SAMPLE.replace("**Job ID:**", "---\n\n**Job ID:**")

NORMAL_REPORT = """# Cron Job: proxy-autofix

**Job ID:** 5a7cb3ec360f
**Run Time:** 2026-11-02 21:07:26
**Mode:** no_agent (script)
**Status:** completed

发现 3 处异常：
- 端口 8890 无监听
- 证书还有 3 天
- 磁盘 91%"""

CHAT_BULLETS = "改完了，两处：\n- 视口规则收敛\n- 通知栏按行定位"

results = []


def check(label, ok, detail=""):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


class Stub:
    """只提供 send() 走到出帧所需的最小字段。"""

    def __init__(self):
        self.node_id = "silent-test-node"
        self.max_message_length = 8000
        self._connected = True
        self.frames = []

    async def _send_frame(self, payload):
        self.frames.append(payload)

    def _is_approval_timeout_notice(self, content, profile):
        return False


async def call_send(text):
    stub = Stub()
    result = await A.HermesLinkAdapter.send(
        stub, "silent-1", text, metadata={"profile": "silent-1"},
    )
    return stub.frames, result


def main():
    # ① 判据本身
    for label, text in [
        ("真实样本（cron 空输出）", SAMPLE),
        ("样本里带 --- 分隔线", SAMPLE_WITH_RULE),
        ("只有破折号", "-"),
        ("只有分隔线", "---\n***"),
        ("只有头部两字段没有正文", "# Cron Job: x\n\n**Job ID:** abc\n**Status:** silent (empty output)"),
    ]:
        check(f"判定为静默：{label}", A._silent_delivery_reason(text) != "",
              A._silent_delivery_reason(text))

    # ② 不许误吞
    for label, text in [
        ("有正文的 cron 报告", NORMAL_REPORT),
        ("普通聊天 + 列表符号", CHAT_BULLETS),
        ("以粗体标签开头的正文", "**Done:** 修好了，两处改动"),
        ("只有一级标题的短消息", "## 明天的计划"),
        ("单行正文", "收到"),
    ]:
        check(f"照常投递：{label}", A._silent_delivery_reason(text) == "",
              A._silent_delivery_reason(text) or "ok")

    # ③ send() 端到端：静默的不出帧且算成功，正常的必须出帧
    async def run():
        frames, res = await call_send(SAMPLE)
        check("真实样本送进 send() 后一条帧都不发", frames == [] and getattr(res, "success", False),
              f"frames={len(frames)} success={getattr(res, 'success', None)}")

        frames, res = await call_send(NORMAL_REPORT)
        check("有正文的 cron 报告照旧发出去", len(frames) == 1 and getattr(res, "success", False),
              f"frames={len(frames)}")

        frames, res = await call_send(CHAT_BULLETS)
        check("普通聊天（含 - 列表）照旧发出去", len(frames) == 1 and getattr(res, "success", False),
              f"frames={len(frames)}")

        frames, _ = await call_send("-")
        check("单独一个 - 不投递", frames == [], f"frames={len(frames)}")

        # 判定必须在分段之前：把 max_message_length 压到 40，样本若走到分段就会先发出几段
        stub = Stub()
        stub.max_message_length = 40
        res = await A.HermesLinkAdapter.send(
            stub, "silent-1", SAMPLE, metadata={"profile": "silent-1"},
        )
        check("判定发生在分段之前（小 max_length 也只丢不切）",
              stub.frames == [] and getattr(res, "success", False), f"frames={len(stub.frames)}")

    asyncio.run(run())

    bad = results.count(False)
    print(f"\n{len(results) - bad}/{len(results)} passed")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
