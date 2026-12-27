#!/usr/bin/env python3
"""decision_producer —— the node files the owner decision its card stands for (G-367 / M-438).

#363's root cause was that **nothing on the real path ever wrote the `decisions` table**: only an
explicit `POST /api/v1/decisions` (the coordinator's `ask_decision.sh`) inserted a row, so the
panel stayed empty while approvals and choice cards sat in `messages`. This gate pins the producer
the plugin+gateway now ship:

  A. the plugin's `op=decision` frame shape (pure, loaded without the Hermes core);
  B. the gateway files a decision for that frame, **linked to the card's message seq**;
  C. a reconnect re-send of the same card does NOT file a second decision (idempotent);
  D. answering the approval card flips the linked decision to 已决策;
  E. answering a choice card flips it too;
  F. reverse: a plain `op=card` (a model picker — a UI control, not an owner decision) files
     nothing, so the panel is not polluted;
  H. M-496: the GATEWAY is the production end — *ingesting the card itself* (an `op=approval`,
     or an `op=card` chooser) files the decision, with no `op=decision` frame from the node.
     `op=decision` (B..E) is kept for nodes that still speak it; both share one idempotency key.

Run (this repo's .venv):

    .venv/bin/python gw/hermeslink_gateway/tests/decision_producer_selftest.py

RED before the change: B/C/D/E fail (no `op=decision` handler, no flip), and H fails (the gateway
did not file on ingest). The frame-shape part A also fails while `choices.decision_frame` does not
exist.
"""

from __future__ import annotations

import importlib.util
import os
import sys
import tempfile
from pathlib import Path

# MEDIA_DIR is read at import time; point it at a throwaway dir before importing the package.
_TMP_MEDIA = tempfile.mkdtemp(prefix="hl-decision-producer-")
os.environ["HERMESLINK_MEDIA_DIR"] = _TMP_MEDIA

_ROOT = Path(__file__).resolve().parents[2]
_REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(_ROOT))

from hermeslink_gateway.app import Gateway  # noqa: E402
from hermeslink_gateway.config import Settings  # noqa: E402
from hermeslink_gateway import decision_merge  # noqa: E402

_RESULTS: list[bool] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    _RESULTS.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f" — {detail}" if detail else ""), flush=True)


def _settings() -> Settings:
    env_file = Path(tempfile.mkdtemp(prefix="hl-decision-producer-cfg-")) / "gateway.env"
    env_file.write_text("HERMESLINK_DB_URL=postgres://decision-producer-selftest/local\n")
    return Settings(env_file=env_file)


def _load_choices():
    """Load `plugin/hermeslink/choices.py` standalone.

    The package `__init__` imports the adapter, which pulls the Hermes core — not available on a
    bare box. `choices.py` imports only the stdlib at module level, so loading it by path keeps the
    frame contract testable here.
    """
    path = _REPO / "plugin" / "hermeslink" / "choices.py"
    spec = importlib.util.spec_from_file_location("hl_choices_standalone", path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


class FakeLink:
    def __init__(self, node_id: str = "selftest-node", profiles=("default",)) -> None:
        self.node_id = node_id
        self.profiles = list(profiles)
        self.sent: list[dict] = []

    async def send(self, frame: dict) -> bool:
        self.sent.append(frame)
        return True


class FakeStore:
    """Records the decision writes and serves the card lookups the handlers need."""

    def __init__(self) -> None:
        self.cards: dict[str, dict] = {}          # msg_id -> {seq, kind, profile, node_id}
        self.decisions: dict[str, dict] = {}       # id -> row
        self.created: list[dict] = []
        self.flips: list[tuple] = []
        self._seq = 100
        self._did = 0

    async def node_message_seq(self, node_id: str, msg_id: str, kind: str):
        row = self.cards.get(msg_id)
        if row and row.get("kind") == kind and row.get("node_id") == node_id:
            return row["seq"]
        return None

    async def decision_by_message_seq(self, seq: int):
        for row in self.decisions.values():
            if row.get("message_seq") == seq:
                return row
        return None

    async def create_decision(self, *, profile="", title="", background="", options=None,
                              recommendation="", session_id="", message_seq=None, due_at=None):
        self._did += 1
        row = {"id": f"D-{self._did}", "profile": profile, "title": title,
               "background": background, "options": list(options or []),
               "recommendation": recommendation, "session_id": session_id,
               "message_seq": message_seq, "status": "pending"}
        self.decisions[row["id"]] = row
        self.created.append(row)
        return row

    async def decide_decision_by_message_seq(self, seq: int, option: str, note: str = ""):
        self.flips.append((seq, option, note))
        for row in self.decisions.values():
            if row.get("message_seq") == seq and row.get("status") == "pending":
                row["status"] = "decided"
                row["decided_option"] = option
                return row
        return None

    # --- rows the card/approval resolution paths read back -------------------------------
    async def add_node_message(self, node_id, profile, text, *, msg_id=None, kind="message", **kw):
        # Dedupe by msg_id like the real store: a re-sent frame keeps its original seq, which is
        # what makes the "re-send files no second decision" assertions prove idempotency rather
        # than pass by accident on a fresh seq.
        if msg_id and msg_id in self.cards:
            return self.cards[msg_id]["seq"]
        self._seq += 1
        if msg_id:
            self.cards[msg_id] = {"seq": self._seq, "kind": kind, "profile": profile,
                                  "node_id": node_id}
        return self._seq

    async def supersede_cards(self, *a, **k):
        return []

    async def card_by_id(self, card_id: str):
        row = self.cards.get(card_id)
        if not row or row.get("kind") != "card":
            return None
        return {"seq": row["seq"], "node_id": row["node_id"], "profile": row["profile"],
                "meta": {"card_id": card_id}, "text": "", "msg_id": card_id, "attachments": None}

    async def card_mark_resolved(self, seq, value, ok, result_text):
        self.flips.append(("card_mark_resolved", seq, value))

    async def approval_mark_resolved(self, seq, choice, resolved, result_text=""):
        self.flips.append(("approval_mark_resolved", seq, choice))

    async def message_row_by_seq(self, seq: int):
        for cid, row in self.cards.items():
            if row["seq"] == seq:
                return {"seq": seq, "node_id": row["node_id"], "profile": row["profile"],
                        "kind": row["kind"], "meta": {"card_id": cid}, "text": "",
                        "msg_id": cid, "attachments": None, "created_at": None}
        return None


async def main() -> int:
    # ---- A. the plugin's frame contract (loaded without the Hermes core) ------------------
    choices = _load_choices()
    build = getattr(choices, "decision_frame", None)
    check("A choices.decision_frame exists (the plugin's decision frame builder)",
          callable(build))
    if not callable(build):
        print("\n0/%d passed" % len(_RESULTS))
        return 1
    frame = build(
        profile="default", card_kind="approval", card_id="c-1", title="Run it?",
        background="needs a yes", options=[{"value": "once", "label": "Approve"}],
    )
    check("A op=decision frame carries the op, target profile, card id and kind",
          frame.get("op") == "decision" and frame["target"]["profile"] == "default"
          and frame.get("card_id") == "c-1" and frame.get("card_kind") == "approval",
          str(frame))
    check("A the frame keeps the title/background/options the panel renders",
          frame.get("title") == "Run it?" and frame.get("background") == "needs a yes"
          and frame["options"][0]["value"] == "once", str(frame))
    bad = build(profile="p", card_kind="model", card_id="m", title="x")
    check("A an unknown card kind falls back to 'card' (never a stray kind on the wire)",
          bad.get("card_kind") == "card", str(bad.get("card_kind")))

    # ---- B..F. the gateway producer ------------------------------------------------------
    gateway = Gateway(settings=_settings(), store=FakeStore())
    store: FakeStore = gateway.store
    link = FakeLink()
    # Seed the two card rows the node would already have stored (card frame processed first).
    await store.add_node_message(link.node_id, "default", "", msg_id="c-appr", kind="approval")
    await store.add_node_message(link.node_id, "default", "pick", msg_id="c-choice", kind="card")

    # B. an approval decision links to the card's message seq.
    await gateway._on_frame(link, {
        "op": "decision", "target": {"profile": "default"}, "card_kind": "approval",
        "card_id": "c-appr", "title": "Run the migration?", "background": "prod db",
        "options": [{"value": "once", "label": "Approve"}],
    })
    check("B a node decision is filed (no human ran ask_decision.sh)", len(store.created) == 1,
          f"created={store.created}")
    filed = store.created[0] if store.created else {}
    appr_seq = store.cards["c-appr"]["seq"]
    check("B the filed decision links to the card's message seq",
          filed.get("message_seq") == appr_seq, f"link={filed.get('message_seq')} card={appr_seq}")
    check("B the decision is filed under the card's profile",
          filed.get("profile") == "default" and filed.get("title") == "Run the migration?",
          f"profile={filed.get('profile')} title={filed.get('title')}")

    # C. a reconnect re-send of the SAME card must not file a second decision.
    await gateway._on_frame(link, {
        "op": "decision", "target": {"profile": "default"}, "card_kind": "approval",
        "card_id": "c-appr", "title": "Run the migration?",
    })
    check("C re-sending the same card does not double-file the decision",
          len(store.created) == 1, f"created={len(store.created)}")

    # F. a plain card (a model picker — a UI control) files NO decision.
    await gateway._on_frame(link, {
        "op": "card", "target": {"profile": "default"}, "card_id": "c-picker", "subkind": "model",
        "title": "Choose a model", "text": "", "options": [], "payload": {}, "session_key": "s",
    })
    check("F a model-picker card files no decision (panel not polluted)",
          len(store.created) == 1, f"created={len(store.created)}")

    # D. answering the approval card flips the linked decision.
    store.flips.clear()
    await gateway._apply_approval_resolution(
        {"seq": appr_seq, "profile": "default", "node_id": link.node_id,
         "meta": {"card_id": "c-appr"}},
        "once", "once", 1, "approved",
    )
    check("D answering the approval flips the linked decision",
          any(f[:2] == (appr_seq, "once") for f in store.flips if f and f[0] != "approval_mark_resolved"),
          f"flips={store.flips}")
    check("D the decision row is now decided",
          store.decisions["D-1"]["status"] == "decided"
          and store.decisions["D-1"]["decided_option"] == "once",
          str(store.decisions["D-1"]))

    # E. answering a choice card flips its decision too.
    await gateway._on_frame(link, {
        "op": "decision", "target": {"profile": "default"}, "card_kind": "card",
        "card_id": "c-choice", "title": "A or B?", "options": [{"value": "A", "label": "A"}],
    })
    choice_seq = store.cards["c-choice"]["seq"]
    store.flips.clear()
    await gateway._on_frame(link, {
        "op": "card.resolved", "card_id": "c-choice", "value": "A", "ok": True, "result_text": "",
    })
    check("E answering the choice card flips its decision",
          any(f[:2] == (choice_seq, "A") for f in store.flips if f and f[0] != "card_mark_resolved"),
          f"flips={store.flips}")
    check("E the choice decision row is now decided",
          any(r["status"] == "decided" and r.get("decided_option") == "A"
              for r in store.decisions.values()),
          str(list(store.decisions.values())))

    # G. the panel merge: a decision a STILL-PENDING card stands for is hidden (the client's card
    #    merge already shows it once), and appears as the single row once the card is answered.
    plain = {"id": "D-x", "title": "manual", "message_seq": None, "status": "pending"}
    backed = {"id": "D-y", "title": "from a card", "message_seq": 42, "status": "pending"}
    visible = decision_merge.panel_decisions([plain, backed], {42})
    ids = [r["id"] for r in visible]
    check("G a pending card-backed decision is hidden from /api/v1/decisions",
          "D-y" not in ids and "D-x" in ids, str(ids))
    check("G once the card is no longer pending the decision is returned",
          [r["id"] for r in decision_merge.panel_decisions([plain, backed], set())] == ["D-x", "D-y"])
    again = [r["id"] for r in decision_merge.panel_decisions([plain, backed], {42})]
    check("G same input, same output (deterministic)", again == ids)

    # H. M-496: the GATEWAY is the production end. Ingesting the card itself files the decision —
    #    no `op=decision` frame from the node is required (that was M-438's shape, and it left the
    #    table empty whenever the node skipped the second frame). This is the path that makes the
    #    panel read a table the gateway wrote, not one a human inserted or the plugin had to
    #    remember to announce.
    appr_ingest = "c-appr-ingest"
    appr_frame = {
        "op": "approval", "target": {"profile": "default"}, "card_id": appr_ingest,
        "msg_id": appr_ingest, "session_key": "sk-ingest", "subkind": "exec",
        "description": "Ingested approval", "command": "echo selftest", "text": "approve?",
        "actions": [{"label": "Approve", "choice": "once"}, {"label": "Deny", "choice": "deny"}],
    }
    await gateway._on_frame(link, appr_frame)
    ingested = [r for r in store.created if r["title"] == "Ingested approval"]
    check("H an ingested approval files a decision with NO op=decision frame",
          len(ingested) == 1, f"created={[r['title'] for r in store.created]}")
    if ingested:
        appr_ingest_seq = store.cards[appr_ingest]["seq"]
        check("H the ingested decision links to the card's message seq",
              ingested[0]["message_seq"] == appr_ingest_seq,
              f"link={ingested[0]['message_seq']} card={appr_ingest_seq}")
    # A reconnect re-send of the approval must not file a second decision (same seq → idempotent).
    await gateway._on_frame(link, appr_frame)
    check("H re-sending the ingested approval files no second decision",
          len([r for r in store.created if r["title"] == "Ingested approval"]) == 1,
          f"created={[r['title'] for r in store.created]}")

    # A pick-one card (offer_choices) files too; a model picker does not (a UI control, not a call).
    await gateway._on_frame(link, {
        "op": "card", "target": {"profile": "default"}, "card_id": "c-choice-ingest",
        "subkind": "choice", "title": "Ingested choice", "text": "A or B?",
        "options": [{"value": "A", "label": "A"}], "payload": {}, "session_key": "",
    })
    check("H an ingested choice card files a decision (no op=decision frame)",
          any(r["title"] == "Ingested choice" for r in store.created),
          f"created={[r['title'] for r in store.created]}")
    before_picker = len(store.created)
    await gateway._on_frame(link, {
        "op": "card", "target": {"profile": "default"}, "card_id": "c-picker-ingest",
        "subkind": "model", "title": "Pick a model", "text": "", "options": [],
        "payload": {}, "session_key": "sk-model",
    })
    check("H an ingested model picker files no decision",
          len(store.created) == before_picker,
          f"created={[r['title'] for r in store.created]}")

    # I. G-367 ②: a node PROSE ask — no card, no op=decision frame — files a decision on ingest.
    #    RED before this change: the message was stored and pushed, but nothing wrote the table, so
    #    the panel stayed empty (#363). The gateway is the production end (it already ingests every
    #    node message), mirroring M-496's rule for cards.
    ask_frame = {"op": "message", "target": {"profile": "default"}, "msg_id": "ask-1",
                 "text": "这个方案要不要我继续？你定"}
    await gateway._on_frame(link, ask_frame)
    ask_seq = store.cards["ask-1"]["seq"]
    ask_rows = [r for r in store.created if r["message_seq"] == ask_seq]
    check("I a node prose ask files a decision on ingest (no card, no op=decision frame)",
          len(ask_rows) == 1, f"created={[r['title'] for r in store.created]}")
    if ask_rows:
        check("I the prose decision links to the ask's message seq",
              ask_rows[0]["message_seq"] == ask_seq, f"link={ask_rows[0]['message_seq']} ask={ask_seq}")
        check("I the prose decision title is the ask itself, not a generic label",
              str(ask_rows[0]["title"]).startswith("这个方案要不要我继续"), str(ask_rows[0]["title"]))
    await gateway._on_frame(link, ask_frame)
    check("I re-sending the same ask files no second decision (idempotent on the seq)",
          len([r for r in store.created if r["message_seq"] == ask_seq]) == 1,
          f"created={[r['title'] for r in store.created]}")

    # J. The negative control: a plain node message with no marker files nothing, so the rule is
    #    precise (it is not "every node message becomes a decision").
    neutral_frame = {"op": "message", "target": {"profile": "default"}, "msg_id": "neutral-1",
                     "text": "这条已归档，无需你回答。"}
    await gateway._on_frame(link, neutral_frame)
    neutral_seq = store.cards["neutral-1"]["seq"]
    check("J a neutral node message files no decision (marker required)",
          not [r for r in store.created if r["message_seq"] == neutral_seq],
          f"created={[r['title'] for r in store.created]}")

    # K. G-367 ③: an owner reply to the ask flips the linked decision (answering in the chat moves
    #    the row, not only a tap in the panel).
    flipped = await gateway._flip_decision_on_reply(
        node_id=link.node_id, profile="default", reply_to="ask-1", text="继续吧")
    check("K an owner reply to the ask flips the linked decision",
          flipped is not None and flipped.get("status") == "decided", str(flipped))
    check("K the flipped decision records the reply as the option",
          bool(flipped) and flipped.get("decided_option") == "继续吧",
          str(flipped and flipped.get("decided_option")))
    unrelated = await gateway._flip_decision_on_reply(
        node_id=link.node_id, profile="default", reply_to="no-such-msg", text="x")
    check("K a reply to an unrelated message flips nothing",
          unrelated is None, str(unrelated))

    # P. the pure marker rule (the story's own phrasing class), so the wire never over-fires.
    from hermeslink_gateway import prose_ask  # noqa: PLC0415 - pure module, loaded for its rule
    check("P prose_ask.is_ask matches the story's markers (要你拍板 / 要不要 / 你定)",
          prose_ask.is_ask("这事要你拍板") and prose_ask.is_ask("要不要我继续？")
          and prose_ask.is_ask("你来定"), "markers")
    check("P prose_ask.is_ask ignores ordinary prose (no marker, no decision)",
          not prose_ask.is_ask("已归档，无需你回答。") and not prose_ask.is_ask(""),
          "prose")
    check("P prose_ask.title_for strips the leading markdown marker and caps the length",
          prose_ask.title_for("# 要不要继续？") == "要不要继续？"
          and len(prose_ask.title_for("要不要" * 100)) <= prose_ask.MAX_TITLE_CHARS,
          f"len={len(prose_ask.title_for('要不要' * 100))}")

    bad_n = _RESULTS.count(False)
    print(f"\n{len(_RESULTS) - bad_n}/{len(_RESULTS)} passed")
    print(f"fails={bad_n}")
    return 0 if bad_n == 0 else 1


if __name__ == "__main__":
    import asyncio

    sys.exit(asyncio.run(main()))
