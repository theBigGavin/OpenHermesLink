#!/usr/bin/env python3
"""The node may upload media too (report §9-3: agent-produced files had no route to the phone).

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/node_media_upload_test.py
"""

import hashlib
import json
import os
import sys
from pathlib import Path
import urllib.request
import devhost
import time

BASE = os.environ.get("HERMESLINK_GW_BASE", "http://127.0.0.1:9890")
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")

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


def upload(token: str, body: bytes, name: str, mime: str):
    req = urllib.request.Request(
        BASE + "/api/v1/media", data=body,
        headers={
            "Authorization": f"Bearer {token}",
            "X-SHA256": hashlib.sha256(body).hexdigest(),
            "X-Filename": name,
            "Content-Type": mime,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        return exc.code, {}


def main():
    env = tokens()
    # 这个用例只验 /media 的节点上传路径，不需要先 hello，凭据任意一次性节点即可
    node_tok = devhost.node_credential(f"media-upload-{int(time.time())}")
    app_tok = env.get("HERMESLINK_APP_TOKEN", "")
    if not node_tok or not app_tok:
        print("!! tokens missing")
        return 1

    body = b"agent report body %d" % os.getpid()
    code, out = upload(node_tok, body, "agent-report.txt", "text/plain")
    check("node token can upload", code == 200 and bool(out.get("media_id")), f"{code} {out}")
    check("stored type is kept", out.get("content_type") == "text/plain", str(out.get("content_type")))
    code2, out2 = upload(app_tok, body, "agent-report.txt", "text/plain")
    check("app token still works and dedupes", code2 == 200 and out2.get("deduped") is True,
          f"{code2} {out2}")
    code3, _ = upload("not-a-token", b"x", "x.txt", "text/plain")
    check("a bogus token is refused", code3 == 401, str(code3))

    if out.get("media_id"):
        sys.path.insert(0, "/home/user/hermes_space/hermeslink/gw")
        import asyncio
        import asyncpg

        async def cleanup():
            conn = await asyncpg.connect(env["HERMESLINK_DB_URL"])
            await conn.execute("DELETE FROM media_hashes WHERE media_id = $1", out["media_id"])
            await conn.close()

        asyncio.run(cleanup())
        for suffix in ("", ".txt", ".name"):
            Path(f"/home/user/hermeslink/media/{out['media_id']}{suffix}").unlink(missing_ok=True)
        print("cleanup: probe media removed")

    ok = all(results)
    print("\n", "✅ NODE MEDIA UPLOAD OK" if ok else "❌ FAILURES ABOVE")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
