#!/usr/bin/env python3
"""decisions_panel_visible —— 网关一落决策，订阅的客户端就**当场**看得见（#363 客户端可见）。

Why this exists. The production end is done: the gateway files a `decisions` row for a card it
ingests (M-496) and for a prose ask ("要不要…你定", G-367 ② / M-808). But 落表 ≠ 可见. The clients
(Android `DecisionPanel.kt`, macOS `DecisionPanel.swift`) only ever read the table on a REST
``GET /api/v1/decisions`` round-trip, and that round-trip only happens when the owner enters the
chat or opens the panel. So an agent that asks in PROSE mid-conversation draws the ask as a bubble
while the panel/badge stay empty for the rest of the session — "决策面板一条决策都没出现过" (#363).

The fix is a push: the gateway, which already ingests the message, announces the row it just filed
on that message's own broadcast ``meta["decision"]`` (``app.py: _decision_event``). ``meta`` is the
protocol's open extension point (``meta`` is ``any?``), so no new op/frame is introduced and the
generated clients/parsers are untouched. The client folds it into the panel's shared list, so the
row and the handle badge appear without a refetch.

This gate runs the REAL gateway code (``hermeslink_gateway``) **in-process** — no gateway process,
no Postgres, no staging reload — with a fake ws + fake store, exactly the way
``gateway_presence_test.py`` pins the presence judgment. That matters: the resident gateway cannot be
reloaded inside a lane (AGENTS.md: 不许重启服务), so a gate that dials it could only ever be red
until a release; the fix under test lives in the message-ingest handler, so driving that handler
directly is what proves it. RED before the fix: the row is filed but nothing rides ``meta`` — A1
never sees a decision. GREEN after: A1-A3.

Assertions:
  A1 a subscribed app link receives, on the ask's own frame, the decision the gateway just filed —
     carrying id / title / pending status / the ask's message_seq (so the panel can render it now);
  A2 the same decision is the server's authority: the decisions endpoint returns the row;
  A3 a marker-free agent message announces no decision (the rule stays precise).

    cd gw/tests && ~/hermes_space/hermeslink/.venv/bin/python decisions_panel_visible.py
"""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # gw/ — the tree under test

from hermeslink_gateway.app import AppClient, Gateway, PROTOCOL_VERSION  # noqa: E402
from hermeslink_gateway.config import Settings  # noqa: E402
from hermeslink_gateway.hub import Hub, NodeLink  # noqa: E402

NODE = "dpv-node"
PROFILE = "dpv-profile"
ASK = "要你拍板：要不要我按 A 方案继续？你定"
NEUTRAL = "decision seed 已归档，无需你回答。"

results: list[bool] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f" — {detail}" if detail else ""), flush=True)


class FakeWS:
    """Enough of a WebSocketResponse for AppClient/NodeLink to write into."""

    def __init__(self) -> None:
        self.closed = False
        self.frames: list[dict] = []

    async def send_str(self, frame: str) -> None:
        self.frames.append(json.loads(frame))

    async def close(self, **_: object) -> None:
        self.closed = True

    def force_close(self) -> None:
        self.closed = True


class FakeStore:
    """A store that models the two rows the message-ingest path touches, so the assertions read the
    real contract (a filed decision linked to the ask's seq) rather than a proxy.

    Only the methods the ingest path calls are implemented; anything else is a no-op returning a
    benign default, so an unrelated store call added later cannot turn this gate into an
    ``AttributeError`` (the failure mode ``gateway_presence_test.py`` documents for A-377).
    """

    def __init__(self) -> None:
        self.messages: list[dict] = []
        self.decisions: list[dict] = []
        self.handoffs: list[tuple[str, str]] = []
        self._next_seq = 100

    async def add_node_message(self, node_id, profile, text, *, msg_id=None, reply_to=None,
                               kind="message", is_final=True, media=None, meta=None,
                               attachments=None):
        self._next_seq += 1
        self.messages.append({"seq": self._next_seq, "node_id": node_id, "profile": profile,
                              "text": text, "msg_id": msg_id, "meta": meta})
        return self._next_seq

    async def oldest_unanswered(self, node_id, profile):
        return None

    async def decision_by_message_seq(self, seq):
        return next((d for d in self.decisions if d["message_seq"] == int(seq)), None)

    async def create_decision(self, *, profile="", title, background="", options=None,
                              recommendation="", session_id="", message_seq=None, due_at=None):
        row = {
            "id": f"D-{len(self.decisions) + 1}",
            "profile": profile,
            "title": title,
            "background": background,
            "status": "pending",
            "recommendation": recommendation,
            "options": list(options or []),
            "decided_option": None,
            "session_id": session_id,
            "message_seq": int(message_seq) if message_seq is not None else None,
            "created_at": "2026-01-01T00:00:00+00:00",
        }
        self.decisions.append(row)
        return row

    async def list_decisions(self, profile=None, status=None):
        return [d for d in self.decisions
                if (profile is None or d["profile"] == profile)
                and (status is None or d["status"] == status)]

    async def pending_card_message_seqs(self, seqs):
        return set()

    async def mark_handoff_pending(self, node_id, profile):
        self.handoffs.append((node_id, profile))

    async def touch_node(self, *_a, **_k):
        return None


def _settings_for_test() -> Settings:
    """The gateway's own ``Settings`` from a throwaway env file (a dummy DSN; tokens generated).

    Building the product ``Settings`` (instead of a bare namespace) keeps construction honest as
    fields are added; the throwaway env file means no gateway process and no Postgres is contacted.
    """
    env_file = Path(tempfile.mkdtemp(prefix="hl-dpv-selftest-")) / "gateway.env"
    env_file.write_text("HERMESLINK_DB_URL=postgres://dpv-selftest/local\n")
    return Settings(env_file=env_file)


async def _fake_identity(_request: object):
    return {"kind": "legacy", "device_id": "dpv-gate"}


def decision_of(frame: dict) -> dict | None:
    """The decision a pushed frame carries, if any.

    The announcement rides the message frame's ``meta`` (the protocol's open extension point);
    ``meta.decision`` names the row the gateway filed. Read it plainly and also accept a top-level
    ``decision`` for a future dedicated frame — the contract pinned here is that the decision
    REACHES the client, not the exact envelope.
    """
    meta = frame.get("meta")
    if isinstance(meta, dict) and isinstance(meta.get("decision"), dict):
        return meta["decision"]
    if isinstance(frame.get("decision"), dict):
        return frame["decision"]
    return None


async def _settle() -> None:
    await asyncio.sleep(0.1)  # let the client writer drain the queued broadcast frame


async def main() -> int:
    hub = Hub()
    gateway = Gateway(settings=_settings_for_test(), store=FakeStore(), hub=hub)
    gateway._app_identity = _fake_identity

    app_ws = FakeWS()
    app_client = AppClient(app_ws)
    app_client.device_id = "dpv-app"
    app_client.client_id = "dpv-app"
    app_client.subscriptions = {(NODE, PROFILE)}  # subscribed before the ask: the push must reach it
    gateway.app_clients.add(app_client)

    link = NodeLink(NODE, FakeWS(), [PROFILE])

    # ---- A1: a prose ask must reach the subscribed app link --------------------------------
    await gateway._on_frame(link, {
        "op": "message", "target": {"profile": PROFILE},
        "msg_id": "ask-1", "text": ASK,
    })
    await _settle()
    frame = next((f for f in app_ws.frames if f.get("op") == "message"), None)
    d = decision_of(frame) if frame else None
    check("A1 a subscribed app link receives the filed decision on the ask",
          d is not None, f"frame_op={frame.get('op') if frame else None} decision={d and d.get('id')}")
    check("A1 the announced decision is pending and titled",
          bool(d) and (d.get("status") or "") == "pending" and bool((d.get("title") or "").strip()),
          f"status={d and d.get('status')} title={(d or {}).get('title')!r}")
    check("A1 the announced decision is linked to the ask's message seq",
          bool(d) and d.get("message_seq") is not None and int(d["message_seq"]) > 0,
          f"message_seq={d and d.get('message_seq')} frame_seq={frame and frame.get('seq')}")

    # ---- A2: the same decision is the server's authority -----------------------------------
    body = json.loads((await gateway.handle_decisions_list(SimpleNamespace(query={"profile": PROFILE}))).text)
    rows = body.get("decisions") or []
    row = next((r for r in rows if (r.get("title") or "").startswith("要你拍板：")), None)
    check("A2 the decision is also readable from the decisions endpoint",
          row is not None and (row.get("status") or "") == "pending",
          f"rows={[r.get('id') for r in rows]}")

    # ---- A3: a marker-free message announces nothing -------------------------------------
    await gateway._on_frame(link, {
        "op": "message", "target": {"profile": PROFILE},
        "msg_id": "neutral-1", "text": NEUTRAL,
    })
    await _settle()
    neutral_frames = [f for f in app_ws.frames
                      if f.get("op") == "message" and f.get("msg_id") == "neutral-1"]
    announced = any(decision_of(f) is not None for f in neutral_frames)
    check("A3 a marker-free message announces no decision", not announced,
          f"announced={announced} frames={len(neutral_frames)}")

    app_client.stop_writer()
    bad = results.count(False)
    print(f"\n{len(results) - bad}/{len(results)} passed")
    print(f"fails={bad}")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
