#!/usr/bin/env python3
"""Runner forwarder for the M-1011 attachment download lifecycle gate.

The criteria body is `gw/tests/attachment_download_lifecycle.py` (the story's `<gate>.py`
path). `gw/tests/run_device_gates.sh:66` only collects `device_*.py` / `*_test.py`, and the
explicit `0.7.x` sweep filter is a substring match (`--gates attachment_download_lifecycle`
→ `device_attachment_download_lifecycle.py`); both `ops/checks/attachment_download_lifecycle.sh`
and `ops/checks/device_attachment_download_lifecycle.sh` call `device_gate_main
gw/tests/device_attachment_download_lifecycle.py`. So this file stays as the sweep-collected
entry point and delegates to the canonical body unchanged.

No assertions live here; it only delegates, so the sweep and the `--kind check` shell can never
drift apart.

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_attachment_download_lifecycle.py
"""

from __future__ import annotations

import runpy
import sys
from pathlib import Path

_BODY = Path(__file__).resolve().with_name("attachment_download_lifecycle.py")


def main() -> int:
    if not _BODY.is_file():
        print(f"FAIL script_present — 被测树里没有 {_BODY}", flush=True)
        print("fails=1", flush=True)
        return 1
    runpy.run_path(str(_BODY), run_name="__main__")
    return 0


if __name__ == "__main__":
    sys.exit(main())
