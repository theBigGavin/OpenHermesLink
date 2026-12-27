#!/usr/bin/env python3
"""decision_producer E2E —— the node files a decision, the panel endpoint returns it (M-496/G-367).

`decision_producer_selftest.py` pins the producer's *shape* against a FakeStore: the frame contract,
the link by message seq, idempotency, and the flip on answer. It proves the gateway logic but not
that a real node→gateway→Postgres→`GET /api/v1/decisions` chain works. #363's root cause was
"nothing on the real path ever writes the decisions table", so the story's completion is
"生产端落表 + 面板读表 + **端到端读数**" — this gate is the last word.

No fake store and no direct SQL for the assertion: a real node socket talks to the staging gateway
(the one that serves 9890, hard-guarded by `devhost.require_staging`), the frame is built by the
plugin's OWN `plugin/hermeslink/choices.py:decision_frame` (loaded standalone, no Hermes core), and
the readback is the panel's own HTTP endpoint.

  H1 an approval card + the plugin's `op=decision` frame are filed; while the card is still pending
     the endpoint HIDES the card-backed row (the client's card merge already shows it — no duplicate);
  H2 re-sending the same card does not file a second decision (the link is idempotent);
  H3 answering the approval card flips the row to `decided` and the endpoint then returns it, linked
     to the card's message seq;
  H4 an agent `offer_choices` card (op=card) + decision frame does the same via `card.resolved`.

Run (this repo's venv; app token from the staging env file, or `HERMESLINK_APP_TOKEN` in the env):

    cd gw/tests && ~/hermes_space/hermeslink/.venv/bin/python decision_producer_live_test.py

RED before M-438: H1 finds no `op=decision` handler and the row never lands (the endpoint stays
empty even after the card is answered).
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import sys
import time
import uuid
from pathlib import Path

import aiohttp

import devhost

BASE = devhost.gw_base().rstrip("/")
RUN = str(int(time.time()))
NODE = f"dpe-node-{RUN}"
PROFILE = f"dpe-{RUN}"

# Tokens / DSN come from the same files the other gateway tests read, prod path last-wins only when
# the staging file is absent (a sandbox that did not export the staging env). Never printed.
_ENV_PATHS = [
    Path("/home/user/.hermes/hermeslink-gw.env"),
    Path("/home/user/.hermes/hermeslink-gw-staging.env"),
]
_REPO = Path(__file__).resolve().parents[2]

results: list[bool] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f" — {detail}" if detail else ""), flush=True)


def env() -> dict:
    """Gateway settings: files first, then HERMESLINK_* from the process environment (highest)."""
    data: dict[str, str] = {}
    override = os.environ.get("HERMESLINK_GW_ENV")
    paths = list(_ENV_PATHS) + ([Path(override).expanduser()] if override else [])
    for path in paths:
        try:
            for line in path.read_text().splitlines():
                line = line.strip()
                if line.startswith("HERMESLINK_") and "=" in line:
                    k, v = line.split("=", 1)
                    data[k] = v.strip()
        except OSError:
            continue
    data.update({k: v for k, v in os.environ.items() if k.startswith("HERMESLINK_")})
    return data


def load_decision_frame():
    """The plugin's own frame builder, loaded by path (no Hermes core on a bare box)."""
    path = _REPO / "plugin" / "hermeslink" / "choices.py"
    spec = importlib.util.spec_from_file_location("dpe_choices", path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod.decision_frame


async def recv_op(ws, want, timeout=10, match=None):
    """Next frame whose op is in `want` (and passes `match`); skips the interleaved acks/presence."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    last = None
    while loop.time() < deadline:
        try:
            msg = await asyncio.wait_for(ws.receive(), max(0.05, deadline - loop.time()))
        except asyncio.TimeoutError:
            break
        try:
            frame = json.loads(msg.data)
        except Exception:  # noqa: BLE001 - binary/ping frames are not what we match on
            continue
        last = frame
        if frame.get("op") in want and (match is None or match(frame)):
            return frame
    raise TimeoutError(f"wanted {want}, last frame: {str(last)[:200]}")


async def panel_rows(session, headers) -> list[dict] | None:
    async with session.get(f"{BASE}/api/v1/decisions", params={"profile": PROFILE},
                           headers=headers) as r:
        body = await r.json()
    return (body or {}).get("decisions") if r.status == 200 else None


async def main() -> int:
    cfg = env()
    token = cfg.get("HERMESLINK_APP_TOKEN", "")
    if not token:
        print("FAIL  no HERMESLINK_APP_TOKEN (point HERMESLINK_GW_ENV at a gateway env file)")
        return 1
    # `devhost.node_credential` reads the same token; hand it the one we resolved so a sandbox that
    # only bound the prod env file still mints a node credential against the staging base.
    os.environ.setdefault("HERMESLINK_APP_TOKEN", token)
    auth = {"Authorization": f"Bearer {token}"}
    json_auth = {**auth, "Content-Type": "application/json"}

    build = load_decision_frame()
    node_tok = devhost.node_credential(NODE)

    appr_card = uuid.uuid4().hex[:16]
    appr_session = f"sk-{appr_card}"
    choice_card = uuid.uuid4().hex[:16]
    APPROVE, PICK = "once", "Ship it"

    async with aiohttp.ClientSession() as session:
        ws = await session.ws_connect(
            BASE.replace("http", "ws") + "/node",
            headers={"Authorization": f"Bearer {node_tok}"}, heartbeat=30,
        )
        await ws.send_str(json.dumps({
            "op": "hello", "protocol": 1, "node": NODE,
            "profiles": [PROFILE], "since_seq": 0,
        }))
        ack = await recv_op(ws, {"hello.ack"})
        check("node handshake", ack.get("op") == "hello.ack", str(ack.get("op")))

        # ---- H1: an approval card + the plugin's decision frame -------------------------------
        await ws.send_str(json.dumps({
            "op": "approval", "target": {"profile": PROFILE}, "card_id": appr_card,
            "msg_id": appr_card, "session_key": appr_session, "subkind": "exec",
            "expires_at_ms": int((time.time() + 600) * 1000),
            "command": f"echo {RUN}", "description": f"E2E approval {RUN}",
            "text": "Approve running this command?", "smart_denied": False,
            "actions": [{"label": "Approve once", "choice": "once", "style": "primary"},
                        {"label": "Deny", "choice": "deny", "style": "danger"}],
        }))
        # Exactly what the plugin's `_announce_decision` sends after writing the card.
        await ws.send_str(json.dumps(build(
            profile=PROFILE, card_kind="approval", card_id=appr_card,
            title=f"E2E approval {RUN}", background="needs a yes",
            options=[{"value": "once", "label": "Approve once"}],
        )))
        # Re-send the SAME card + decision: the link is idempotent, so no second row.
        await asyncio.sleep(0.4)
        await ws.send_str(json.dumps(build(
            profile=PROFILE, card_kind="approval", card_id=appr_card,
            title=f"E2E approval {RUN}", options=[{"value": "once", "label": "Approve once"}],
        )))
        await asyncio.sleep(0.6)

        # H1: while the card is pending the endpoint hides the card-backed row (client merge shows it).
        pending_rows = await panel_rows(session, auth)
        check("H1 a pending card-backed decision is hidden from /api/v1/decisions",
              pending_rows == [], f"rows={pending_rows}")

        # ---- H3: answer the approval; the row appears, decided and linked ----------------------
        async with session.post(f"{BASE}/api/v1/approval", headers=json_auth,
                                json={"card_id": appr_card, "choice": APPROVE}) as r:
            check("H3 approval tap forwarded (200)", r.status == 200, f"status={r.status}")
        resolve = await recv_op(ws, {"approval.resolve"}, match=lambda f: f.get("card_id") == appr_card)
        check("H3 node receives approval.resolve", resolve.get("choice") == APPROVE, str(resolve))
        await ws.send_str(json.dumps({
            "op": "approval.resolved", "card_id": appr_card, "session_key": appr_session,
            "choice": APPROVE, "resolved": 1, "result_text": "approved",
        }))
        # The gateway marks the card resolved and flips the decision in two statements, so a poll
        # landing in between sees the row still `pending`; wait for the terminal state, not merely
        # for the row to appear (that in-between read is a different, smaller question).
        row = None
        deadline = time.time() + 10.0
        while time.time() < deadline:
            rows = await panel_rows(session, auth) or []
            row = next((x for x in rows if x.get("title") == f"E2E approval {RUN}"), None)
            if row and row.get("status") == "decided":
                break
            await asyncio.sleep(0.5)
        check("H3 the decided row is returned after the card is answered",
              row is not None, f"rows={await panel_rows(session, auth)}")
        if row:
            check("H3 the row is decided with the chosen option",
                  row.get("status") == "decided" and row.get("decided_option") == APPROVE,
                  f"status={row.get('status')} option={row.get('decided_option')}")
            check("H3 the row is linked to the card's message seq (not a manual insert)",
                  row.get("message_seq") is not None, f"message_seq={row.get('message_seq')}")
            check("H2 re-sending the same card filed exactly one decision (newest is ours)",
                  sum(1 for x in (await panel_rows(session, auth) or [])
                      if x.get("title") == f"E2E approval {RUN}") == 1,
                  f"rows={[x.get('id') for x in (await panel_rows(session, auth) or [])]}")

        # ---- H4: an agent offer_choices card + decision frame ---------------------------------
        await ws.send_str(json.dumps({
            "op": "card", "target": {"profile": PROFILE}, "card_id": choice_card,
            "subkind": "choice", "title": f"E2E choice {RUN}", "text": "A or B?",
            "options": [{"value": PICK, "label": PICK}, {"value": "Hold", "label": "Hold"}],
        }))
        await ws.send_str(json.dumps(build(
            profile=PROFILE, card_kind="card", card_id=choice_card,
            title=f"E2E choice {RUN}", options=[{"value": PICK, "label": PICK}],
        )))
        await asyncio.sleep(0.6)

        async with session.post(f"{BASE}/api/v1/card", headers=json_auth,
                                json={"card_id": choice_card, "value": PICK}) as r:
            check("H4 choice tap accepted (200)", r.status == 200, f"status={r.status}")
        cresolve = await recv_op(ws, {"card.resolve"}, match=lambda f: f.get("card_id") == choice_card)
        check("H4 node receives card.resolve", cresolve.get("value") == PICK, str(cresolve))
        await ws.send_str(json.dumps({
            "op": "card.resolved", "card_id": choice_card, "value": PICK, "ok": True,
            "result_text": "picked",
        }))
        crow = None
        deadline = time.time() + 10.0
        while time.time() < deadline:
            rows = await panel_rows(session, auth) or []
            crow = next((x for x in rows if x.get("title") == f"E2E choice {RUN}"), None)
            if crow and crow.get("status") == "decided":
                break
            await asyncio.sleep(0.5)
        check("H4 the answered choice decision is returned and decided",
              crow is not None and crow.get("status") == "decided"
              and crow.get("decided_option") == PICK,
              f"row={crow}")

        await ws.close()

    # Best-effort cleanup of this run's rows. A missing/foreign DSN must not fail the gate.
    dsn = cfg.get("HERMESLINK_DB_URL")
    if dsn:
        try:
            import asyncpg  # noqa: PLC0415

            conn = await asyncpg.connect(dsn)
            try:
                await conn.execute("DELETE FROM decisions WHERE profile = $1", PROFILE)
                await conn.execute("DELETE FROM messages WHERE node_id = $1", NODE)
                await conn.execute("DELETE FROM nodes WHERE node_id = $1", NODE)
            finally:
                await conn.close()
            print(f"cleanup: removed fixture rows for {PROFILE}", flush=True)
        except Exception as exc:  # noqa: BLE001 - cleanup is not what is under test
            print(f"cleanup skipped: {exc}", flush=True)

    bad = results.count(False)
    print(f"\n{len(results) - bad}/{len(results)} passed")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
