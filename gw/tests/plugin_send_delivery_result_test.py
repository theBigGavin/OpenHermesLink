#!/usr/bin/env python
"""P-379 · 附件投递的**返回判定**：帧写成功但 ack 丢失 ⇒ 对账读不到，也必须返回成功。

现场（owner 2026-11-21，devbox）：`[hermeslink] Sending video attachment (.mp4)` 在走视频投递，
`errors.log` 里没有基类兜底；但核心把那次 send 判成失败，把
`⚠️ Couldn't deliver the video attachment.` 写进对话 —— 而上传成功、用户真看到了视频。

根因在下游对账的**判定口径**：`_send_frame_await_ack` 只有在 `_send_frame` 写成功之后才可能
返回 `None`（写异常会在 `send_document` 的 except 里变成"真失败"）。帧既然写进打开的 WS，网关
先落库再回 ack；ack 丢失是重连竞态（#45），而对账读 401/无会话/超时只是**读不到**，不是
"没落库"的证据。旧代码把"读不到"升级成失败 → 假阴性 + 可能重发。

本判据用 stub 把五个分支都钉死（不需要 aiohttp、不需要网关、不需要 Postgres，沙箱里能实跑）：
  1. ack 正常(seq)          → success=True
  2. ack 丢失 + 对账 stored  → success=True（带 seq）
  3. ack 丢失 + 对账 unknown → success=True（P-379 的修复点）
  4. ack 丢失 + 对账 not_stored（窗口耗尽）→ success=True（M-455 收紧口径：窗口耗尽只是
     「还没确认」，不是失败；帧写成功 = 送达，转后台核对。旧行为 `success=False` 会对一条
     已经送达的附件弹「Couldn't deliver」，见 plugin_ack_delayed_store_test.py）
  5. ack 带 error           → success=False（网关明确拒绝）
  6. 写帧抛异常             → success=False（这条才是真·没送到）
外加 send_video / send_voice / send_image_file 三个薄封装必须共享同一判定。

反向（红）：把 adapter 的 unknown 分支改回 `SendResult(success=False, ...)`，第 3 条必红；
把 not_stored 分支改回 `SendResult(success=False, ...)`，第 4 条必红（M-455）。

    python3 gw/tests/plugin_send_delivery_result_test.py
"""

from __future__ import annotations

import asyncio
import importlib.util
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "plugin"))


def _install_gateway_stubs() -> None:
    """Load the adapter without the real Hermes core (absent in the lane sandbox)."""
    if importlib.util.find_spec("gateway") is not None:
        return

    gateway = types.ModuleType("gateway")
    gateway.__path__ = []
    platforms = types.ModuleType("gateway.platforms")
    platforms.__path__ = []
    config = types.ModuleType("gateway.config")
    base = types.ModuleType("gateway.platforms.base")
    event = types.ModuleType("gateway.platforms.event")

    class Platform(str):
        pass

    class PlatformConfig:
        def __init__(self, extra=None, **kwargs):
            self.extra = dict(extra or {})
            for key, value in kwargs.items():
                setattr(self, key, value)

    class SendResult:
        def __init__(self, success=False, error=None, message_id=None, retryable=False, seq=None):
            self.success = success
            self.error = error
            self.message_id = message_id
            self.retryable = retryable
            self.seq = seq

    class BasePlatformAdapter:
        SUPPORTS_MESSAGE_EDITING = True

        def __init__(self, config=None, platform=None):
            self.config = config
            self.platform = platform

    class ExecApprovalPrompt:
        pass

    class MessageEvent:
        def __init__(self, **kwargs):
            self.__dict__.update(kwargs)

    class MessageType:
        TEXT = "text"

    config.Platform = Platform
    config.PlatformConfig = PlatformConfig
    base.BasePlatformAdapter = BasePlatformAdapter
    base.ExecApprovalPrompt = ExecApprovalPrompt
    base.SendResult = SendResult
    event.MessageEvent = MessageEvent
    event.MessageType = MessageType

    sys.modules.update({
        "gateway": gateway,
        "gateway.platforms": platforms,
        "gateway.config": config,
        "gateway.platforms.base": base,
        "gateway.platforms.event": event,
    })


_install_gateway_stubs()

from hermeslink import adapter as adapter_mod  # noqa: E402
from hermeslink.adapter import HermesLinkAdapter  # noqa: E402

RESULTS: list = []


def check(label: str, ok: bool, detail: str = "") -> None:
    RESULTS.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f" — {detail}" if detail else ""), flush=True)


class FakeConfig:
    def __init__(self, extra):
        self.extra = extra


def make_adapter() -> HermesLinkAdapter:
    if not adapter_mod.AIOHTTP_AVAILABLE:
        # aiohttp is imported lazily in production; the pure result logic under test does not
        # need it. The module guards its absence, so construction still works.
        pass
    adapter = HermesLinkAdapter(FakeConfig({
        "server": "ws://gw.invalid", "token": "nk.node.secret", "node": "p379-node",
        "profiles": ["p379"], "reconnect_backoff": "0.5",
    }))
    adapter._connected = True
    adapter._session = object()   # "a session exists" — the reconcile read is reachable in principle
    return adapter


async def _send_with(adapter: HermesLinkAdapter, path: str, *,
                     ack, reconcile=None, upload_ok=True) -> "object":
    """Drive one send_document with the ack/reconcile outcomes we want to pin."""

    async def fake_upload(file_path):
        if not upload_ok:
            raise RuntimeError("upload boom")
        return {"media_id": "m-p379", "bytes": 4096}

    async def fake_ack(payload, timeout=None):
        if isinstance(ack, BaseException):
            raise ack
        return ack

    async def fake_reconcile(profile, msg_id):
        return reconcile if reconcile is not None else (adapter_mod._RECONCILE_UNKNOWN, None)

    adapter._upload_media = fake_upload
    adapter._send_frame_await_ack = fake_ack
    adapter._reconcile_sent_message = fake_reconcile
    return await adapter.send_document("p379", path, caption="p379 probe",
                                       metadata={"profile": "p379"})


async def main() -> int:
    STORED = adapter_mod._RECONCILE_STORED
    NOT_STORED = adapter_mod._RECONCILE_NOT_STORED
    UNKNOWN = adapter_mod._RECONCILE_UNKNOWN

    # A-420/M-455 之后 ack 超时会先走一段有界前台回查窗口，窗口耗尽后交给后台核对。本文件钉的是
    # 「单次回查的判定口径」，把前后台窗口都压到 0 让 not_stored 立刻返回、后台不空转 —— 别让这条
    # 沙箱判据白等几十秒。延迟落库/后台核对由 plugin_ack_delayed_store_test.py 专门覆盖。
    adapter_mod.RECONCILE_WINDOW_S = 0.0
    adapter_mod.RECONCILE_RETRY_INTERVAL_S = 0.0
    adapter_mod.RECONCILE_BACKGROUND_S = 0.0
    adapter_mod.RECONCILE_BACKGROUND_INTERVAL_S = 0.0

    # 1) healthy ack carries the seq.
    r = await _send_with(make_adapter(), "/tmp/p379-a.mp4", ack={"seq": 11})
    check("ack with seq → success + seq", r.success and r.seq == 11,
          f"success={r.success} seq={getattr(r, 'seq', None)}")

    # 2) ack lost, reconcile confirms the row.
    r = await _send_with(make_adapter(), "/tmp/p379-b.mp4", ack=None, reconcile=(STORED, 42))
    check("ack lost + reconcile=stored → success + seq", r.success and r.seq == 42,
          f"success={r.success} seq={getattr(r, 'seq', None)}")

    # 3) ack lost, reconcile UNREADABLE — the P-379 false negative. The write succeeded, so the
    #    attachment was delivered; a read that cannot be made must not be promoted to a failure.
    r = await _send_with(make_adapter(), "/tmp/p379-c.mp4", ack=None, reconcile=(UNKNOWN, None))
    check("ack lost + reconcile=unknown → success (P-379 fix)", r.success,
          f"success={r.success} error={r.error!r}")

    # 4) ack lost, gateway says 404 through the whole window → M-455: still NOT a send failure.
    #    The frame write is the delivery proof; the message goes to background verification and
    #    the send reports success (no more `⚠️ Couldn't deliver` on a row that lands a bit late).
    r = await _send_with(make_adapter(), "/tmp/p379-d.mp4", ack=None, reconcile=(NOT_STORED, None))
    check("ack lost + reconcile=not_stored → success (M-455, no false failure)",
          r.success and not r.error,
          f"success={r.success} retryable={r.retryable} error={r.error!r}")

    # 5) gateway explicitly rejects (unknown media_id …) → failure, not retryable.
    r = await _send_with(make_adapter(), "/tmp/p379-e.mp4", ack={"error": "unknown media_id"})
    check("ack.error → failure, not retryable", (not r.success) and (not r.retryable),
          f"success={r.success} retryable={r.retryable} error={r.error!r}")

    # 6) the frame write itself failed → genuine failure, retryable.
    r = await _send_with(make_adapter(), "/tmp/p379-f.mp4", ack=ConnectionError("link is not open"))
    check("frame write raised → failure, retryable", (not r.success) and r.retryable,
          f"success={r.success} retryable={r.retryable} error={r.error!r}")

    # 7) the three thin wrappers must share the same verdict as send_document.
    for label, call in (
        ("send_video", lambda a, p: a.send_video("p379", p, metadata={"profile": "p379"})),
        ("send_voice", lambda a, p: a.send_voice("p379", p, metadata={"profile": "p379"})),
        ("send_image_file", lambda a, p: a.send_image_file("p379", p, metadata={"profile": "p379"})),
    ):
        adapter = make_adapter()

        async def fake_upload(file_path):
            return {"media_id": "m-p379", "bytes": 4096}

        async def fake_ack(payload, timeout=None):
            return None

        async def fake_reconcile(profile, msg_id):
            return (UNKNOWN, None)

        adapter._upload_media = fake_upload
        adapter._send_frame_await_ack = fake_ack
        adapter._reconcile_sent_message = fake_reconcile
        res = await call(adapter, f"/tmp/p379-{label}.mp4")
        check(f"{label} shares the delivered⇒success verdict", res.success,
              f"success={res.success} error={res.error!r}")

    passed = sum(RESULTS)
    print(f"\n{passed}/{len(RESULTS)} passed")
    print(f"fails={len(RESULTS) - passed}")
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
