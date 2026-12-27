#!/usr/bin/env python3
"""dispatch_no_loss_on_supersede —— 链被顶替时在飞派发不丢 + 可归因（M-463）。

跑法（与门禁壳 ops/checks/dispatch_no_loss_on_supersede.sh 一致）：

    <repo>/.venv/bin/python gw/hermeslink_gateway/tests/dispatch_no_loss_on_supersede_selftest.py

为什么要有它（owner 现场 2026-11-27 10:2x–10:3x）
--------------------------------------------------
owner 发 m1 的消息**间歇**发不出去，客户端只给一句「连接反复中断（5 次），稍后自动重试」。
网关日志同一秒里是 "node m1 reconnected; closing the superseded socket" / "superseded link
closed"。根因在网关这一处（不在节点、不在各端各修一遍）：

  1. `handle_app_send` 先 `hub.get(node)` 拿到当前链，落库后再 `await link.send(deliver)`。若这
     期间一次重连把那条 socket 顶替掉，帧就**随旧 socket 一起丢**（send 返回 False）。
  2. 客户端的幂等重试用的是同一个 msg_id → `add_app_message` 返回 duplicate，而旧代码把 duplicate
     一律当"已经到过节点一次"，**不再推**。于是：第一次推送丢了、重试被吞掉、App 还被回
     `delivered=true` —— 消息永久停在对端看不到，用户看到"发出去了"。

这条判据把"派发在飞时被新链顶替"的场景**跑在真 handler 上**（`handle_app_send` → `_deliver_to_node`
→ `Hub`，造两条模拟节点链），断言 M-463 的硬要求，而不是只看某个纯函数：

  D1 不丢：首推落在一条随即被顶替的链上时，消息最终**落到新链**（重试重推 / 顶替后转移），
     且**只到一次**（幂等，不因重推而重复投递）。
  D2 同链重复不重推：已经交给**当前链**的重复发送不得再推（否则端侧收到两遍）。
  D3 可归因：派发失败在唯一出口打一条带 `reason=`（superseded/write_failed/offline）的日志，
     并计入 `/api/v1/diagnostics.dispatch_failures`；节点链抖动计入 `node_churn_60m`。

先红后绿：在未修的代码上，`D1` 会红 —— 首推失败后重试被 duplicate 分支吞掉，新链收不到任何
`deliver`，而响应却是 `delivered=true`（"静默丢弃"）。修好（顶替后转移到当前链重推 + 只用
「是否已交给当前链」判定 duplicate）后转绿。

本文件按 story 约定属于产品仓 `gw/hermeslink_gateway/tests/`（治理仓 ops/checks 的壳转发到这里）。
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from hermeslink_gateway.app import Gateway  # noqa: E402
from hermeslink_gateway.config import Settings  # noqa: E402
from hermeslink_gateway.hub import Hub, NodeLink  # noqa: E402

_RESULTS: list[bool] = []
NODE = "dispatch-supersede-node"
NODE2 = "dispatch-supersede-barrier"
PROFILE = "default"


def check(label: str, ok: bool, detail: str = "") -> None:
    _RESULTS.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f" — {detail}" if detail else ""), flush=True)


class FakeNodeWS:
    """A node socket. ``failing`` makes writes raise (half-open / superseded); ``barrier`` lets a
    test hold a write in flight until a supersede has happened."""

    def __init__(self, *, failing: bool = False, barrier: asyncio.Event | None = None) -> None:
        self.frames: list[dict] = []
        self.closed = False
        self.failing = failing
        self.barrier = barrier

    async def send_str(self, frame: str) -> None:
        if self.barrier is not None:
            await self.barrier.wait()
        # A frame written to a socket a reconnect has already closed raises here (real aiohttp
        # behaviour); a plain `failing` socket models a half-open write that never lands.
        if self.failing or self.closed:
            raise ConnectionResetError("write failed")
        self.frames.append(json.loads(frame))

    async def close(self, code: int = 1000, message: bytes = b"") -> None:
        self.closed = True


class FakeStore:
    """Minimal store for the send path: idempotent row insert + the target lookups."""

    def __init__(self) -> None:
        self.seq = 0
        self.rows: dict[str, dict] = {}

    async def add_app_message(self, node_id, profile, text, msg_id=None, **_kw):
        if msg_id and msg_id in self.rows:
            row = self.rows[msg_id]
            return {"seq": row["seq"], "msg_id": msg_id, "duplicate": True, "client_at_ms": None}
        self.seq += 1
        if msg_id:
            self.rows[msg_id] = {"seq": self.seq, "text": text}
        return {"seq": self.seq, "msg_id": msg_id, "duplicate": False, "client_at_ms": None}

    async def known_nodes(self):
        return [NODE, NODE2]

    async def profile_nodes(self, _profile):
        return [NODE]

    async def hashes_by_media_ids(self, _ids):
        return {}

    async def ensure_profile(self, *_a, **_k):
        return None

    async def stats(self):
        return {}


class Req:
    def __init__(self, body: dict) -> None:
        self._body = body
        self.headers: dict = {}
        self.can_read_body = True

    async def json(self) -> dict:
        return self._body


def _body(resp) -> dict:
    return json.loads(resp.body.decode()) if resp.body else {}


def _settings() -> Settings:
    env = Path(tempfile.mkdtemp(prefix="hl-dispatch-cfg-")) / "gateway.env"
    env.write_text("HERMESLINK_DB_URL=postgres://dispatch-selftest/local\n")
    return Settings(env_file=env)


async def _identity(_request):
    return {"kind": "legacy", "device_id": "gate"}


def _send(gateway: Gateway, *, msg_id: str, text: str, node: str = NODE):
    return gateway.handle_app_send(Req({
        "node": node, "profile": PROFILE, "text": text, "msg_id": msg_id,
    }))


def _delivers(ws: FakeNodeWS) -> list[dict]:
    return [f for f in ws.frames if f.get("op") == "deliver"]


async def d1_no_loss(gateway: Gateway, hub: Hub) -> None:
    """First dispatch dies on a socket that is superseded; the retry must land on the new link."""
    # Link A is the node's live link, but its writes fail (a reconnect is closing it / half-open).
    aws = FakeNodeWS(failing=True)
    a = NodeLink(NODE, aws, [PROFILE])
    await hub.register(a)

    r1 = _body(await _send(gateway, msg_id="m-1", text="能不能收到消息？"))
    check("D1 first dispatch over a dying link reports not-delivered", r1["delivered"] is False,
          f"delivered={r1.get('delivered')} queued={r1.get('queued')}")
    check("D1 nothing reached the dying link", _delivers(aws) == [], f"frames={aws.frames}")
    failures = getattr(gateway, "dispatch_failures", {})
    check("D1 the failure is attributed to a reason",
          failures.get("write_failed", 0) >= 1 or failures.get("superseded", 0) >= 1,
          f"dispatch_failures={failures}")

    # The node reconnects: new link B owns the node and reads normally.
    bws = FakeNodeWS()
    b = NodeLink(NODE, bws, [PROFILE])
    await hub.register(b)

    # The client's idempotent retry (same msg_id) must now be pushed to the live link.
    r2 = _body(await _send(gateway, msg_id="m-1", text="能不能收到消息？"))
    check("D1 the retry is recognised as the same row (duplicate, same seq)",
          r2["duplicate"] is True and r2["seq"] == r1["seq"], f"r2={r2}")
    sent = _delivers(bws)
    check("D1 retry is re-pushed to the superseding link (no silent loss)",
          len(sent) == 1 and sent[0].get("msg_id") == "m-1", f"delivers={sent}")
    check("D1 the retry reports delivered", r2["delivered"] is True, f"r2={r2}")

    # Idempotent: a third identical send is NOT pushed again (exactly once end to end).
    r3 = _body(await _send(gateway, msg_id="m-1", text="能不能收到消息？"))
    sent = _delivers(bws)
    check("D1 a further duplicate is not re-pushed (exactly once)", len(sent) == 1,
          f"delivers={len(sent)} r3={r3}")

    # D3: the churn of this node is readable as a per-node count.
    churn = hub.churn_counts(3600.0) if hasattr(hub, "churn_counts") else {}
    check("D3 the node's link churn is counted per node", churn.get(NODE, 0) >= 1,
          f"churn={churn}")


async def d2_supersede_mid_write(gateway: Gateway, hub: Hub) -> None:
    """A write held in flight when the socket is superseded transfers to the new link, once."""
    deliver = getattr(gateway, "_deliver_to_node", None)
    check("D2 the delivery path is a single re-resolving exit (_deliver_to_node)",
          callable(deliver), f"type={type(deliver).__name__}")
    if not callable(deliver):
        return
    gateway.dispatch_failures.clear()
    barrier = asyncio.Event()
    aws = FakeNodeWS(barrier=barrier)
    a = NodeLink(NODE2, aws, [PROFILE])
    await hub.register(a)

    task = asyncio.create_task(gateway._deliver_to_node(NODE2, 4242, {
        "op": "deliver", "seq": 4242, "msg_id": "m-2",
        "target": {"profile": PROFILE}, "text": "in flight",
    }))
    await asyncio.sleep(0.05)  # let the write reach the barrier, unsent
    bws = FakeNodeWS()
    b = NodeLink(NODE2, bws, [PROFILE])
    await hub.register(b)      # B supersedes A: A (and its socket) is closed
    barrier.set()              # A's in-flight write now fails on the closed socket

    delivered, reason = await task
    check("D2 a supersede during the write is retried on the new link, not dropped",
          delivered is True and reason == "delivered", f"delivered={delivered} reason={reason}")
    sent = _delivers(bws)
    check("D2 the in-flight frame landed on the new link exactly once",
          len(sent) == 1 and sent[0].get("seq") == 4242, f"delivers={sent}")
    check("D2 no frame leaked onto the superseded socket", _delivers(aws) == [],
          f"old_frames={aws.frames}")


async def d3_attribution(gateway: Gateway, hub: Hub) -> None:
    """Offline and supersede are named; a plain write fault is a different reason."""
    deliver = getattr(gateway, "_deliver_to_node", None)
    if not callable(deliver):
        check("D3 the delivery path is a single re-resolving exit (_deliver_to_node)", False,
              "missing — cannot attribute the failure")
        return
    # No link at all -> offline (a normal queued state, not a fault).
    delivered, reason = await deliver("never-linked-node", 1, {"op": "deliver"})
    check("D3 an unlinked node is reported as reason=offline (not a fault)",
          delivered is False and reason == "offline", f"delivered={delivered} reason={reason}")

    # Supersede under the write -> reason=superseded. Drive the log capture: the reason must be
    # visible without the client, so a lane console can read "it was our own reconnect".
    records: list[str] = []

    class _Cap(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record.getMessage())

    logger = logging.getLogger("hermeslink_gateway")
    handler = _Cap()
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    try:
        barrier = asyncio.Event()
        node3 = "dispatch-supersede-log"
        aws = FakeNodeWS(barrier=barrier)
        await hub.register(NodeLink(node3, aws, [PROFILE]))
        task = asyncio.create_task(gateway._deliver_to_node(node3, 7, {
            "op": "deliver", "seq": 7, "msg_id": "m-3", "target": {"profile": PROFILE}}))
        await asyncio.sleep(0.05)
        await hub.register(NodeLink(node3, FakeNodeWS(), [PROFILE]))
        barrier.set()
        await task
    finally:
        logger.removeHandler(handler)

    check("D3 the dispatch exit logs an attributed reason",
          any("reason=superseded" in m for m in records), f"log={records[-3:]}")
    failures = getattr(gateway, "dispatch_failures", {})
    check("D3 superseded dispatches are counted in dispatch_failures",
          failures.get("superseded", 0) >= 1, f"dispatch_failures={failures}")


async def main() -> int:
    gateway = Gateway(settings=_settings(), store=FakeStore(), hub=Hub())
    gateway._app_identity = _identity  # type: ignore[assignment]

    print("== dispatch_no_loss_on_supersede selftest ==")
    await d1_no_loss(gateway, gateway.hub)
    await d2_supersede_mid_write(gateway, gateway.hub)
    await d3_attribution(gateway, gateway.hub)

    failed = _RESULTS.count(False)
    print(f"fails={failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
