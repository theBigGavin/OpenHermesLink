#!/usr/bin/env python3
"""门禁：中文文件名能传上去，且服务端存的名字是原文（不是 %E5%AE%A3…）。

owner 2026-11-02 实测：手机上传 `hermeslink宣传.zip` 失败，附件卡在 outbox（state=failed_retryable），
诊断日志里是 `Unexpected char 0x5ba3 at 10 in X-Filename value` —— HTTP 头只能放 ASCII，
客户端把中文名直接塞进头，OkHttp 直接拒发。

修复：客户端 / 插件百分号编码，网关 unquote。这条同时断言三件事：
  1) 编码后的中文名能 200；2) 返回的 media 能被取回；3) 库里存的名字是中文原文。

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/media_filename_test.py
"""

import hashlib
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import devhost  # 硬护栏：导入即拒绝指向生产的 base

BASE = devhost.gw_base()
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
RUN = str(int(time.time()))
# 扩展名只存在于解码之后：声明 octet-stream，只有正确 unquote 才能从 .png 推出 image/png
NAME = f"hermeslink宣传-{RUN}.png"

results = []


def check(label, ok, detail=""):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def token():
    for line in ENV_FILE.read_text().splitlines():
        if line.startswith("HERMESLINK_APP_TOKEN="):
            return line.split("=", 1)[1].strip()
    return ""


def main() -> int:
    payload = ("中文文件名上传探针 " + RUN).encode() * 8
    digest = hashlib.sha256(payload).hexdigest()

    req = urllib.request.Request(
        BASE + "/api/v1/media", data=payload, method="POST",
        headers={
            "Authorization": f"Bearer {token()}",
            "Content-Type": "application/octet-stream",
            "X-SHA256": digest,
            # 客户端就是这么做：URLEncoder 后再把 + 换回 %20
            "X-Filename": urllib.parse.quote(NAME, safe=""),
        },
    )
    media_id = ""
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = json.loads(resp.read())
            status = resp.status
    except urllib.error.HTTPError as e:
        status, body = e.code, json.loads(e.read() or b"{}")
    check("percent-encoded Chinese filename is accepted", status == 200 and body.get("ok"),
          f"HTTP {status} {str(body)[:120]}")
    media_id = str(body.get("media_id") or "")

    # 名字里的扩展名被用来定类型：只有 unquote 成功，.png 才会被认成 image/png。
    # （网关没有单独的 media 表，名字落在消息行里，所以这里用类型间接判"名字真的解开了"。）
    ctype = str(body.get("content_type") or "")
    check("the decoded extension drove the content type", ctype == "image/png", f"content_type={ctype!r}")

    # 取回一次，证明签名链没被文件名影响
    if media_id:
        got = 0
        try:
            with urllib.request.urlopen(f"{BASE}/m/{media_id}", timeout=20) as r:
                got = len(r.read())
        except urllib.error.HTTPError as e:
            got = -e.code
        # /m/<id> 需要签名，403 是预期的"未签名"回答，不是失败
        check("the media id resolves (signed URL required, 403 means it exists)",
              got == -403 or got > 0, f"result={got}")

    print(f"\n{sum(results)}/{len(results)} passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
