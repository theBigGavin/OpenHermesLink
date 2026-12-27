#!/usr/bin/env python3
"""HO-3 的可复跑门禁：假包源下把「更新气泡」四态跑出来（在 m1 上跑）。

判据（全部来自 App 自己的输出，不是本脚本推测）：
  1. `phase_trace` 覆盖 available / downloading / ready / failed 四态（跨两次运行合并）；
  2. 坏 sha 的那次：`outcome=failed attempts=3`（重试 3 次才放弃）；
  3. 好 sha 的那次：`outcome=ready`，且再要一次是 `reuse=hit`（sha256 复用命中）。

用法：python3 tools/check_update_states.py
退出码 0 = 全绿。
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time

REPO = os.path.expanduser("~/hermeslink/macos")
CACHE = os.path.expanduser("~/Library/Caches/HermesLink/updates/HermesLink-999.dmg")
STATES = {"available", "downloading", "ready", "failed"}


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def run_states(url: str, sha: str) -> dict:
    out = subprocess.run(["swift", "run", "--skip-build", "HermesLink",
                          "--update-states", url, sha],
                         cwd=REPO, capture_output=True, text=True, timeout=600)
    text = out.stdout + out.stderr
    res = {"raw": text, "code": out.returncode}
    for line in text.splitlines():
        if line.startswith("phase_trace="):
            res["trace"] = [s for s in line.split("=", 1)[1].split(",") if s]
        elif line.startswith("outcome="):
            m = re.search(r"attempts=(\d+) bytes=(\d+)/(\d+) source=(\S+)", line)
            res["outcome"] = line.split()[0].split("=", 1)[1]
            if m:
                res["attempts"] = int(m.group(1))
                res["bytes"] = (int(m.group(2)), int(m.group(3)))
                res["source"] = m.group(4)
        elif line.startswith("reuse="):
            res["reuse"] = line.split("=", 1)[1].strip()
    return res


def main() -> int:
    tmp = tempfile.mkdtemp(prefix="hl-update-")
    dmg = os.path.join(tmp, "fake.dmg")
    with open(dmg, "wb") as f:
        f.write(os.urandom(2 * 1024 * 1024))     # 2 MB 假包：够看字节数与进度
    good = hashlib.sha256(open(dmg, "rb").read()).hexdigest()
    bad = "0" * 64

    port = free_port()
    srv = subprocess.Popen([sys.executable, "-m", "http.server", str(port),
                            "--bind", "127.0.0.1", "--directory", tmp],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        time.sleep(1.0)
        url = f"http://127.0.0.1:{port}/fake.dmg"
        if os.path.exists(CACHE):
            os.remove(CACHE)

        bad_run = run_states(url, bad)
        good_run = run_states(url, good)

        seen = set(bad_run.get("trace", [])) | set(good_run.get("trace", []))
        checks = []
        checks.append(("四态齐全", STATES <= seen, f"seen={sorted(seen)}"))
        checks.append(("坏 sha → failed 且用完 3 次",
                       bad_run.get("outcome") == "failed" and bad_run.get("attempts") == 3,
                       f"outcome={bad_run.get('outcome')} attempts={bad_run.get('attempts')}"))
        checks.append(("好 sha → ready 且字节数正确",
                       good_run.get("outcome") == "ready" and good_run.get("bytes", (0, 0))[0] == 2 * 1024 * 1024,
                       f"outcome={good_run.get('outcome')} bytes={good_run.get('bytes')} source={good_run.get('source')}"))
        checks.append(("sha256 复用命中", good_run.get("reuse") == "hit",
                       f"reuse={good_run.get('reuse')}"))

        ok = all(c[1] for c in checks)
        print(f"update_states={sum(1 for c in checks[:1] if c[1]) and len(STATES)}/4 "
              f"checks={sum(1 for c in checks if c[1])}/{len(checks)}")
        for name, passed, detail in checks:
            print(f"  [{'绿' if passed else '红'}] {name}: {detail}")
        if not ok:
            print("---- bad run ----");  print(bad_run.get("raw", "")[-800:])
            print("---- good run ----"); print(good_run.get("raw", "")[-800:])
        return 0 if ok else 1
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except Exception:
            srv.kill()
        shutil.rmtree(tmp, ignore_errors=True)
        if os.path.exists(CACHE):
            os.remove(CACHE)


if __name__ == "__main__":
    sys.exit(main())
