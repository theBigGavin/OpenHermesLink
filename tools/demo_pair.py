#!/usr/bin/env python3
"""把模拟器上的 App 配对到**演示网关**（8893），只用于截图。

    .venv/bin/python tools/demo_pair.py

配对完成后 App 指向 http://10.0.2.2:8893；截图跑完要用 `gw/tests/device_pairing.py`
把设备重新配回生产网关，否则整套门禁会在"未配置"的 App 上跑。
"""

import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, "/home/user/hermes_space/hermeslink/gw/tests")
import device_ui as ui_mod  # noqa: E402

DEMO_ENV = Path("/home/user/.hermes/hermeslink-demo.env")
SERVER = "http://10.0.2.2:8893"


def env() -> dict:
    out = {}
    for line in DEMO_ENV.read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            k, _, v = line.partition("=")
            out[k.strip()] = v.strip()
    return out


def mint_code(token: str) -> str:
    req = urllib.request.Request(
        "http://127.0.0.1:8893/api/v1/pairing", data=b"{}", method="POST",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        return str(__import__("json").loads(resp.read())["code"])


def screen() -> str:
    return " | ".join(t for t in ui_mod.ui("dump").splitlines() if t.strip())


def tap_until(label: str, want: str, budget: float = 60) -> bool:
    deadline = time.time() + budget
    while time.time() < deadline:
        if want in screen():
            return True
        ui_mod.ui("tap", label)
        time.sleep(2.0)
    return want in screen()


def main() -> int:
    token = env()["HERMESLINK_APP_TOKEN"]
    adb = ui_mod.adb
    adb("shell", "am", "force-stop", "cd.hermes.hermeslink")
    adb("shell", "pm", "clear", "cd.hermes.hermeslink")
    adb("shell", "pm", "grant", "cd.hermes.hermeslink", "android.permission.POST_NOTIFICATIONS")
    adb("shell", "am", "start", "-n", "cd.hermes.hermeslink/.MainActivity")
    time.sleep(6)

    if "Connection" not in screen():
        ui_mod.ui("tap-contains", "Settings")
        time.sleep(2)
    ok = tap_until("Connection", "Server URL")
    print("pairing form:", ok)
    if not ok:
        print(screen()[:200])
        return 1

    code = mint_code(token)
    print("code:", code)
    print("server field:", ui_mod.tap_field_below("Server URL"))
    ui_mod.type_slowly(SERVER)
    time.sleep(0.5)
    ui_mod.scroll_until("Pairing code")
    print("code field:", ui_mod.tap_field_below("Pairing code"))
    ui_mod.type_slowly(code)
    time.sleep(0.5)
    ui_mod.scroll_until("Pair")
    print("pair tap:", ui_mod.ui("tap", "Pair"))

    deadline = time.time() + 90
    while time.time() < deadline:
        time.sleep(4)
        s = screen()
        if "Chats" in s or "会话" in s or "work-mac" in s:
            print("paired — list on screen")
            return 0
    print("NOT paired:", screen()[:200])
    return 1


if __name__ == "__main__":
    sys.exit(main())
