"""Signed, expiring media URLs.

`/m/<media_id>` used to be a bare capability URL: no auth, no expiry, no revocation. Anything that
leaked one — a log line, a forwarded link, the project board — kept working forever, and chat
attachments ride the same route (assessed 2026-10-28). The owner's decision: signed links with a
24-hour window, and no unsigned fallback.

What this does NOT try to be: DRM or per-user authorisation. It bounds the blast radius of a leaked
link in time, which is the failure we actually have.

Key: `HERMESLINK_MEDIA_KEY` (hex). Rotating it invalidates every outstanding link — that is the
point (and the cost: images in old messages need a re-sign, which the App does on 403).
"""
from __future__ import annotations

import hashlib
import hmac
import os
import time
from typing import Optional

DEFAULT_TTL_S = 24 * 3600
# A link is valid a little past its exp so a phone with a slow clock is not punished for seconds.
CLOCK_SKEW_S = 120


def key() -> bytes:
    raw = (os.environ.get("HERMESLINK_MEDIA_KEY") or "").strip()
    if not raw:
        raise RuntimeError("HERMESLINK_MEDIA_KEY is not set — media links cannot be signed")
    return raw.encode()


def _mac(media_id: str, exp: int) -> str:
    msg = f"m|{media_id}|{exp}".encode()
    return hmac.new(key(), msg, hashlib.sha256).hexdigest()[:32]


def sign(media_id: str, ttl_s: int = DEFAULT_TTL_S, now: Optional[int] = None) -> tuple[int, str]:
    """(exp, sig) for *media_id*."""
    exp = int((now if now is not None else time.time()) + ttl_s)
    return exp, _mac(media_id, exp)


def verify(media_id: str, exp: str | int, sig: str, now: Optional[int] = None) -> bool:
    """True only for a signature we issued, not yet expired."""
    try:
        exp_i = int(exp)
    except (TypeError, ValueError):
        return False
    if not media_id or not sig:
        return False
    if exp_i + CLOCK_SKEW_S < int(now if now is not None else time.time()):
        return False
    return hmac.compare_digest(_mac(media_id, exp_i), sig)


def query(media_id: str, ttl_s: int = DEFAULT_TTL_S) -> str:
    """`exp=…&sig=…` — the query string to append to /m/<id>."""
    exp, sig = sign(media_id, ttl_s)
    return f"exp={exp}&sig={sig}"
