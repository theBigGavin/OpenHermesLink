"""Redaction for anything that is persisted or shipped to a device.

Why this module exists: the audit trail stores tool arguments so a turn can be reconstructed,
and tool arguments are exactly where credentials live — `export TOKEN=…`, `curl -H
'Authorization: Bearer …'`, `psql postgres://user:pass@…`. Measured 2026-10-28: 441 rows
carried `Bearer `, 237 carried `TOKEN=`, and one row carried the live gateway app token. Any
paired device can read that table through /api/v1/audit.

Rules:
  * key-based first (a dict key named token/secret/password/…  → its value is masked whole);
  * then pattern-based inside free text (Bearer …, TOKEN=…, sk-…, postgres://u:p@…);
  * never raise: redaction must not be able to break a write. A failed scrub returns a marker.
"""
from __future__ import annotations

import re
from typing import Any, Sequence

MASK = "***"

# Keys whose value is a credential regardless of its shape.
_SENSITIVE_KEY = re.compile(
    r"(token|secret|passwd|password|api[_-]?key|authorization|cookie|credential|private[_-]?key)",
    re.I,
)

_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # Authorization headers, the most common shape in this codebase.
    (re.compile(r"(?i)\b(bearer\s+)[A-Za-z0-9._\-+/=]{8,}"), r"\1" + MASK),
    # NAME=value where NAME looks like a credential (covers export TOKEN=…, --api-key=…).
    (
        re.compile(
            r"(?i)\b([A-Za-z0-9_]*(?:TOKEN|SECRET|PASSWORD|PASSWD|API[_-]?KEY)[A-Za-z0-9_]*"
            r"\s*[=:]\s*)(['\"]?)([^\s'\"]{4,})"
        ),
        r"\1\2" + MASK,
    ),
    # Provider-style keys.
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}"), "sk-" + MASK),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"), "ghx_" + MASK),
    # Credentials embedded in a DSN.
    (re.compile(r"(?i)\b(postgres(?:ql)?://[^:/@\s]+:)([^@\s]+)(@)"), r"\1" + MASK + r"\3"),
)

MAX_DEPTH = 12


def redact_text(text: str, secrets: Sequence[str] = ()) -> str:
    # Exact secrets first: a live credential must never survive because its *shape* did not
    # match a pattern (measured: a row held a 20-char fragment of the app token, and one held the
    # token verbatim inside a `_raw` blob). Shapes are a net; this is the guarantee.
    for secret in secrets:
        if len(secret) >= 8 and secret in text:
            text = text.replace(secret, MASK)
    for pattern, repl in _PATTERNS:
        text = pattern.sub(repl, text)
    return text


def redact(value: Any, depth: int = 0, secrets: Sequence[str] = ()) -> Any:
    """Return a redacted copy of *value* (dicts/lists/strings). Never raises."""
    if depth > MAX_DEPTH:
        return "…"
    try:
        if isinstance(value, dict):
            out = {}
            for k, v in value.items():
                if _SENSITIVE_KEY.search(str(k)):
                    out[k] = MASK if v not in (None, "") else v
                else:
                    out[k] = redact(v, depth + 1, secrets)
            return out
        if isinstance(value, (list, tuple)):
            return [redact(v, depth + 1, secrets) for v in value]
        if isinstance(value, str):
            return redact_text(value, secrets)
        return value
    except Exception:  # noqa: BLE001 - a scrub must never block the write it protects
        return MASK
