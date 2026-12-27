#!/usr/bin/env python3
"""HermesLink 项目页：一个只读的服务，把「计划到哪一步、哪条门禁证明」放在一页里。

设计取舍：
  * 只读。这个页面永远不写仓库、不跑发版、不动数据库——看板能改状态，状态就会说谎。
  * 每个数字都有出处（collect.py 里跑的哪条命令），页面把出处一起显示，读者可以自己复跑。
  * 上游失败显示 error，不显示 0：测试没跑过和测试全绿是两件事。
  * 无外部依赖（stdlib），监听 127.0.0.1，凭 8899 端口只给本机与隧道用。

    python3 tools/dashboard/server.py --port 8899
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import collect  # noqa: E402

HERE = Path(__file__).resolve().parent
DIST = HERE / "dist"
URL_BASE = "/"


class Handler(BaseHTTPRequestHandler):
    server_version = "HermesLinkBoard/1.0"

    def log_message(self, fmt: str, *args) -> None:  # quieter than the default access log
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _send(self, code: int, body: bytes, ctype: str, cache: str = "no-store") -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        # Self-hosted only: the page talks to nothing but this server.
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
                         "script-src 'self' 'unsafe-inline'; font-src 'self'; connect-src 'self'")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802 - stdlib naming
        path = self.path.split("?")[0]
        if path == "/api/status":
            try:
                payload = json.dumps(collect.collect(), ensure_ascii=False).encode()
                self._send(200, payload, "application/json; charset=utf-8")
            except Exception as e:  # noqa: BLE001 - the page must survive a bad reading
                self._send(500, json.dumps({"error": f"{type(e).__name__}: {e}"}).encode(),
                           "application/json; charset=utf-8")
            return
        if path == "/healthz":
            self._send(200, b"ok", "text/plain; charset=utf-8")
            return

        # Static files from dist/ (built by npm run build); everything else falls back to index.html.
        rel = path.lstrip("/") or "index.html"
        target = (DIST / rel).resolve()
        if DIST in target.parents or target == DIST:
            if target.is_file():
                ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
                cache = "max-age=31536000, immutable" if "/assets/" in str(target) else "no-store"
                self._send(200, target.read_bytes(), ctype, cache)
                return
        index = DIST / "index.html"
        if index.is_file():
            self._send(200, index.read_bytes(), "text/html; charset=utf-8")
            return
        self._send(500, b"dist/index.html missing - run: npm ci && npm run build", "text/plain; charset=utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8899)
    ap.add_argument("--host", default="127.0.0.1")
    args = ap.parse_args()
    httpd = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"hermeslink board on http://{args.host}:{args.port}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
