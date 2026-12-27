#!/usr/bin/env python3
"""A-424: `plugin_expected` must be the *deployed batch*, not the live development repo.

The gateway used to hash `<repo>/plugin/hermeslink/adapter.py` on every chat-detail request, so any
lane merge raised the expectation and every node lit up "upgrade available" — even though nothing
had been shipped. The expectation now comes from the marker the deploy flow writes. This test pins
those semantics hermetically (no gateway, no DB).

    python3 tools/plugin_expected_test.py
"""

from __future__ import annotations

import importlib.util
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "plugin_expected_under_test", ROOT / "gw" / "hermeslink_gateway" / "plugin_expected.py")
expected_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(expected_mod)

RESULTS: list = []


def check(label: str, ok: bool, detail: str = "") -> None:
    RESULTS.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f" — {detail}" if detail else ""), flush=True)


def main() -> int:
    with tempfile.TemporaryDirectory() as td:
        marker = Path(td) / "hermeslink-plugin-expected"
        marker.write_text("# deployed by tools/deploy_plugin_all.sh\n0.7.0+880576ef\n", encoding="utf-8")
        check("reads the value, skipping comments/blank lines",
              expected_mod.read_expected(marker) == "0.7.0+880576ef",
              expected_mod.read_expected(marker))

        # A lane merge edits the repo adapter; the deployed marker must not move with it.
        repo_adapter = Path(td) / "adapter.py"
        repo_adapter.write_text("shipped = 1\n", encoding="utf-8")
        before = expected_mod.read_expected(marker)
        repo_adapter.write_text("unshipped_lane_merge = 2\n", encoding="utf-8")
        check("repo change without a deploy leaves expected unchanged",
              expected_mod.read_expected(marker) == before == "0.7.0+880576ef",
              f"{before} -> {expected_mod.read_expected(marker)}")

        # Nothing deployed → empty, so the client (which needs both sides non-blank) stays silent.
        missing = Path(td) / "does-not-exist"
        check("missing marker → empty (no false prompt)",
              expected_mod.read_expected(missing) == "", repr(expected_mod.read_expected(missing)))

    ok = all(RESULTS)
    print(f"\n{sum(RESULTS)}/{len(RESULTS)} passed")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
