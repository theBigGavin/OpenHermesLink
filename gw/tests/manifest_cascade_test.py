#!/usr/bin/env python3
"""A node's mini-app manifest dies with the node.

Manifest rows used to outlive their node: the dev DB had 38 entries for node_ids that no longer
existed (all slug 'stockscan') because every test cleaned up only its own messages, and the table
had no foreign key. Each device's app list then showed apps nobody serves.

This gate proves the schema now enforces it — deleting the node takes its manifest with it — and
that opening the store still applies the migration to a database created before it.

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/manifest_cascade_test.py
"""

import asyncio
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, "/home/user/hermes_space/hermeslink/gw")

from hermeslink_gateway.store import Store  # noqa: E402

ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
RUN = str(int(time.time()))
NODE = f"casc-node-{RUN}"

results = []


def check(label, ok, detail=""):
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def db_url() -> str:
    for line in ENV_FILE.read_text().splitlines():
        if line.startswith("HERMESLINK_DB_URL="):
            return line.split("=", 1)[1].strip()
    raise SystemExit("HERMESLINK_DB_URL missing")


async def main() -> int:
    store = Store(db_url())
    await store.connect()
    try:
        async with store.pool.acquire() as conn:
            fk = await conn.fetchrow(
                """SELECT confdeltype FROM pg_constraint WHERE conname = 'manifest_node_id_fkey'"""
            )
            # pg_constraint.confdeltype is a "char", which asyncpg hands back as bytes.
            kind = (fk["confdeltype"] or b"") if fk else b""
            kind = kind.decode() if isinstance(kind, (bytes, bytearray)) else kind
            check("the schema applied a cascading FK to manifest", kind == "c",
                  f"on_delete_type={kind!r}")

            orphans = await conn.fetchval(
                "SELECT count(*) FROM manifest m WHERE NOT EXISTS "
                "(SELECT 1 FROM nodes n WHERE n.node_id = m.node_id)"
            )
            check("no orphan manifest rows are left", orphans == 0, f"orphans={orphans}")

        await store.upsert_node(NODE, "test", ["p1"])
        await store.upsert_manifest(NODE, [{"slug": "probe", "title": "Probe", "url": "https://x/y"}])
        before = [a["slug"] for a in await store.list_manifest(NODE)]
        check("the manifest row is there before the node goes", before == ["probe"], f"before={before}")

        async with store.pool.acquire() as conn:
            await conn.execute("DELETE FROM nodes WHERE node_id = $1", NODE)
        after = [a["slug"] for a in await store.list_manifest(NODE)]
        check("deleting the node deleted its manifest", after == [], f"after={after}")
    finally:
        async with store.pool.acquire() as conn:
            await conn.execute("DELETE FROM manifest WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM nodes WHERE node_id = $1", NODE)
        await store.close()

    bad = results.count(False)
    print(f"\n{len(results) - bad}/{len(results)} passed")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
