#!/usr/bin/env python3
"""Purge gate-fixture residue (nodes / profiles / messages / media) from the live store.

Why this exists: every device gate registers its own node and profile (`unread-node-<ts>`,
`shade-ro-<ts>`, `sb-<ts>` …) and uploads probe media. Nothing deletes them afterwards, so after a
day of gate runs the owner's chat list is full of dead conversations and the media store grows by
gigabytes of probe images and superseded APKs.

The keep-list is explicit, never a pattern guess — a pattern would eventually eat a real profile
with a numeric name.

    gw/tools/purge_fixtures.py            # dry run: prints what would go, writes nothing
    gw/tools/purge_fixtures.py --apply    # deletes, then prints the surviving row counts

Safety rules baked in:
  * `KEEP_NODES` / `KEEP_PROFILES` are the only survivors; everything else goes.
  * media is kept if any surviving message references it (media column or attachments JSON) **or**
    the self-update manifest (`~/.hermes/hermeslink-latest-app.json`) serves it — deleting the APK
    that `GET /api/v1/app-version` points at breaks every upgrade badge.
  * One transaction for the row deletes; media files are unlinked only after the transaction
    commits, so a crash leaves orphan files instead of dangling rows.

Take a dump first: bash gw/tools/backup.sh
"""
from __future__ import annotations

import argparse
import os
import asyncio
import json
import re
import sys
from pathlib import Path

import asyncpg

ENV_FILE = Path("/home/user/.hermes/hermeslink-gw.env")
VERSION_MANIFEST = Path("/home/user/.hermes/hermeslink-latest-app.json")
DEFAULT_MEDIA_DIR = Path("/home/user/hermeslink/media")
MEDIA_ID = re.compile(r"/m/([A-Za-z0-9_\-]+)")

# The deployment roster, not a pattern: these are real machines the owner talks to. Anything else
# is gate residue. Measured 2026-10-27: this set did NOT include the four nodes that had just been
# onboarded, so a purge deleted their rows (and their handful of messages) along with the fixtures.
# Keep it in sync with `docs/NODE-ONBOARDING.md`, and extend via HERMESLINK_KEEP_NODES (comma list)
# when a new machine joins without touching this file.
KEEP_NODES = {"node-1", "m1", "m4", "devbox", "node-3"}
_env_keep = os.environ.get("HERMESLINK_KEEP_NODES", "")
if _env_keep.strip():
    KEEP_NODES |= {n.strip() for n in _env_keep.split(",") if n.strip()}
KEEP_PROFILES = {"default", "ada", "syslog"}

# The roster as PAIRS: every kept node × every kept profile.
#
# 这条以前是手写的七条，其中四条写成 `m1/m1`、`m4/m4`…，理由是"m1/m4/node-3 现在用与节点同名的
# 会话"。2026-10-31 实测那个理由已经不成立：线上就是 `m1/default`（810 条）、`m4/default`（885）、
# `node-3/default`（277）、`devbox/default`（1300），而 `m1/m1` 一条都没有 —— 于是 keep-list 全是空转，
# 一次 --apply 把四台机器的真实会话连同 3840 条消息删掉了（已从 21:18 的备份逐条回补）。
# 所以：**由名单推导**，不再手写；改名单只改 KEEP_NODES / KEEP_PROFILES 两处。
KEEP_PAIRS = {f"{n}/{p}" for n in KEEP_NODES for p in KEEP_PROFILES}
_extra_pairs = os.environ.get("HERMESLINK_KEEP_PAIRS", "")
if _extra_pairs.strip():
    KEEP_PAIRS |= {p.strip() for p in _extra_pairs.split(",") if p.strip()}


def db_url() -> str:
    for line in ENV_FILE.read_text().splitlines():
        if line.startswith("HERMESLINK_DB_URL="):
            return line.split("=", 1)[1].strip()
    raise SystemExit("HERMESLINK_DB_URL not found in " + str(ENV_FILE))


def manifest_media() -> set[str]:
    """Media ids the app-version manifest serves (current release + current debug build)."""
    ids: set[str] = set()
    if not VERSION_MANIFEST.is_file():
        return ids

    def walk(node: object) -> None:
        if isinstance(node, dict):
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)
        elif isinstance(node, str):
            ids.update(MEDIA_ID.findall(node))

    walk(json.loads(VERSION_MANIFEST.read_text()))
    return ids


async def main(apply: bool, media_dir: Path) -> int:
    conn = await asyncpg.connect(db_url())
    try:
        keep_nodes = sorted(KEEP_NODES)
        keep_profiles = sorted(KEEP_PROFILES)
        pair_keys = sorted(KEEP_PAIRS)

        fixture_nodes = await conn.fetch(
            "select node_id from nodes where node_id <> ALL($1::text[])", keep_nodes)
        n_msgs = await conn.fetchval(
            "select count(*) from messages where node_id <> ALL($1::text[])", keep_nodes)
        # Residue also lives INSIDE a kept node: every device gate registers its own profile under
        # the real node (`rc-…`, `poll-…`, `sb-…`). Those rows were never touched by the old query,
        # so the owner's chat list kept filling up after a "successful" purge.
        n_fixture_profiles = await conn.fetchval(
            "select count(*) from profiles where node_id || '/' || profile <> ALL($1::text[])",
            pair_keys)
        n_fixture_profile_msgs = await conn.fetchval(
            "select count(*) from messages where node_id || '/' || profile <> ALL($1::text[])",
            pair_keys)
        n_rs = await conn.fetchval(
            "select count(*) from read_state where profile <> ALL($1::text[])", keep_profiles)
        n_hs = await conn.fetchval(
            "select count(*) from handoff_state where profile <> ALL($1::text[])", keep_profiles)
        n_codes = await conn.fetchval(
            "select count(*) from pairing_codes where expires_at < now()")
        n_shares = await conn.fetchval("select count(*) from shares where expires_at < now()")

        rows = await conn.fetch(
            "select media, attachments::text att from messages where node_id = ANY($1::text[])",
            keep_nodes)
        keep_media: set[str] = set(manifest_media())
        for row in rows:
            for blob in (row["media"] or "", row["att"] or ""):
                keep_media.update(MEDIA_ID.findall(blob))

        all_media = await conn.fetch("select media_id, bytes from media_hashes")
        orphan_media = [r for r in all_media if r["media_id"] not in keep_media]
        files: list[Path] = []
        if media_dir.is_dir():
            files = [p for p in media_dir.iterdir() if p.is_file() and p.stem not in keep_media]

        print(f"== {'APPLY' if apply else 'DRY RUN'} ==")
        print(f"  fixture nodes        {len(fixture_nodes)}")
        print(f"  fixture profiles     {n_fixture_profiles}  (inside kept nodes)")
        doomed = await conn.fetch(
            "select node_id || '/' || profile as pair, count(*) as n from messages "
            "where node_id || '/' || profile <> ALL($1::text[]) group by 1 order by 2 desc limit 20",
            pair_keys,
        )
        for row in doomed:
            print(f"      would drop {row['pair']}  ({row['n']} msgs)")
        print(f"  fixture msgs in kept {n_fixture_profile_msgs}")
        print(f"  fixture messages     {n_msgs}")
        print(f"  read_state rows      {n_rs}")
        print(f"  handoff_state rows   {n_hs}")
        print(f"  expired pairing codes {n_codes}")
        print(f"  expired shares       {n_shares}")
        print(f"  media_hashes rows    {len(orphan_media)} "
              f"({sum(r['bytes'] for r in orphan_media)/1e6:.0f} MB)")
        print(f"  media files          {len(files)} "
              f"({sum(p.stat().st_size for p in files)/1e6:.0f} MB), keeping {len(keep_media)} ids")

        if not apply:
            print("\n(dry run — nothing written; rerun with --apply)")
            return 0

        async with conn.transaction():
            print("  deleted:", await conn.execute(
                "delete from messages where node_id <> ALL($1::text[])", keep_nodes))
            print("  deleted:", await conn.execute(
                "delete from messages where node_id || '/' || profile <> ALL($1::text[])", pair_keys))
            print("  deleted:", await conn.execute(
                "delete from profiles where node_id || '/' || profile <> ALL($1::text[])", pair_keys))
            print("  deleted:", await conn.execute(
                "delete from nodes where node_id <> ALL($1::text[])", keep_nodes))
            print("  deleted:", await conn.execute(
                "delete from read_state where profile <> ALL($1::text[])", keep_profiles))
            print("  deleted:", await conn.execute(
                "delete from handoff_state where profile <> ALL($1::text[])", keep_profiles))
            print("  deleted:", await conn.execute(
                "delete from pairing_codes where expires_at < now()"))
            print("  deleted:", await conn.execute(
                "delete from shares where expires_at < now()"))
            print("  deleted:", await conn.execute(
                "delete from media_hashes where media_id <> ALL($1::text[])", sorted(keep_media)))

        removed = 0
        for path in files:
            try:
                path.unlink()
                removed += 1
            except OSError as exc:  # a locked file must not abort the sweep
                print(f"  !! {path.name}: {exc}")
        print(f"  media files removed: {removed}")

        print("\n== after ==")
        for table in ("messages", "nodes", "profiles", "read_state", "handoff_state",
                      "pairing_codes", "shares", "manifest", "media_hashes", "audit"):
            count = await conn.fetchval(f'select count(*) from "{table}"')
            print(f"  {table:15s} {count}")
        return 0
    finally:
        await conn.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--apply", action="store_true", help="actually delete (default is a dry run)")
    ap.add_argument("--media-dir", default=str(DEFAULT_MEDIA_DIR))
    args = ap.parse_args()
    sys.exit(asyncio.run(main(args.apply, Path(args.media_dir))))
