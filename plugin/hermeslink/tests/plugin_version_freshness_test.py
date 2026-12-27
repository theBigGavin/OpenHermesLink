#!/usr/bin/env python3
"""A-424: the node's self-reported plugin version must track the loaded adapter, not a frozen snapshot.

The bug had two halves. (1) The adapter computed the version once at import
(``PLUGIN_VERSION = _plugin_version()``) and shipped it only in the ``hello`` frame at connect.
Hermes' in-process ``reload-plugins`` re-discovers code without reconnecting the link, so the
gateway kept the previous deploy's hash and the client showed "upgrade available" forever. (2) The
value must travel on every heartbeat so a reload is visible without a reconnect.

This test drives the real adapter (gateway stubbed) and asserts:
  * ``_plugin_version()`` equals ``<plugin.yaml version>+<sha256(adapter.py)[:8]>`` right now;
  * the heartbeat payload carries that value;
  * no frozen ``PLUGIN_VERSION`` global survives to shadow it.

    python3 plugin/hermeslink/tests/plugin_version_freshness_test.py
"""

from __future__ import annotations

import hashlib
import importlib.util
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "plugin"))

# Reuse the gateway stub installer from plugin/tests/media_direct_preference_test.py (same package
# shape). Importing it installs the stubs and imports the adapter at its module scope.
_media_test = ROOT / "plugin" / "tests" / "media_direct_preference_test.py"
_spec = importlib.util.spec_from_file_location("hl_media_test_stubs", _media_test)
_spec.loader.exec_module(importlib.util.module_from_spec(_spec))

from hermeslink import adapter as adapter_mod  # noqa: E402
from hermeslink import version as version_mod  # noqa: E402

RESULTS: list = []


def check(label: str, ok: bool, detail: str = "") -> None:
    RESULTS.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f" — {detail}" if detail else ""), flush=True)


def main() -> int:
    plugin_dir = ROOT / "plugin" / "hermeslink"
    expected = version_mod.plugin_version(plugin_dir)

    check("_plugin_version equals <yaml>+<sha256(adapter.py)[:8]>",
          adapter_mod._plugin_version() == expected, f"{adapter_mod._plugin_version()} vs {expected}")

    # RED control: a frozen snapshot cannot equal a rewritten adapter's hash.
    digest_now = hashlib.sha256((plugin_dir / "adapter.py").read_bytes()).hexdigest()[:8]
    check("self-report carries the current adapter hash",
          adapter_mod._plugin_version().endswith(digest_now), digest_now)

    # The heartbeat must carry the version, so an in-process reload reaches the gateway on its own.
    class _Shell:
        node_id = "test-node"
        _since_seq = 0

    frame = adapter_mod.HermesLinkAdapter._ping_frame(_Shell())
    check("ping frame carries plugin_version", frame.get("plugin_version") == expected,
          str(frame.get("plugin_version")))
    check("ping frame keeps op/node/since_seq", frame.get("op") == "ping"
          and frame.get("node") == "test-node" and "since_seq" in frame, str(sorted(frame)))

    # No frozen global left to shadow the fresh read.
    check("no frozen PLUGIN_VERSION global", not hasattr(adapter_mod, "PLUGIN_VERSION"))
    check("adapter delegates to version.plugin_version",
          "_version.plugin_version" in Path(adapter_mod.__file__).read_text(encoding="utf-8"))

    ok = all(RESULTS)
    print(f"\n{sum(RESULTS)}/{len(RESULTS)} passed")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
