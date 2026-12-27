#!/usr/bin/env python
"""The gateway serves every mini app on the client's pinned direct leg (M-433).

The field judge ``ops/checks/miniapp_hosts_trusted.sh`` reads ``/api/v1/manifest`` and, for
each host, dials the relay IP and asserts the served leaf is in ``cert_pins``. A manifest
``url`` on the public tunnel namespace (``<name>.example.com``, Cloudflare leaf) breaks it in
the worst way: the SNI that answers there is a **third party's** certificate (measured
2026-11-28: ``ss.example.com`` → ``CN=*.lqai.cn``), so the only way to "pass" would be to
publish a foreign pin — telling every client to trust someone else. The App's own WebView has
the same problem from the other side (M-428/M-431): it only trusts the ``*.d`` leaf, so a
tunnel-leg entry renders blank.

So the gateway canonicalises each entry to the direct leg before it leaves ``/api/v1/manifest``
and keeps the declared tunnel URL as ``public_url`` for the system browser. This gate is
hermetic — it drives the real handler with a fake store, no gateway process and no Postgres —
and it can go red and green: a tunnel-leg row is (correctly) not trusted until it is
canonicalised.

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/miniapp_direct_leg_test.py
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from hermeslink_gateway import Gateway, Settings  # noqa: E402
from hermeslink_gateway import miniapp_urls  # noqa: E402

results: list[bool] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f" — {detail}" if detail else ""), flush=True)


def build_settings() -> Settings:
    folder = Path(tempfile.mkdtemp(prefix="hl-directleg-"))
    env_file = folder / "gateway.env"
    env_file.write_text("HERMESLINK_DB_URL=postgres://direct-leg-selftest/local\n")
    return Settings(env_file=env_file)


class _FakeStore:
    def __init__(self, rows: list[dict]) -> None:
        self._rows = rows

    async def touch_legacy_device(self, *_a, **_k) -> None:
        return None

    async def list_manifest(self):
        return [dict(r) for r in self._rows]


class _FakeRequest:
    def __init__(self, token: str) -> None:
        self.headers = {"Authorization": f"Bearer {token}"}
        self.remote = "direct-leg-selftest"
        self.query: dict = {}


async def served_apps(settings: Settings, rows: list[dict]) -> list[dict]:
    g = Gateway.__new__(Gateway)
    g.settings = settings
    g.store = _FakeStore(rows)
    resp = await g.handle_manifest(_FakeRequest(settings.app_token))
    return list(json.loads(resp.text).get("apps") or [])


def main() -> int:
    # 1. The rewrite itself: tunnel leg -> direct leg, port, path kept.
    canon, changed = miniapp_urls.direct_leg_url("https://ss.example.com")
    check("tunnel url is rewritten to the direct leg", changed and canon == "https://ss.d.example.com:50191/",
          f"got {canon}")
    canon2, ch2 = miniapp_urls.direct_leg_url("https://node-3.example.com/app/?q=1#frag")
    check("path/query/fragment survive the rewrite",
          ch2 and canon2 == "https://node-3.d.example.com:50191/app/?q=1#frag", f"got {canon2}")

    # 2. Idempotent / non-hermes hosts / already-correct entries are untouched.
    for url in ("https://ss.d.example.com:50191/",
                "https://gw.d.example.com:50191/miniapp/nodestatus/",
                "https://example.com",
                ""):
        _, ch = miniapp_urls.direct_leg_url(url)
        check(f"left untouched: {url!r}", ch is False)

    # 3. The row shape the node actually shipped for stockscan keeps its browser leg.
    row = {"node_id": "node-1", "slug": "stockscan", "title": "Stock Scan",
           "url": "https://ss.example.com", "raw": {"url": "https://ss.example.com"}}
    fixed, changed = miniapp_urls.canonical_app(row)
    check("canonical_app moves url onto the direct leg",
          changed and fixed["url"] == "https://ss.d.example.com:50191/", f"url={fixed['url']}")
    check("canonical_app preserves the tunnel url as public_url",
          fixed["raw"].get("public_url") == "https://ss.example.com", f"raw={fixed['raw']}")

    # 4. The real handler serves the canonical set (red -> green field predicate).
    settings = build_settings()
    rows = [
        row,  # stockscan as the node declared it (tunnel leg)
        {"node_id": "node-1", "slug": "web", "title": "web",
         "url": "https://web.d.example.com:50191/", "raw": {}},  # already correct
    ]
    apps = asyncio.run(served_apps(settings, rows))
    by_slug = {a["slug"]: a for a in apps}
    check("RED: the tunnel-leg host is not a pinned direct leg",
          miniapp_urls.is_direct_leg(rows[0]["url"]) is False,
          f"{rows[0]['url']} -> WebView tied to CF leaf (foreign / unpinned)")
    check("GREEN: /api/v1/manifest serves stockscan on the direct leg",
          miniapp_urls.is_direct_leg(by_slug["stockscan"]["url"]) is True,
          f"served url={by_slug['stockscan']['url']}")
    check("already-correct entries pass through unchanged",
          by_slug["web"]["url"] == "https://web.d.example.com:50191/", by_slug["web"]["url"])

    passed = sum(results)
    failed = len(results) - passed
    print(f"PASS count: {passed}, FAIL count: {failed}", flush=True)
    print(f"fails={failed}", flush=True)
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # a crash must read as a failure, not as "nothing failed"
        import traceback

        traceback.print_exc()
        check("gate crashed", False, f"{type(exc).__name__}: {exc}")
        sys.exit(1)
