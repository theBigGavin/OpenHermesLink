#!/usr/bin/env python3
"""R1 决议队列的服务器侧：/api/v1/pending 与 contacts.pending_approvals 必须是同一个事实。

A queue whose badge says 3 over a list of 2 destroys trust in the whole surface, so this gate seeds a
known mix and asserts the three answers agree:

  * psql counts the pending rows directly,
  * /api/v1/contacts reports `pending_approvals` per chat,
  * /api/v1/pending lists them across chats,

then resolves one card and re-reads all three. Two kinds must be counted: approvals resolve with
`resolved_choice`, chooser/model cards with `resolved_value`; a soft-deleted card is not pending.

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/queue_test.py
"""

import asyncio
import json
import sys
import time
from pathlib import Path

import devhost  # 硬护栏：导入即拒绝指向生产的 base
import aiohttp

BASE = devhost.gw_base()
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
RUN = str(int(time.time()))
NODE = f"q-node-{RUN}"
P_A = f"q-a-{RUN}"
P_B = f"q-b-{RUN}"

results = []


def check(label, ok, detail=""):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def env() -> dict:
    out = {}
    for line in ENV_FILE.read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            k, _, v = line.partition("=")
            out[k.strip()] = v.strip()
    return out


async def main() -> int:
    cfg = env()
    sys.path.insert(0, "/home/user/hermes_space/hermeslink/gw")
    from hermeslink_gateway.store import Store

    store = Store(cfg["HERMESLINK_DB_URL"])
    await store.connect()
    await store.upsert_node(NODE, "test", [P_A, P_B])
    auth = {"Authorization": f"Bearer {cfg['HERMESLINK_APP_TOKEN']}"}

    try:
        # Three cards: two pending in chat A (one approval, one chooser), one already resolved in chat B.
        await store.add_node_message(
            NODE, P_A, "允许运行？", msg_id=f"q-{RUN}-1", kind="approval",
            meta={"session_key": f"q-{RUN}-1", "options": [{"label": "允许一次", "value": "once"}]},
        )
        await store.add_node_message(
            NODE, P_A, "选哪个模型", msg_id=f"q-{RUN}-2", kind="card",
            meta={"card_id": f"q-{RUN}-2", "options": [{"label": "A", "value": "a"}, {"label": "B", "value": "b"}]},
        )
        seq = await store.add_node_message(
            NODE, P_B, "已经点过了", msg_id=f"q-{RUN}-3", kind="approval",
            meta={"session_key": f"q-{RUN}-3", "options": [{"label": "允许", "value": "ok"}]},
        )
        await store.approval_mark_resolved(seq, "ok", 1, "done")

        pending_rows = await store.pending_cards(100)
        mine = [r for r in pending_rows if r["node_id"] == NODE]
        check("both kinds count as pending", len(mine) == 2, f"rows={[(r['profile'], r['kind']) for r in mine]}")
        check("a resolved card is not pending", all(r["profile"] != P_B for r in mine), str([r["profile"] for r in mine]))

        async with aiohttp.ClientSession() as session:
            async with session.get(f"{BASE}/api/v1/contacts", headers=auth) as r:
                contacts = (await r.json()).get("contacts", [])
            by_profile = {c["profile"]: c for c in contacts}
            check("the chat list carries a pending count",
                  by_profile.get(P_A, {}).get("pending_approvals") == 2,
                  f"A={by_profile.get(P_A, {}).get('pending_approvals')}")
            check("a chat with nothing pending counts zero",
                  by_profile.get(P_B, {}).get("pending_approvals") == 0,
                  f"B={by_profile.get(P_B, {}).get('pending_approvals')}")

            async with session.get(f"{BASE}/api/v1/pending", headers=auth) as r:
                body = await r.json()
            listed = [i for i in body.get("items", []) if i["node_id"] == NODE]
            # `/api/v1/pending.by_profile` is keyed by "node/profile" (the chats endpoint nests a
            # dict under the same key), and the queue itself is swarm-wide: the owner's own pending
            # rows are legitimately in it. Both facts are why the count is compared per key and the
            # global `count` is only printed, never asserted.
            key_a = f"{NODE}/{P_A}"
            check("the queue lists the same rows the badge counts",
                  len(listed) == 2 and body.get("by_profile", {}).get(key_a) == 2,
                  f"count={body.get('count')} by_profile={body.get('by_profile')}")

            # Resolve the chooser card and re-read all three answers.
            if listed:
                target = next(i for i in listed if i["kind"] == "card")
                await store.card_mark_resolved(target["seq"], "a", True, "took a")
                async with session.get(f"{BASE}/api/v1/pending", headers=auth) as r:
                    after = [i for i in (await r.json()).get("items", []) if i["node_id"] == NODE]
                async with session.get(f"{BASE}/api/v1/contacts", headers=auth) as r:
                    contacts2 = (await r.json()).get("contacts", [])
                count2 = {c["profile"]: c.get("pending_approvals") for c in contacts2}.get(P_A)
                check("resolving a card removes it from the queue", len(after) == 1, f"left={len(after)}")
                check("and the badge drops with it", count2 == 1, f"A={count2}")
    finally:
        try:
            async with store.pool.acquire() as conn:
                await conn.execute("DELETE FROM messages WHERE node_id = $1", NODE)
                await conn.execute("DELETE FROM profiles WHERE node_id = $1", NODE)
                await conn.execute("DELETE FROM nodes WHERE node_id = $1", NODE)
        finally:
            await store.close()

    print(f"\n{sum(results)}/{len(results)} passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
