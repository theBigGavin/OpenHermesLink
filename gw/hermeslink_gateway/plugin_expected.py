"""The plugin version the swarm is *supposed* to be running — a deployed-batch fact.

Before A-424 (2026-11-25) the gateway computed ``plugin_expected`` by hashing the adapter in the
**live development repo** (``<repo>/plugin/hermeslink/adapter.py``). Any lane merge bumped that
hash, so every node immediately showed "upgrade available" even though nothing had been shipped —
the dev working tree was being treated as "the version you should have installed".

The honest source is the version the deploy flow actually pushed. ``tools/deploy_plugin_all.sh``
(and ``tools/sync-plugin.sh`` for a single host) write it here as
``<plugin.yaml version>+<sha256(adapter.py)[:8]>``; the gateway only reads it. With no deploy
recorded the value is the empty string, and the client renders no prompt (it requires both sides
non-blank) — "never deployed" must not masquerade as "behind".
"""

from __future__ import annotations

import os
from pathlib import Path


def _default_file() -> Path:
    explicit = os.environ.get("HERMESLINK_PLUGIN_EXPECTED_FILE")
    if explicit:
        return Path(explicit).expanduser()
    home = os.environ.get("HERMES_HOME") or "~/.hermes"
    return Path(home).expanduser() / "hermeslink-plugin-expected"


def read_expected(path: "Path | None" = None) -> str:
    """The recorded deployed plugin version, or ``""`` when none is recorded.

    The first non-empty, non-comment line wins (a file with a trailing note is still valid). Any
    read error is "not recorded", never an exception — a missing marker must not break the chat
    detail endpoint.
    """
    marker = path or _default_file()
    try:
        text = marker.read_text(encoding="utf-8")
    except OSError:
        return ""
    for line in text.splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            return stripped
    return ""
