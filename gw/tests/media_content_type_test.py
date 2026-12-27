#!/usr/bin/env python3
"""Media must come back as what it is, whatever the uploader claimed (§9-3 / owner report).

The failure that prompted this: a PNG uploaded from a shell with `--data-binary @shot.png` arrives
with `Content-Type: application/x-www-form-urlencoded` (curl's default for a body), the gateway
believed it, stored the file as `.bin`, and every link then answered
`application/octet-stream` + `Content-Disposition: attachment` — tapping the link downloaded an
opaque file instead of showing the picture.

Cells:
  * a PNG sent with a generic type is stored and served as image/png, and the link opens INLINE;
  * a PNG sent with no type at all is sniffed from its magic bytes;
  * the declared type still wins when it is specific (a real PDF named .txt stays a PDF);
  * a dedupe hit reports the STORED type, not the second caller's claim.

    HERMES_DISABLE_LAZY_INSTALLS=1 ~/hermes_space/hermeslink/.venv/bin/python \\
        gw/tests/media_content_type_test.py
"""

import asyncio
import hashlib
import os
import sys
import time
from pathlib import Path

import devhost  # 硬护栏：导入即拒绝指向生产的 base
import aiohttp

BASE = devhost.gw_base()
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
RUN = str(int(time.time()))

PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00"
    b"\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00"
    b"\x00\x00IEND\xaeB`\x82"
)

results = []


def check(label, ok, detail=""):
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def env_value(name: str) -> str:
    # devhost.env_value already does "env file first, then the process environment": a run can be
    # handed the SAME variables directly (a lane/CI harness exports HERMESLINK_* into the gate
    # process) while the file is not readable. Reading the file here standalone died in
    # `read_text` with a FileNotFoundError — a broken fixture, not a product failure.
    return devhost.env_value(name)


def token() -> str:
    tok = devhost.env_value("HERMESLINK_APP_TOKEN")
    if tok:
        return tok
    raise SystemExit("no app token")


async def upload(session, body: bytes, headers: dict) -> dict:
    async with session.post(f"{BASE}/api/v1/media", data=body, headers=headers) as r:
        return await r.json()


async def main() -> int:
    tok = token()
    auth = {"Authorization": f"Bearer {tok}", "X-SHA256": hashlib.sha256(PNG).hexdigest()}

    async with aiohttp.ClientSession() as session:
        # 1. generic declared type (exactly what curl sends for a binary body)
        up = await upload(session, PNG, {**auth, "Content-Type": "application/x-www-form-urlencoded",
                                        "X-Filename": f"shot-{RUN}.png"})
        mid = up.get("media_id")
        check("a generic content type is resolved to image/png", up.get("content_type") == "image/png",
              f"reported={up.get('content_type')}")
        # 签名链接：2026-10-28 起 /m/<id> 必须带 exp+sig（无签名的裸链接 403）。
        # 这里直接用网关自己的签名函数加签，测的是"链接返回什么类型"，不是鉴权。
        sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
        # 签名用的密钥在网关的 env 里，本进程没有继承 —— 从同一个文件读进来。
        os.environ.setdefault("HERMESLINK_MEDIA_KEY", env_value("HERMESLINK_MEDIA_KEY"))
        from hermeslink_gateway import media_sign
        exp, sig = media_sign.sign(mid)
        signed_link = f"{BASE}/m/{mid}?exp={exp}&sig={sig}"
        async with session.get(signed_link) as r:
            disp = r.headers.get("Content-Disposition", "")
            check("the link serves the real type", r.headers.get("Content-Type") == "image/png",
                  f"type={r.headers.get('Content-Type')}")
            check("the link opens inline, not as a download", disp.startswith("inline"), f"disposition={disp}")
            check("no sniffing escape hatch is left open",
                  r.headers.get("X-Content-Type-Options") == "nosniff",
                  f"X-Content-Type-Options={r.headers.get('X-Content-Type-Options')!r}")

        # Media is content-addressed, so it must be cacheable: with `no-store` the App re-downloaded
        # every picture on every open (measured: two views, two fetches, an empty Coil disk cache), and
        # a 2 MB screenshot on a thin link then blew the read timeout.
        async with session.get(signed_link) as r:
            cc = r.headers.get("Cache-Control", "")
            check("media is cacheable (content-addressed)",
                  "immutable" in cc and "no-store" not in cc, f"Cache-Control={cc!r}")

        # 2. no type at all: magic bytes decide
        body2 = PNG + b"\x00" * 8   # different hash, same magic
        up2 = await upload(session, body2, {"Authorization": f"Bearer {tok}",
                                           "X-SHA256": hashlib.sha256(body2).hexdigest()})
        check("an unlabelled upload is sniffed", up2.get("content_type") == "image/png",
              f"reported={up2.get('content_type')}")

        # 3. a specific declaration still wins
        pdf = b"%PDF-1.4\n%probe\n"
        up3 = await upload(session, pdf, {"Authorization": f"Bearer {tok}",
                                         "X-SHA256": hashlib.sha256(pdf).hexdigest(),
                                         "Content-Type": "application/pdf",
                                         "X-Filename": f"wrong-{RUN}.txt"})
        check("a specific declared type beats the filename", up3.get("content_type") == "application/pdf",
              f"reported={up3.get('content_type')}")

        # 4. dedupe reports the stored type, not the second caller's claim
        up4 = await upload(session, PNG, {"Authorization": f"Bearer {tok}",
                                         "X-SHA256": hashlib.sha256(PNG).hexdigest(),
                                         "Content-Type": "application/octet-stream"})
        check("a dedupe hit echoes the stored type", up4.get("deduped") is True
              and up4.get("content_type") == "image/png",
              f"deduped={up4.get('deduped')} type={up4.get('content_type')}")

    bad = results.count(False)
    print(f"\n{len(results) - bad}/{len(results)} passed")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
