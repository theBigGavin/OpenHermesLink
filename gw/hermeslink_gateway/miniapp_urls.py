"""Canonicalise mini-app manifest URLs onto the client's pinned direct leg (M-433).

The App loads a mini app in its **own** WebView and only accepts the deployment's
self-signed wildcard leaf for the ``*.d.example.com`` namespace. A manifest ``url`` on the
public tunnel namespace (``<name>.example.com``, a Cloudflare leaf) is therefore rejected by
the TLS challenge and the page renders blank (M-428/M-431) — and it makes
``ops/checks/miniapp_hosts_trusted.sh`` dial the relay IP with that SNI, where a *foreign*
leaf answers (measured 2026-11-28: ``ss.example.com`` → ``CN=*.lqai.cn``). Publishing that
pin would mean telling every client to trust a third party's certificate, which is the one
thing the trust set must never do.

Node declarations have shipped both shapes (``nodestatus`` = ``https://gateway.example.com/...``,
``stockscan`` = ``https://ss.example.com``, see M-428). Rather than depend on every node
author getting it right, the gateway — the one place that serves the manifest — canonicalises
each entry to the direct leg and keeps the declared tunnel URL as ``public_url`` for the
system browser. This mirrors the shared client predicate
(``shared/.../MiniAppEndpoints.kt``): the direct leg is ``<name>.d.example.com``.

Pure string logic, no I/O — unit-tested without a gateway process.
"""

from __future__ import annotations

from typing import Any, Dict, Tuple
from urllib.parse import urlsplit, urlunsplit

# The pinned namespace the client trusts; the gateway must never serve an app off it.
DIRECT_SUFFIX = ".d.example.com"
# The public/Cloudflare namespace: a browser-only leg, its leaf is not in the trust set.
TUNNEL_SUFFIX = ".example.com"
# Every deployment serves the ``*.d`` miniapp leg through nginx on 50191 (prod and the
# staging direct leg share the port, see ops/docs/env-facts.md); the rest of the manifest
# already carries the same ``:50191``.
DIRECT_LEG_PORT = 50191


def is_direct_leg(url: str) -> bool:
    """True iff ``url``'s host is inside the pinned ``*.d.example.com`` namespace."""
    parts = _split(url)
    return bool(parts and parts.hostname and parts.hostname.endswith(DIRECT_SUFFIX))


def direct_leg_url(url: str) -> Tuple[str, bool]:
    """Return ``(canonical_url, changed)``.

    A tunnel-namespace URL is rewritten to ``<name>.d.example.com:50191`` (path/query kept);
    anything already on the direct leg, or on an unrelated host, is returned untouched.
    """
    if not url:
        return url, False
    parts = _split(url)
    if parts is None or not parts.hostname:
        return url, False
    host = parts.hostname
    if host.endswith(DIRECT_SUFFIX) or not host.endswith(TUNNEL_SUFFIX):
        return url, False
    name = host[: -len(TUNNEL_SUFFIX)]
    if not name:
        return url, False
    netloc = f"{name}{DIRECT_SUFFIX}:{DIRECT_LEG_PORT}"
    canonical = urlunsplit((parts.scheme or "https", netloc, parts.path or "/", parts.query, parts.fragment))
    return canonical, True


def canonical_app(app: Dict[str, Any]) -> Tuple[Dict[str, Any], bool]:
    """Canonicalise one manifest row. Returns ``(row, changed)``.

    On a rewrite the declared tunnel URL is preserved as ``raw.public_url`` (the browser leg);
    an explicit ``public_url`` already present is never overwritten.
    """
    url = str(app.get("url") or "")
    canonical, changed = direct_leg_url(url)
    if not changed:
        return app, False
    out = dict(app)
    out["url"] = canonical
    raw = out.get("raw")
    raw = dict(raw) if isinstance(raw, dict) else {}
    raw.setdefault("public_url", url)
    out["raw"] = raw
    return out, True


def _split(url: str):
    try:
        return urlsplit(url.strip())
    except ValueError:
        return None
