#!/usr/bin/env python3
"""Decisions panel REST API (P-1): create → list → decide → defer → 404.

The decision record is a first-class row on the server (``decisions`` table) rather than a
message the agent happens to send: the user can come back to it, the panel can list it, and a
tap records who decided what and when. This gate drives the four endpoints over HTTP exactly the
way the app does, with no device and no direct SQL for the happy path.

    cd gw/tests && ~/hermes_space/hermeslink/.venv/bin/python decisions_api_test.py

Connection follows the other gateway tests: ``HERMESLINK_GW_BASE`` (default
``http://127.0.0.1:9890``) and the app token from the gateway env file (``HERMESLINK_GW_ENV`` /
the two deployment paths), with ``HERMESLINK_APP_TOKEN`` in the process environment taking
precedence. Cleanup deletes only the rows this run created (unique profile), and only when
``HERMESLINK_DB_URL`` is available.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import time
from pathlib import Path

import devhost  # 硬护栏：导入即拒绝指向生产的 base
import aiohttp

BASE = devhost.gw_base().rstrip("/")
RUN = str(int(time.time() * 1000))
PROFILE = f"decision-gate-{RUN}"
# The create path is idempotent on `message_seq` (one seq → one row; the seq a card's message owns).
# Real seqs come from `messages.seq`, a global BIGSERIAL, so they are unique across every
# conversation. A fixed constant here is NOT unique: the shared staging DB keeps rows from earlier
# runs of this very gate (cleanup only reaches them when the gateway env file is readable), and the
# idempotency lookup then hands back a foreign row (200 + status=decided) instead of filing ours.
# Model the real contract — a fresh seq per run, and never one a real message could already own
# (BIGSERIAL is always >= 1, so a negative value can never collide with a live message).
MESSAGE_SEQ = -int(RUN)

results: list[bool] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f" — {detail}" if detail else ""))


def _parse_env_file(path: Path, into: dict) -> None:
    if not path.is_file():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        into[key.strip()] = value.strip()


def env() -> dict:
    """Gateway settings: files first, then HERMESLINK_* from the environment (highest priority)."""
    data: dict[str, str] = {}
    candidates = [
        Path("/home/user/.hermes/hermeslink-gw.env"),
        Path("/home/user/.hermes/hermeslink-gw-staging.env"),
    ]
    override = os.environ.get("HERMESLINK_GW_ENV")
    if override:
        candidates.append(Path(override).expanduser())
    for path in candidates:
        _parse_env_file(path, data)
    data.update({k: v for k, v in os.environ.items() if k.startswith("HERMESLINK_")})
    return data


async def main() -> int:
    cfg = env()
    token = cfg.get("HERMESLINK_APP_TOKEN", "")
    if not token:
        print("FAIL  no HERMESLINK_APP_TOKEN (set it or point HERMESLINK_GW_ENV at a gateway env file)")
        return 1
    auth = {"Authorization": f"Bearer {token}"}
    json_auth = {**auth, "Content-Type": "application/json"}

    async with aiohttp.ClientSession() as session:
        # 0) auth is required on the panel's read path too.
        async with session.get(f"{BASE}/api/v1/decisions") as r:
            check("no token → 401", r.status == 401, f"status={r.status}")

        due_ms = int((time.time() + 86400) * 1000)
        first_payload = {
            "profile": PROFILE,
            "title": "Ship the decisions panel",
            "background": "The agent needs a yes/no before it can proceed.",
            "options": ["Ship it", "Hold"],
            "recommendation": "Ship it",
            "session_id": f"session-{RUN}",
            "message_seq": MESSAGE_SEQ,
            "due_at": due_ms,
        }
        async with session.post(f"{BASE}/api/v1/decisions", headers=json_auth,
                                json=first_payload) as r:
            body = await r.json()
        first = (body or {}).get("decision") or {}
        check("POST create → 201", r.status == 201, f"status={r.status} {json.dumps(body)[:120]}")
        check("server allocates D-<n>", bool(re.fullmatch(r"D-\d+", str(first.get("id")))),
              str(first.get("id")))
        check("new decision is pending", first.get("status") == "pending", str(first.get("status")))
        check("options round-trip in order", first.get("options") == ["Ship it", "Hold"],
              str(first.get("options")))
        check("message_seq / due_at stored",
              first.get("message_seq") == MESSAGE_SEQ and bool(first.get("due_at")),
              f"message_seq={first.get('message_seq')} due_at={first.get('due_at')}")

        # 1) a second row, created a beat later, so created_at DESC is observable.
        await asyncio.sleep(0.02)
        second_payload = {
            "profile": PROFILE,
            "title": "Defer me",
            "options": ["Now", "Later"],
        }
        async with session.post(f"{BASE}/api/v1/decisions", headers=json_auth,
                                json=second_payload) as r:
            body = await r.json()
        second = (body or {}).get("decision") or {}
        check("second POST create → 201", r.status == 201, f"status={r.status}")

        # 2) created rows are visible, newest first.
        async with session.get(f"{BASE}/api/v1/decisions", params={"profile": PROFILE},
                               headers=auth) as r:
            body = await r.json()
        rows = (body or {}).get("decisions") or []
        ids = [row.get("id") for row in rows]
        check("GET list → 200", r.status == 200, f"status={r.status}")
        check("both decisions visible", ids == [second.get("id"), first.get("id")], str(ids))
        check("list is created_at desc",
              len(rows) == 2 and rows[0].get("id") == second.get("id"), str(ids))

        # 3) decide — status and the recorded option are the contract the app renders.
        async with session.post(
            f"{BASE}/api/v1/decisions/{first['id']}/decide", headers=json_auth,
            json={"option": "Ship it", "note": "go ahead"},
        ) as r:
            body = await r.json()
        decided = (body or {}).get("decision") or {}
        check("POST decide → 200", r.status == 200, f"status={r.status}")
        check("status becomes decided", decided.get("status") == "decided",
              str(decided.get("status")))
        check("decided_option recorded", decided.get("decided_option") == "Ship it",
              str(decided.get("decided_option")))
        check("decided_note / decided_at recorded",
              decided.get("decided_note") == "go ahead" and bool(decided.get("decided_at")),
              f"note={decided.get('decided_note')} at={decided.get('decided_at')}")

        async with session.get(f"{BASE}/api/v1/decisions",
                               params={"profile": PROFILE, "status": "decided"},
                               headers=auth) as r:
            body = await r.json()
        decided_ids = [row.get("id") for row in (body or {}).get("decisions") or []]
        check("status filter returns only the decided row", decided_ids == [first["id"]],
              str(decided_ids))

        # 4) defer — the other terminal status, with an optional due date.
        upcoming = int((time.time() + 3600) * 1000)
        async with session.post(
            f"{BASE}/api/v1/decisions/{second['id']}/defer", headers=json_auth,
            json={"until": upcoming},
        ) as r:
            body = await r.json()
        deferred = (body or {}).get("decision") or {}
        check("POST defer → 200", r.status == 200, f"status={r.status}")
        check("status becomes deferred", deferred.get("status") == "deferred",
              str(deferred.get("status")))
        check("defer until stored as due_at", bool(deferred.get("due_at")),
              str(deferred.get("due_at")))

        async with session.get(f"{BASE}/api/v1/decisions",
                               params={"profile": PROFILE, "status": "deferred"},
                               headers=auth) as r:
            body = await r.json()
        deferred_ids = [row.get("id") for row in (body or {}).get("decisions") or []]
        check("status filter returns only the deferred row", deferred_ids == [second["id"]],
              str(deferred_ids))

        # 5) unknown ids are 404, not a silent success.
        async with session.post(
            f"{BASE}/api/v1/decisions/D-999999999/decide", headers=json_auth,
            json={"option": "x"},
        ) as r:
            check("decide unknown id → 404", r.status == 404, f"status={r.status}")
        async with session.post(
            f"{BASE}/api/v1/decisions/D-999999999/defer", headers=json_auth, json={},
        ) as r:
            check("defer unknown id → 404", r.status == 404, f"status={r.status}")

    # Cleanup: only this run's rows. Best-effort — a missing DSN must not fail the gate.
    dsn = cfg.get("HERMESLINK_DB_URL")
    if dsn:
        try:
            import asyncpg  # noqa: PLC0415

            conn = await asyncpg.connect(dsn)
            try:
                await conn.execute("DELETE FROM decisions WHERE profile = $1", PROFILE)
            finally:
                await conn.close()
        except Exception as exc:  # noqa: BLE001 - cleanup is not the thing under test
            print(f"cleanup skipped: {exc}")

    passed = sum(1 for ok in results if ok)
    total = len(results)
    print(f"{passed}/{total} passed")
    if passed == total:
        print("ALL DECISIONS API CHECKS OK")
        return 0
    print("DECISIONS API CHECKS FAILED")
    return 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
