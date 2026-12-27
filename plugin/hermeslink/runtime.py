"""Current-model resolution for the `runtime` op (issue #21).

The App needs to know which model a conversation is using without the user having to type
``/model`` first. The only honest source is the session's own row in ``~/.hermes/state.db``
(``sessions.model``) — ``hermes config get model.default`` lies for the App's purpose: it
returns the *profile default*, while ``/model`` only writes ``sessions.model`` (measured:
config=smart-auto while the live session ran deepseek-v4.1-flash).

This module is deliberately **stdlib-only** so it can be unit-tested without the Hermes core.
``adapter.py`` imports ``gateway.*`` at module scope, which is why the DB/redaction logic lives
here rather than in the adapter: a test that only needs ``sqlite3`` + ``urllib`` must not have
to pull in the whole core just to answer "which model wins, the session or the config?".
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit, urlunsplit

#: Query-parameter names whose value is a credential. A base URL must never ship a key to a
#: paired device, whatever its shape.
_SENSITIVE_QUERY_KEYS = {
    "key", "api_key", "apikey", "token", "secret", "password", "passwd",
    "auth", "authorization", "sig", "signature", "credential", "api-key",
}


def redact_base_url(url: str) -> str:
    """Strip credentials from a base URL: userinfo and sensitive query values.

    Never raises: redaction must not be able to break the runtime frame that carries it.
    A URL we cannot parse collapses to ``***`` rather than leaking whatever was inside.
    """
    if not url:
        return ""
    try:
        parts = urlsplit(url)
        netloc = parts.netloc
        # https://user:pass@host -> https://host (a key cannot hide in userinfo any more).
        if "@" in netloc:
            netloc = netloc.rsplit("@", 1)[-1]
        query = ""
        if parts.query:
            kept = []
            for pair in parts.query.split("&"):
                key, _, value = pair.partition("=")
                if key.lower() in _SENSITIVE_QUERY_KEYS:
                    kept.append(f"{key}=***")
                else:
                    kept.append(pair)
            query = "&".join(kept)
        return urlunsplit((parts.scheme, netloc, parts.path, query, parts.fragment))
    except Exception:  # noqa: BLE001 - a scrub must never take the frame down
        return "***"


def read_session_model(state_db: Path, session_key: str) -> Optional[str]:
    """``sessions.model`` for one session key, or None when the row/column is absent.

    Read-only open with a short timeout: a locked or corrupt DB answers None (the caller then
    falls back to the profile default) instead of blocking the node's link.
    """
    if not state_db or not state_db.is_file() or not session_key:
        return None
    try:
        con = sqlite3.connect(f"file:{state_db}?mode=ro", uri=True, timeout=2)
        try:
            row = con.execute(
                "SELECT model FROM sessions WHERE session_key = ?", (session_key,)
            ).fetchone()
        finally:
            con.close()
    except Exception:  # noqa: BLE001 - "cannot read" is "no override", never a crash
        return None
    if row is None:
        return None
    model = str(row[0] or "").strip()
    return model or None


def _first_session_model(state_db, session_key: str) -> Optional[str]:
    """``sessions.model`` across one or many candidate state.db files.

    A routed profile keeps its session rows in its own home
    (``~/.hermes/profiles/<name>/state.db``), not the default one — so a caller that only
    checks the default home would report "no override" for a chat that really has one.
    """
    if isinstance(state_db, (list, tuple)):
        for db in state_db:
            model = read_session_model(db, session_key)
            if model:
                return model
        return None
    return read_session_model(state_db, session_key)


def resolve_runtime(session_key: str, state_db, config: Optional[dict]) -> dict:
    """The single source of truth for "current model of a session".

    Returns ``{"model", "provider", "base_url"}``:
      * ``model``    — ``sessions.model`` for the session key, else ``model.default``;
      * ``provider`` — ``model.provider`` (the profile's default provider slug);
      * ``base_url`` — ``model.base_url`` with credentials redacted.

    ``config`` is the dict ``_load_gateway_config()`` returns (or a test double). The model name
    is the value ``/model`` actually writes; provider/base_url are config-level because Hermes
    stores only the model name on the session row (there is no per-session provider column).
    ``state_db`` is a single Path or an iterable of Paths (the default home plus each profile home).
    """
    model_cfg = (config or {}).get("model") or {}
    if not isinstance(model_cfg, dict):
        model_cfg = {}
    model = _first_session_model(state_db, session_key)
    if not model:
        model = str(model_cfg.get("default") or "").strip()
    provider = str(model_cfg.get("provider") or "").strip()
    base_url = str(model_cfg.get("base_url") or "").strip()
    return {
        "model": model,
        "provider": provider,
        "base_url": redact_base_url(base_url),
    }
