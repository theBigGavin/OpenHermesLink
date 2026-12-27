#!/usr/bin/env python3
"""跑一条门禁并把结果追加到 gate_results.jsonl（仪表盘读的就是这个文件）。

为什么要有这个文件：门禁的价值在于「能被别人复现」，而贴在聊天里的输出谁也查不到。每条记录含脚本名、
开始时间、耗时、PASS/FAIL 行数与末行摘要，仪表盘按脚本取最新一条显示。

    .venv/bin/python gw/tests/record_gate.py queue_test.py
    .venv/bin/python gw/tests/record_gate.py device_queue_nav.py --timeout 900
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

TESTS = Path(__file__).resolve().parent
RESULTS = TESTS / "gate_results.jsonl"
# GATE_PYTHON exists because this project's venv is a *symlinked* venv: its interpreter is the shared
# tool python, and gates that insert `/home/user/.hermes/hermes-agent` into sys.path then lose the
# venv's site-packages (`ModuleNotFoundError: aiohttp`, 0P/0F). Pointing GATE_PYTHON at the real
# interpreter and PYTHONPATH at the venv's site-packages is what makes those gates runnable.
PYTHON = os.environ.get("GATE_PYTHON") or "/home/user/hermes_space/hermeslink/.venv/bin/python"


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    script = argv[0]
    timeout = 600
    if "--timeout" in argv:
        timeout = int(argv[argv.index("--timeout") + 1])
    path = TESTS / script
    if not path.exists():
        print(f"!! no such gate: {path}")
        return 2

    started = time.time()
    at = time.strftime("%Y-%m-%d %H:%M:%S")
    try:
        p = subprocess.run([PYTHON, str(path)], cwd=str(TESTS), capture_output=True, text=True, timeout=timeout)
        out = p.stdout + p.stderr
        code = p.returncode
    except subprocess.TimeoutExpired as e:
        # TimeoutExpired hands back bytes even in text mode, so decode before concatenating.
        def _txt(v):
            if v is None:
                return ""
            return v if isinstance(v, str) else v.decode("utf-8", "replace")
        out = _txt(e.stdout) + _txt(e.stderr)
        code = 124
    elapsed = round(time.time() - started, 1)

    passes = len(re.findall(r"^PASS\b", out, re.M))
    fails = len(re.findall(r"^FAIL\b", out, re.M))
    tail = [l for l in out.strip().splitlines() if l.strip()]
    record = {
        "name": path.stem,
        "script": script,
        "at": at,
        "ok": code == 0 and fails == 0,
        "exit": code,
        "passed": passes,
        "failed": fails,
        "seconds": elapsed,
        "summary": (tail[-1] if tail else "")[:200],
    }
    with RESULTS.open("a") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    print(out)
    print(f"\nrecorded -> {RESULTS.name}: {record['name']} ok={record['ok']} "
          f"{record['passed']}P/{record['failed']}F in {elapsed}s")
    return 0 if record["ok"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
