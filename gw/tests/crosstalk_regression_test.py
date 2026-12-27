#!/usr/bin/env python3
"""Multi-node crosstalk regression: two nodes, one profile name, zero shared rows.

The bug this pins (owner report, 2026-10-27): every swarm node publishes a profile called
``default``, and the gateway's read paths keyed on the profile name alone —

  * ``Store.history`` filtered ``($4 IS NULL OR node_id = $4)``, so a node-less history read
    merged every node's ``default`` chat into one page;
  * ``Store.max_seq`` had no node filter at all, so a polling client on node A saw node B's
    rows as "new";
  * ``GET /api/v1/messages`` treated ``node`` as optional;
  * the App WS subscription key was the bare profile name, so subscribing to ``default``
    fanned out (and replayed) every node's ``default``.

PR-1 (this file, parts 1-3): the store and the REST history endpoint are node-mandatory.
PR-2 (part 4): the App WS subscribes to ``{node, profile}`` pairs; legacy string lists are
rejected with an error frame, and an empty subscription means *nothing* is pushed.

Run against the gateway under test (NOT necessarily the production one):

    HERMESLINK_GW_BASE=http://127.0.0.1:9890 \
      ~/hermes_space/hermeslink/.venv/bin/python gw/tests/crosstalk_regression_test.py

Seeds two throwaway nodes with the SAME profile name and deletes them at the end
(AGENTS §11.7.1: never probe a real conversation).
"""

import asyncio
import json
import sys
import time
from pathlib import Path

import devhost  # 硬护栏：导入即拒绝指向生产的 base（排在 aiohttp 之前，先于任何网关连接）
import aiohttp

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from hermeslink_gateway.store import Store  # noqa: E402

BASE = devhost.gw_base()
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
RUN = str(int(time.time()))
NODE_A = f"xtalk-a-{RUN}"
NODE_B = f"xtalk-b-{RUN}"
PROFILE = "default"  # the whole point: the name every real node publishes

results = []


def check(label, ok, detail=""):
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}")


def tokens():
    out = {}
    for line in ENV_FILE.read_text().splitlines():
        if "=" in line and line.startswith("HERMESLINK_"):
            k, v = line.split("=", 1)
            out[k] = v.strip()
    return out


async def rest_get(session, path, app_tok):
    async with session.get(
        f"{BASE}{path}", headers={"Authorization": f"Bearer {app_tok}"},
    ) as resp:
        return resp.status, await resp.json()


async def main():
    env = tokens()
    app_tok = env.get("HERMESLINK_APP_TOKEN", "")
    node_tok = devhost.node_credential(NODE_A)
    if not app_tok or not node_tok:
        print("!! tokens missing from the env file")
        return 1

    store = Store(env.get("HERMESLINK_DB_URL", ""))
    await store.connect()
    try:
        # ---- seed: both nodes own a chat called "default", with distinguishable rows -------
        await store.upsert_node(NODE_A, "xtalk-probe", [PROFILE])
        await store.upsert_node(NODE_B, "xtalk-probe", [PROFILE])
        seq_a1 = (await store.add_app_message(NODE_A, PROFILE, f"a-question-{RUN}", msg_id=f"qa-{RUN}"))["seq"]
        seq_b1 = (await store.add_app_message(NODE_B, PROFILE, f"b-question-{RUN}", msg_id=f"qb-{RUN}"))["seq"]
        seq_a2 = await store.add_node_message(NODE_A, PROFILE, f"a-answer-{RUN}", reply_to=f"qa-{RUN}")
        seq_b2 = await store.add_node_message(NODE_B, PROFILE, f"b-answer-{RUN}", reply_to=f"qb-{RUN}")
        print(f"seeded {NODE_A} (seq {seq_a1},{seq_a2}) and {NODE_B} (seq {seq_b1},{seq_b2}),"
              f" both profile={PROFILE!r}")

        # ---- 1. the store refuses a node-less read -----------------------------------------
        try:
            # 故意不传 node_id：这条断言的就是"少传 node 必须 TypeError"，别顺手补上。
            await store.history(PROFILE, 0, 10)
            check("store.history without node_id is a TypeError", False, "no exception raised")
        except TypeError:
            check("store.history without node_id is a TypeError", True)

        rows_a = await store.history(PROFILE, 0, 10, node_id=NODE_A)
        check("store.history(A) returns only A's rows",
              {r["text"] for r in rows_a} == {f"a-question-{RUN}", f"a-answer-{RUN}"},
              str([r["text"] for r in rows_a]))
        rows_b = await store.history(PROFILE, 0, 10, node_id=NODE_B)
        check("store.history(B) returns only B's rows",
              {r["text"] for r in rows_b} == {f"b-question-{RUN}", f"b-answer-{RUN}"},
              str([r["text"] for r in rows_b]))
        check("store.max_seq is per (node, profile)",
              await store.max_seq(NODE_A, PROFILE) == seq_a2
              and await store.max_seq(NODE_B, PROFILE) == seq_b2,
              f"A={await store.max_seq(NODE_A, PROFILE)} (want {seq_a2}) "
              f"B={await store.max_seq(NODE_B, PROFILE)} (want {seq_b2})")

        # ---- 2. REST history: node is mandatory and scopes the read ------------------------
        async with aiohttp.ClientSession() as session:
            status, body = await rest_get(session, f"/api/v1/messages?profile={PROFILE}", app_tok)
            check("GET /api/v1/messages without node -> 400 node required",
                  status == 400 and body.get("error") == "node required",
                  f"status={status} body={body}")

            status, body = await rest_get(
                session, f"/api/v1/messages?profile={PROFILE}&node={NODE_A}", app_tok)
            texts = [m["text"] for m in body.get("messages", [])]
            check("REST history(A) returns only A's rows",
                  status == 200
                  and sorted(texts) == sorted([f"a-question-{RUN}", f"a-answer-{RUN}"])
                  and all(m["node_id"] == NODE_A for m in body["messages"]),
                  f"status={status} texts={texts}")
            check("REST max_seq for A is A's own cursor",
                  body.get("max_seq") == seq_a2, f"max_seq={body.get('max_seq')} want {seq_a2}")

            status, body_b = await rest_get(
                session, f"/api/v1/messages?profile={PROFILE}&node={NODE_B}", app_tok)
            check("REST max_seq for B is B's own cursor (independent of A)",
                  status == 200 and body_b.get("max_seq") == seq_b2,
                  f"max_seq={body_b.get('max_seq')} want {seq_b2}")

            # Catch-up mode is scoped too: since_seq=<A's first row> must not leak B's rows.
            status, body = await rest_get(
                session,
                f"/api/v1/messages?profile={PROFILE}&node={NODE_A}&since_seq={seq_a1}", app_tok)
            check("REST catch-up for A contains no B rows",
                  status == 200
                  and all(m["node_id"] == NODE_A for m in body.get("messages", [])),
                  f"status={status} nodes={[m.get('node_id') for m in body.get('messages', [])]}")

            # ---- 3. WS replay is batched per (node, profile), never merged ------------------
            await _ws_checks(session, app_tok, node_tok,
                              devhost.node_credential(NODE_B), store)
    finally:
        async with store.pool.acquire() as conn:
            for node in (NODE_A, NODE_B):
                await conn.execute("DELETE FROM messages WHERE node_id = $1", node)
                await conn.execute("DELETE FROM profiles WHERE node_id = $1", node)
                await conn.execute("DELETE FROM nodes WHERE node_id = $1", node)
        await store.close()
        print(f"cleanup: rows for {NODE_A} / {NODE_B} deleted")

    bad = results.count(False)
    print(f"\n{len(results) - bad}/{len(results)} passed",
          "— ✅ CROSSTALK REGRESSION OK" if bad == 0 else "— ❌ FAILURES ABOVE")
    return 0 if bad == 0 else 1


async def _collect(ws, seconds):
    """Every TEXT frame that arrives within `seconds`."""
    frames = []
    loop = asyncio.get_running_loop()
    deadline = loop.time() + seconds
    while loop.time() < deadline:
        try:
            msg = await asyncio.wait_for(ws.receive(), max(0.05, deadline - loop.time()))
        except asyncio.TimeoutError:
            break
        if msg.type == aiohttp.WSMsgType.TEXT:
            frames.append(json.loads(msg.data))
    return frames


async def _ws_checks(session, app_tok, node_tok, node_tok_b, store):
    """PR-2: subscriptions are (node, profile) pairs; legacy string lists are rejected."""
    ws_base = BASE.replace("http://", "ws://").replace("https://", "wss://")
    app_hdr = {"Authorization": f"Bearer {app_tok}"}
    node_hdr = {"Authorization": f"Bearer {node_tok}"}
    # Each node needs ITS OWN credential: the gateway binds a credential to one node id and rejects
    # the mismatch ("credential for A claimed B"), which is exactly what made B's socket die mid-run
    # and the gate crash on `Cannot write to closing transport` instead of testing crosstalk.
    node_hdr_b = {"Authorization": f"Bearer {node_tok_b}"}
    sub_a = [{"node": NODE_A, "profile": PROFILE}]

    # 3a. The legacy format (a bare list of profile names) is refused loudly — silently
    #     treating it as "this profile on every node" was the crosstalk subscription.
    app = await session.ws_connect(f"{ws_base}/app", headers=app_hdr)
    await app.send_str(json.dumps({
        "op": "hello", "profiles": [PROFILE], "since_seq": 0, "client_id": f"xtalk-legacy-{RUN}",
    }))
    frames = await _collect(app, 2.0)
    err = next((f for f in frames if f.get("op") == "error"), None)
    check("legacy string-list hello is rejected with an error frame",
          err is not None and "node" in str(err.get("error", "")).lower(),
          f"frames={[f.get('op') for f in frames]}")
    check("legacy hello gets no hello.ack and no replay",
          not [f for f in frames if f.get("op") in ("hello.ack", "replay")],
          f"ops={[f.get('op') for f in frames]}")
    await app.close()

    # 3b. Live fan-out: a client subscribed to (A, default) must never see (B, default).
    app = await session.ws_connect(f"{ws_base}/app", headers=app_hdr)
    await app.send_str(json.dumps({
        "op": "hello", "profiles": sub_a, "since_seq": 0, "client_id": f"xtalk-app-{RUN}",
    }))
    frames = await _collect(app, 2.5)
    ack = next((f for f in frames if f.get("op") == "hello.ack"), None)
    check("hello.ack echoes the (node, profile) subscription",
          ack is not None
          and ack.get("profiles") == [{"node": NODE_A, "profile": PROFILE}],
          f"ack.profiles={ack and ack.get('profiles')}")
    # The reconnect replay: exactly one batch, for (A, default), with no B rows in it.
    replays = [f for f in frames if f.get("op") == "replay"]
    check("replay arrives as one batch per (node, profile)",
          len(replays) == 1 and replays[0].get("node") == NODE_A
          and replays[0].get("profile") == PROFILE,
          f"{len(replays)} replay frames: {[(r.get('node'), r.get('profile')) for r in replays]}")
    leaked = [m for r in replays for m in r.get("messages", []) if m.get("node") != NODE_A]
    check("replay for (A, default) contains no B rows", not leaked,
          f"{len(leaked)} foreign rows")

    # Live traffic from BOTH nodes; only A's may reach this socket.
    nodes = {}
    for nid in (NODE_A, NODE_B):
        ws = await session.ws_connect(f"{ws_base}/node",
                                      headers=node_hdr if nid == NODE_A else node_hdr_b)
        await ws.send_str(json.dumps({
            "op": "hello", "protocol": 1, "node": nid, "profiles": [PROFILE], "since_seq": 0,
        }))
        await _collect(ws, 0.6)  # hello.ack + presence noise
        nodes[nid] = ws
    live_a = f"live-a-{RUN}"
    live_b = f"live-b-{RUN}"
    await nodes[NODE_B].send_str(json.dumps({
        "op": "message", "target": {"profile": PROFILE}, "msg_id": f"lb-{RUN}", "text": live_b,
    }))
    await nodes[NODE_A].send_str(json.dumps({
        "op": "message", "target": {"profile": PROFILE}, "msg_id": f"la-{RUN}", "text": live_a,
    }))
    frames = await _collect(app, 3.0)
    chat_frames = [f for f in frames if f.get("op") in ("message", "stream", "approval", "card")]
    check("live fan-out: A's message arrives", any(f.get("text") == live_a for f in chat_frames),
          f"texts={[f.get('text') for f in chat_frames]}")
    check("live fan-out: B's message to the same profile name does NOT arrive",
          not any(f.get("text") == live_b for f in chat_frames)
          and not any(f.get("node") == NODE_B for f in chat_frames),
          f"nodes={[f.get('node') for f in chat_frames]}")

    # 3c. Reconnect replay still excludes B's rows, including the live one just stored.
    await app.close()
    app2 = await session.ws_connect(f"{ws_base}/app", headers=app_hdr)
    await app2.send_str(json.dumps({
        "op": "hello", "profiles": sub_a, "since_seq": 0, "client_id": f"xtalk-app2-{RUN}",
    }))
    frames = await _collect(app2, 2.5)
    replayed_texts = [m.get("text") for f in frames if f.get("op") == "replay"
                      for m in f.get("messages", [])]
    check("reconnect replay has A's live row", live_a in replayed_texts, str(replayed_texts))
    check("reconnect replay has none of B's rows",
          live_b not in replayed_texts and f"b-answer-{RUN}" not in replayed_texts,
          str(replayed_texts))
    await app2.close()

    # 3d. An empty subscription is a subscription to NOTHING (PR-2 tightened the old
    #     empty-means-everything rule, which turned a forgotten subscribe into a full feed).
    app3 = await session.ws_connect(f"{ws_base}/app", headers=app_hdr)
    await app3.send_str(json.dumps({
        "op": "hello", "profiles": [], "since_seq": 0, "client_id": f"xtalk-empty-{RUN}",
    }))
    frames = await _collect(app3, 2.0)
    check("empty subscription gets a hello.ack but zero replay batches",
          any(f.get("op") == "hello.ack" for f in frames)
          and not [f for f in frames if f.get("op") == "replay"],
          f"ops={[f.get('op') for f in frames]}")
    await nodes[NODE_A].send_str(json.dumps({
        "op": "message", "target": {"profile": PROFILE}, "msg_id": f"la2-{RUN}",
        "text": f"live-a2-{RUN}",
    }))
    frames = await _collect(app3, 2.0)
    check("empty subscription gets no chat frames",
          not [f for f in frames if f.get("op") in ("message", "stream", "approval", "card")],
          f"ops={[f.get('op') for f in frames]}")
    await app3.close()
    for ws in nodes.values():
        await ws.close()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
