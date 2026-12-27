#!/usr/bin/env python3
"""Media retention REPORT (and, with --apply, deletion) for the gateway media directory.

Why report-only by default: `/home/user/hermeslink/media` grows with every image and file the
owner ever sent, and nothing ever deletes it (measured 2026-10-28: 396 MB / 173 files; the code's
own comment claimed a "retention sweep" that does not exist). Deleting user media is a product
decision — which files, how old, and whether a shared link must keep working — so this script
shows the numbers first and only deletes when asked explicitly.

Policy when --apply is given:
  * file older than --days (default 30)
  * media id NOT referenced by any message's meta (the gateway column, not a guess)
  * media id NOT created in the last --days days
  .name sidecars are removed together with their media file.

    PYTHONPATH=gw .venv/bin/python gw/scripts/media_retention.py            # report
    PYTHONPATH=gw .venv/bin/python gw/scripts/media_retention.py --apply    # delete
"""
from __future__ import annotations

import asyncio
import os
import sys
import time
from pathlib import Path

MEDIA_DIR = Path(os.environ.get("HERMESLINK_MEDIA_DIR", str(Path.home() / "hermeslink/media")))
DSN = None
for line in open("/home/user/.hermes/hermeslink-gw.env"):
    if line.startswith("HERMESLINK_DB_URL="):
        DSN = line.split("=", 1)[1].strip().strip('"').strip("'")


def arg(name: str, default: str) -> str:
    if name in sys.argv:
        return sys.argv[sys.argv.index(name) + 1]
    return default


async def main() -> int:
    import asyncpg

    apply = "--apply" in sys.argv
    days = int(arg("--days", "30"))
    cutoff = time.time() - days * 86400
    conn = await asyncpg.connect(DSN)
    # Anything a message still points at is off limits, whatever its age.
    referenced = set()
    for row in await conn.fetch("select meta from messages where meta is not null"):
        meta = row["meta"]
        if isinstance(meta, dict):
            for key in ("media_id", "media"):
                value = meta.get(key)
                if isinstance(value, str) and value:
                    referenced.add(value)
    await conn.close()

    files = [p for p in MEDIA_DIR.glob("*") if p.is_file() and p.suffix != ".name"]
    total = sum(p.stat().st_size for p in files)
    old = [p for p in files if p.stat().st_mtime < cutoff and p.stem not in referenced]
    old_bytes = sum(p.stat().st_size for p in old)

    print(f"media dir      : {MEDIA_DIR}")
    print(f"files / size   : {len(files)} / {total/1e6:.1f} MB")
    print(f"older than {days:>2}d : {len(old)} / {old_bytes/1e6:.1f} MB  (referenced by a message: {len(referenced)})")

    if not apply:
        print("report only — pass --apply to delete")
        return 0

    freed = 0
    for p in old:
        try:
            freed += p.stat().st_size
            p.unlink()
            sidecar = p.with_suffix(".name")
            if sidecar.exists():
                sidecar.unlink()
        except OSError as exc:
            print(f"  ! {p.name}: {exc}")
    print(f"deleted {len(old)} file(s), freed {freed/1e6:.1f} MB")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
