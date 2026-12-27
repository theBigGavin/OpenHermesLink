#!/usr/bin/env python3
"""Check that a UI dump from the device does not contain the app token.

`uiautomator dump` used to expose the token field's raw value; the field now carries the
Compose `password()` semantics, so the dump must no longer contain the secret.
"""

import re
import os
import subprocess
import sys
from pathlib import Path

ENV = Path("/home/user/.hermes/hermeslink-gw.env")
# 通过环境变量给出（不在仓库里写死个人账号）：ADB_HOST=user@host
HOST = os.environ.get("ADB_HOST", "user@host")


def token() -> str:
    for line in ENV.read_text().splitlines():
        if line.startswith("HERMESLINK_APP_TOKEN="):
            return line.split("=", 1)[1].strip()
    raise SystemExit("no token in env file")


def main() -> int:
    secret = token()
    out = subprocess.run(
        ["ssh", "-o", "BatchMode=yes", HOST,
         "export PATH=$HOME/android-sdk/platform-tools:$PATH; "
         "adb shell uiautomator dump /sdcard/chk.xml >/dev/null 2>&1; adb shell cat /sdcard/chk.xml"],
        capture_output=True, text=True, timeout=120,
    ).stdout
    leaked = secret in out
    print("token in UI dump:", "LEAKED" if leaked else "not present ✅")
    fields = [re.search(r'text="([^"]*)"', m.group(0)).group(1)
              for m in re.finditer(r"<node[^>]*>", out) if "EditText" in m.group(0)]
    print("EditText values (truncated):", [v[:16] for v in fields])
    print("password attribute present:", "password=\"true\"" in out)
    return 1 if leaked else 0


if __name__ == "__main__":
    sys.exit(main())
