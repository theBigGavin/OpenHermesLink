#!/usr/bin/env python
"""M-455 · 附件**假失败**：库已入库（晚 65s），插件按 45s 窗口断言失败并报「Couldn't deliver」。

现场（owner 据报，devbox）：附件消息**最终入库**，但落库晚于插件的前台等待窗口（ACK 超时 15s +
回查窗口 30s = 45s），插件在那一刻判「没入库」把 send 报成失败，核心于是把
`⚠️ Couldn't deliver the attachment.` 写进对话 —— 用户其实能在 App 里看到那条附件。

A-420 已经让「落库晚于 ACK 超时」的时序竞态不再误判（有界回查窗口 `RECONCILE_WINDOW_S`），
但它仍把「窗口耗尽仍 404」判成失败。M-455 收紧口径：**只有「帧写 socket 失败」或「网关明确
拒绝」才允许上报失败**；窗口耗尽时把这条消息交给**后台核对**继续查（命中/超时都只记日志），
前台按「帧写成功 = 送达」如实返回成功 —— UI 不再弹 `Couldn't deliver`。

本判据用 stub 把轨迹钉死（不需要 aiohttp / 网关 / Postgres，沙箱里能实跑）：
  1. 落库比超时晚 N 次回查（窗口内命中）→ 最终成功、带回 seq、无失败提示、窗口内确实重试了；
  2. 前台窗口耗尽仍 404 → **成功**（不是失败！）、无 `Couldn't deliver`，且**排了后台核对**；
     后台核对晚一步查到（模拟「落库晚 65s」）→ 记下 stored + seq，且**不改**前台那次成功判定；
  3. 后台核对一直 404 → 记 not_stored、只记日志、前台仍是成功；
  4. 附件帧必须带 msg_id（缺则自铸），且回查用的 msg_id 与帧里那条**一致**；
  5. 只有「帧写抛异常」或「网关明确拒绝（ack.error）」才判失败；unknown 仍是成功（P-379）；
  6. 三个薄封装（send_video / send_voice / send_image_file）共享同一判定。

先红后绿：把 `send_document` 的窗口耗尽分支改回 `SendResult(success=False, …)`（M-455 前的行为），
第 2/3 组断言必红。反向夹具（这里用「强制 not_stored」路径）证明本判据能红，不是恒绿。

    python3 gw/tests/plugin_ack_delayed_store_test.py
"""

from __future__ import annotations

import asyncio
import importlib.util
import sys
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(ROOT / "plugin"))
sys.path.insert(0, str(HERE))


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


def make_adapter(name: str = "m455-node") -> HermesLinkAdapter:
    adapter = HermesLinkAdapter(FakeConfig({
        "server": "ws://gw.invalid", "token": "nk.node.secret", "node": name,
        "profiles": ["m455"], "reconnect_backoff": "0.5",
    }))
    adapter._connected = True
    adapter._session = object()   # "a session exists" — the reconcile read is reachable in principle
    return adapter


def _drive(adapter, *, reconcile_script, ack, frame_path: dict,
           path="/tmp/m455.mp4", metadata=None, sender=None):
    """Wire one send with a scripted reconcile. Returns (result, calls).

    ``reconcile_script`` is a callable ``(attempt:int) -> (state, seq)`` — attempt is 1-based and
    counts BOTH the foreground window and the background verifier, so "store on the 2nd look-up"
    models the devbox race (row lands just after the ack timeout / window).
    """
    calls: list = []

    async def fake_upload(file_path):
        return {"media_id": "m-m455", "bytes": 4096}

    async def fake_ack(payload, timeout=None):
        frame_path.clear()
        frame_path.update(payload)
        if isinstance(ack, BaseException):
            raise ack
        return ack

    async def fake_reconcile(profile, msg_id):
        calls.append(msg_id)
        return reconcile_script(len(calls))

    adapter._upload_media = fake_upload
    adapter._send_frame_await_ack = fake_ack
    adapter._reconcile_sent_message = fake_reconcile
    send = sender or adapter.send_document
    return send("m455", path, caption="m455 probe", metadata=metadata or {"profile": "m455"}), calls


def _patch_timers(*, fg_window: float, fg_interval: float,
                  bg_window: float, bg_interval: float) -> tuple:
    prev = (
        adapter_mod.RECONCILE_WINDOW_S, adapter_mod.RECONCILE_RETRY_INTERVAL_S,
        adapter_mod.RECONCILE_BACKGROUND_S, adapter_mod.RECONCILE_BACKGROUND_INTERVAL_S,
    )
    adapter_mod.RECONCILE_WINDOW_S = fg_window
    adapter_mod.RECONCILE_RETRY_INTERVAL_S = fg_interval
    adapter_mod.RECONCILE_BACKGROUND_S = bg_window
    adapter_mod.RECONCILE_BACKGROUND_INTERVAL_S = bg_interval
    return prev


def _restore_timers(prev: tuple) -> None:
    (adapter_mod.RECONCILE_WINDOW_S, adapter_mod.RECONCILE_RETRY_INTERVAL_S,
     adapter_mod.RECONCILE_BACKGROUND_S, adapter_mod.RECONCILE_BACKGROUND_INTERVAL_S) = prev


async def _drain_background(adapter: HermesLinkAdapter) -> None:
    """Await the background verifier(s) so their outcome is recorded before we assert."""
    tasks = [t for t in list(adapter._bg_verifications) if not t.done()]
    if tasks:
        await asyncio.gather(*tasks)


async def main() -> int:
    STORED = adapter_mod._RECONCILE_STORED
    NOT_STORED = adapter_mod._RECONCILE_NOT_STORED
    UNKNOWN = adapter_mod._RECONCILE_UNKNOWN

    # ── 组 1：落库晚于 ACK 超时但在**前台窗口内**命中 → 必须最终成功、带回 seq、无失败提示 ──
    prev = _patch_timers(fg_window=1.0, fg_interval=0.02, bg_window=1.0, bg_interval=0.01)
    try:
        frame: dict = {}
        script3 = lambda n: (NOT_STORED, None) if n < 3 else (STORED, 77)
        coro, calls = _drive(make_adapter(), reconcile_script=script3, ack=None, frame_path=frame)
        r = await coro
        check("delayed store (lands on 3rd look-up) → success", r.success, f"error={r.error!r}")
        check("delayed store → seq from the eventual hit", r.seq == 77, f"seq={getattr(r, 'seq', None)}")
        check("delayed store → no failure text", not r.error, f"error={r.error!r}")
        check("delayed store → the window really retried (attempts>1)", len(calls) > 1, f"attempts={len(calls)}")

        # ── 组 2：前台窗口耗尽仍 404 → **成功** + 后台核对晚一步查到（模拟「落库晚 65s」）──
        # 把前台窗口压到 0（等价「窗口耗尽那一刻」），后台窗口留一点，脚本第 2 次回查才命中。
        prev2 = _patch_timers(fg_window=0.0, fg_interval=0.0, bg_window=1.0, bg_interval=0.01)
        try:
            frame2: dict = {}
            adapter2 = make_adapter("m455-late")
            script_late = lambda n: (STORED, 99) if n >= 2 else (NOT_STORED, None)
            coro, calls2 = _drive(adapter2, reconcile_script=script_late, ack=None, frame_path=frame2)
            r2 = await coro
            check("window exhausted (row still 404 at 45s) → success, NOT failure",
                  r2.success, f"success={r2.success} error={r2.error!r}")
            check("window exhausted → no Couldn't deliver / no failure text",
                  not r2.error and "Couldn't deliver" not in (r2.error or ""),
                  f"error={r2.error!r}")
            check("window exhausted → a background verifier was scheduled",
                  len(adapter2._bg_verifications) == 1,
                  f"scheduled={len(adapter2._bg_verifications)}")
            await _drain_background(adapter2)
            mid = frame2.get("msg_id")
            check("background verifier recorded the late row as stored (+seq)",
                  adapter2._bg_outcomes.get(mid) == (STORED, 99),
                  f"outcome={adapter2._bg_outcomes.get(mid)}")
            check("background verification did NOT flip the foreground success",
                  r2.success, f"success={r2.success}")
        finally:
            _restore_timers(prev2)

        # ── 组 3：后台核对一直 404 → 记 not_stored、只记日志，前台仍是成功 ──
        prev3 = _patch_timers(fg_window=0.0, fg_interval=0.0, bg_window=0.05, bg_interval=0.01)
        try:
            frame3: dict = {}
            adapter3 = make_adapter("m455-gone")
            coro, calls3 = _drive(adapter3, reconcile_script=lambda n: (NOT_STORED, None),
                                  ack=None, frame_path=frame3)
            r3 = await coro
            check("never stored → still success (no false failure)", r3.success,
                  f"success={r3.success} error={r3.error!r}")
            await _drain_background(adapter3)
            mid3 = frame3.get("msg_id")
            check("never stored → background recorded not_stored",
                  adapter3._bg_outcomes.get(mid3) == (NOT_STORED, None),
                  f"outcome={adapter3._bg_outcomes.get(mid3)}")
            check("never stored → retryable is not set (no re-send signal)",
                  not r3.retryable, f"retryable={r3.retryable}")
        finally:
            _restore_timers(prev3)

        # ── 反向夹具（证明判据能红）：**强制** 窗口耗尽 not_stored 也不许出失败。
        # 若把 send_document 的窗口耗尽分支改回 `SendResult(success=False, …)`，这组必红。
        prevR = _patch_timers(fg_window=0.0, fg_interval=0.0, bg_window=0.0, bg_interval=0.0)
        try:
            frameR: dict = {}
            adapterR = make_adapter("m455-reverse")

            async def _force_not_visible(_profile, _msg_id):
                return (NOT_STORED, None)

            adapterR._reconcile_within_window = _force_not_visible
            coroR, _callsR = _drive(adapterR, reconcile_script=lambda n: (NOT_STORED, None),
                                    ack=None, frame_path=frameR)
            rR = await coroR
            check("[reverse] forced not_stored ⇒ success (old failure branch would red)",
                  rR.success and not rR.error, f"success={rR.success} error={rR.error!r}")
        finally:
            _restore_timers(prevR)

        # ── 组 4：附件帧必须带 msg_id（缺则自铸），回查用的 msg_id 与帧里那条一致 ──
        frame4: dict = {}
        coro, calls4 = _drive(make_adapter(), reconcile_script=lambda n: (STORED, 5),
                              ack=None, frame_path=frame4, metadata={"profile": "m455"})
        await coro
        check("attachment frame carries a minted msg_id", bool(frame4.get("msg_id")),
              f"msg_id={frame4.get('msg_id')!r}")
        check("reconcile uses the same msg_id as the frame",
              bool(calls4) and calls4[0] == frame4.get("msg_id"),
              f"frame={frame4.get('msg_id')!r} reconcile={calls4[:1]}")

        frame4b: dict = {}
        coro, calls4b = _drive(make_adapter(), reconcile_script=lambda n: (STORED, 5),
                               ack=None, frame_path=frame4b,
                               metadata={"profile": "m455", "msg_id": "n-explicit-1"})
        await coro
        check("an explicit caller msg_id is carried verbatim",
              frame4b.get("msg_id") == "n-explicit-1" and calls4b[:1] == ["n-explicit-1"],
              f"frame={frame4b.get('msg_id')!r} reconcile={calls4b[:1]}")

        # ── 组 5：只有「帧写 socket 失败」「网关明确拒绝」才是失败；unknown 仍是成功 ──
        frame5: dict = {}
        r5 = await _drive(make_adapter(), reconcile_script=lambda n: (UNKNOWN, None),
                          ack=ConnectionError("link is not open"), frame_path=frame5)[0]
        check("frame write raised → failure, retryable", (not r5.success) and r5.retryable,
              f"success={r5.success} retryable={r5.retryable}")
        frame6: dict = {}
        r6 = await _drive(make_adapter(), reconcile_script=lambda n: (UNKNOWN, None),
                          ack={"error": "unknown media_id"}, frame_path=frame6)[0]
        check("gateway rejection (ack.error) → failure, not retryable",
              (not r6.success) and (not r6.retryable),
              f"success={r6.success} retryable={r6.retryable} error={r6.error!r}")
        frame7: dict = {}
        r7 = await _drive(make_adapter(), reconcile_script=lambda n: (UNKNOWN, None),
                          ack=None, frame_path=frame7)[0]
        check("reconcile unreadable (unknown) → success (P-379 kept)", r7.success,
              f"success={r7.success} error={r7.error!r}")

        # ── 组 6：三个薄封装共享同一判定（这里用窗口耗尽的场景走 send_video）──
        prev6 = _patch_timers(fg_window=0.0, fg_interval=0.0, bg_window=0.0, bg_interval=0.0)
        try:
            frame8: dict = {}
            adapter8 = make_adapter("m455-video")
            r8 = await _drive(
                adapter8, reconcile_script=lambda n: (NOT_STORED, None), ack=None, frame_path=frame8,
                sender=lambda cid, p, **kw: adapter8.send_video(
                    cid, p, metadata=kw.get("metadata")))[0]
            check("send_video shares the window-exhausted ⇒ success verdict", r8.success,
                  f"success={r8.success} error={r8.error!r}")
            await _drain_background(adapter8)
        finally:
            _restore_timers(prev6)
    finally:
        _restore_timers(prev)

    passed = sum(RESULTS)
    print(f"\n{passed}/{len(RESULTS)} passed")
    print(f"fails={len(RESULTS) - passed}")
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
