#!/usr/bin/env python3
"""One-off: export audit metadata, then redact credentials already stored in `audit.args`.

Run from the repo with the gateway venv:
    PYTHONPATH=gw .venv/bin/python gw/scripts/scrub_audit_args.py [--apply]

Without --apply it only reports (dry run). The export deliberately does NOT contain the
arguments themselves: the whole point is that those arguments hold credentials, so the
audit record keeps a sha256 of the pre-scrub args plus the row identity — enough to prove what
was changed, without copying the secret into a second place.
"""
from __future__ import annotations

import asyncio
import gzip
import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

DSN = None
TOKEN = None
NODE_TOKEN = None
DB_PASSWORD = None
for line in open("/home/user/.hermes/hermeslink-gw.env"):
    line = line.strip()
    if line.startswith("HERMESLINK_DB_URL="):
        DSN = line.split("=", 1)[1].strip().strip('"').strip("'")
    if line.startswith("HERMESLINK_APP_TOKEN="):
        TOKEN = line.split("=", 1)[1].strip().strip('"').strip("'")
    if line.startswith("HERMESLINK_NODE_TOKEN="):
        NODE_TOKEN = line.split("=", 1)[1].strip().strip('"').strip("'")

if DSN and "@" in DSN and "://" in DSN:
    cred = DSN.split("://", 1)[1].split("@", 1)[0]
    if ":" in cred:
        DB_PASSWORD = cred.split(":", 1)[1]

SECRETS = tuple(s for s in (TOKEN, NODE_TOKEN, DB_PASSWORD) if s)

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from hermeslink_gateway.redact import redact  # noqa: E402

OUT_DIR = Path.home() / "hermes_space/backups"
NEEDLES = {
    "bearer": "Bearer ",
    "token_assign": "TOKEN=",
    "password": "password",
}


async def main() -> int:
    import asyncpg

    apply = "--apply" in sys.argv
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    conn = await asyncpg.connect(DSN)
    rows = await conn.fetch("select seq, node_id, profile, msg_id, tool_name, args from audit order by seq")
    print(f"rows={len(rows)}")

    before = {"live_secret": 0}
    after = {"live_secret": 0}
    live_token_rows = 0
    changed = 0

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    export_path = OUT_DIR / f"audit-metadata-{stamp}.jsonl.gz"
    fd = os.open(export_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as raw, gzip.open(raw, "wt") as out:
        for r in rows:
            args_text = r["args"] or "{}"
            if isinstance(args_text, dict):
                args_text = json.dumps(args_text, ensure_ascii=False)
            if any(sec in args_text for sec in SECRETS):
                before["live_secret"] += 1
            if TOKEN and TOKEN in args_text:
                live_token_rows += 1
            out.write(json.dumps({
                "seq": r["seq"], "node_id": r["node_id"], "profile": r["profile"],
                "msg_id": r["msg_id"], "tool_name": r["tool_name"],
                "args_sha256": hashlib.sha256(args_text.encode()).hexdigest(),
                "args_bytes": len(args_text),
            }, ensure_ascii=False) + "\n")

            try:
                parsed = json.loads(args_text)
            except Exception:
                parsed = {"_raw": args_text}
            safe = redact(parsed, secrets=SECRETS)
            safe_text = json.dumps(safe, ensure_ascii=False)
            if any(sec in safe_text for sec in SECRETS):
                after["live_secret"] += 1
            if TOKEN and TOKEN in safe_text:
                print("!! redaction missed the live token on seq", r["seq"])
            if safe_text != args_text:
                changed += 1
                if apply:
                    await conn.execute("update audit set args = $1::jsonb where seq = $2",
                                       safe_text, r["seq"])

    print(f"export -> {export_path} (mode 600, metadata only)")
    print(f"rows needing scrub: {changed}")
    print(f"before: {before}  live_token_rows={live_token_rows}")
    print(f"after : {after}")
    if not apply:
        print("dry run — re-run with --apply to write")
    await conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
