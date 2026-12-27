"""Plugin version string — one definition, read fresh every time it is asked.

The version the gateway shows under a node is ``<plugin.yaml version>+<sha256(adapter.py)[:8]>``.
The hash (not the hand-written yaml number) is what tells "this node runs the code we just
shipped" apart from "this node still runs last week's copy", so it must be the hash of the
adapter file **present for this process** and it must be re-read at report time.

Why this module exists (A-424, 2026-11-25): the adapter used to freeze the value once at import
(``PLUGIN_VERSION = _plugin_version()``) and ship it only in the ``hello`` frame at connect.
Hermes' in-process ``reload-plugins`` re-discovers code and re-wires live adapters but does **not**
reconnect the link, so the gateway kept the version captured at the previous process start — the
node reported a hash that lagged the code on disk by exactly one deploy. Moving the computation
here (stdlib-only, callable any time) lets the adapter report the value fresh on every frame and
lets a hermetic test load/rewrite/re-read it without the whole Hermes core.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Optional


def _yaml_version(plugin_yaml: Path) -> str:
    try:
        for line in plugin_yaml.read_text(encoding="utf-8").splitlines():
            if line.startswith("version:"):
                return line.split(":", 1)[1].strip()
    except Exception:  # noqa: BLE001 - a version string must never break the link
        pass
    return "unknown"


def plugin_version(plugin_dir: Optional[Path] = None) -> str:
    """``<plugin.yaml version>+<8-char sha256 of adapter.py>`` for one plugin directory.

    Called with no argument it resolves its own directory, so ``adapter.py`` and the gateway can
    share one definition. A read failure degrades to a stable string instead of raising.
    """
    base = Path(plugin_dir) if plugin_dir is not None else Path(__file__).resolve().parent
    version = _yaml_version(base / "plugin.yaml")
    try:
        digest = hashlib.sha256((base / "adapter.py").read_bytes()).hexdigest()[:8]
    except Exception:  # noqa: BLE001
        digest = "nohash"
    return f"{version}+{digest}"
