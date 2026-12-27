#!/usr/bin/env python3
"""History paging and reply-anchor semantics, against the real gateway database.

Two things the API could not do before this test existed:

  * **backward paging** (`before_seq`). A client cold-starts on "the newest N"; without a
    cursor that walks *backwards* it can never reach the beginning of a long conversation, so
    the first page is its permanent floor.
  * **`is_final`**. A reply that arrives only as a `stream` chunk with `final=true` must count
    as an answer to the app message it replies to. `oldest_unanswered()` used to exclude
    `stream` entirely, so the anchor stayed on the older question and the *next* reply was
    attached to the wrong message.

Run it with the gateway's own venv (it needs asyncpg, nothing else):

    ~/hermes_space/hermeslink/.venv/bin/python ~/hermes_space/hermeslink/gw/tests/history_paging_test.py

Uses a throwaway node/profile namespace and deletes its rows at the end (AGENTS §11.7.1: never
send probes into a real conversation).
"""

import asyncio
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from hermeslink_gateway.store import Store  # noqa: E402

ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
RUN = str(int(time.time()))
NODE = f"page-probe-{RUN}"
PROFILE = f"page-probe-{RUN}"

PASS, FAIL = "PASS", "FAIL"
results = []


def check(label: str, ok: bool, detail: str = "") -> None:
    results.append(ok)
    print(f"{PASS if ok else FAIL}  {label}{(' — ' + detail) if detail else ''}")


def _db_url() -> str:
    # The gateway env file is the single source on a normal host. The process-environment fallback
    # exists because a run can be handed the SAME variable directly (a lane/CI harness exports
    # HERMESLINK_* into the gate process) while the file is not readable — before this the gate
    # died in `read_text` with a FileNotFoundError: neither a product failure nor an assertion
    # failure, just "the fixture could not even be built". Same class devhost.env_value handles.
    try:
        for line in ENV_FILE.read_text().splitlines():
            if line.startswith("HERMESLINK_DB_URL="):
                return line.split("=", 1)[1].strip()
    except OSError:
        pass
    url = os.environ.get("HERMESLINK_DB_URL", "").strip()
    if url:
        return url
    raise SystemExit(
        "HERMESLINK_DB_URL not found in the gateway env file nor the environment")


async def main() -> int:
    store = Store(_db_url())
    await store.connect()
    try:
        await store.upsert_node(NODE, "", [PROFILE])

        # Six app messages, so a page of two leaves a reproducible trail.
        ids = []
        for i in range(6):
            mid = f"pg-{RUN}-{i}"
            ids.append(mid)
            await store.add_app_message(NODE, PROFILE, f"msg {i}", msg_id=mid)

        newest = await store.history(PROFILE, 0, limit=2, node_id=NODE)
        check("cold start returns the NEWEST page", [r["text"] for r in newest] == ["msg 4", "msg 5"],
              str([r["text"] for r in newest]))

        cursor = newest[0]["seq"]
        page2 = await store.history(PROFILE, 0, limit=2, node_id=NODE, before_seq=cursor)
        check("before_seq walks one page back", [r["text"] for r in page2] == ["msg 2", "msg 3"],
              str([r["text"] for r in page2]))
        check("backward pages stay ascending", [r["seq"] for r in page2] == sorted(r["seq"] for r in page2))

        cursor = page2[0]["seq"]
        page3 = await store.history(PROFILE, 0, limit=2, node_id=NODE, before_seq=cursor)
        check("walking back reaches the beginning", [r["text"] for r in page3] == ["msg 0", "msg 1"],
              str([r["text"] for r in page3]))

        cursor = page3[0]["seq"]
        page4 = await store.history(PROFILE, 0, limit=2, node_id=NODE, before_seq=cursor)
        check("past the beginning returns an empty page (loop terminates)", page4 == [], str(page4))

        # --- reply anchor: a final stream chunk counts as an answer -------------------------
        anchor = await store.oldest_unanswered(NODE, PROFILE)
        check("oldest unanswered is the first app message", anchor == ids[0], str(anchor))

        # The node answers msg 0 only as a terminal stream chunk (no `message` row).
        await store.add_node_message(
            NODE, PROFILE, "answer to msg 0", msg_id=f"st-{RUN}",
            reply_to=ids[0], kind="stream", is_final=True,
        )
        after = await store.oldest_unanswered(NODE, PROFILE)
        check("a final stream reply clears its anchor", after == ids[1], str(after))

        # A non-final chunk must NOT clear anything: partials arrive before the answer is done.
        await store.add_node_message(
            NODE, PROFILE, "partial…", msg_id=f"st2-{RUN}",
            reply_to=ids[1], kind="stream", is_final=False,
        )
        still = await store.oldest_unanswered(NODE, PROFILE)
        check("a non-final chunk does not clear its anchor", still == ids[1], str(still))
    finally:
        async with store.pool.acquire() as conn:
            await conn.execute("DELETE FROM messages WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM profiles WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM nodes WHERE node_id = $1", NODE)
        await store.close()
        print(f"cleanup: rows for {NODE} deleted")

    ok = all(results)
    print("\n", "✅ HISTORY PAGING OK" if ok else "❌ FAILURES ABOVE")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
