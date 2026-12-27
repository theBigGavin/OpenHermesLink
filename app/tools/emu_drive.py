#!/usr/bin/env python3
"""Drive the HermesLink app on the devbox emulator, text-only (no vision model needed).

Reads the live UI hierarchy over adb, finds the EditText fields by their on-screen bounds,
fills server + app token and taps Save. The token is read from the gateway env file and is
never printed: every dump is scrubbed before it reaches stdout.

    /usr/bin/python3 ~/hermes_space/hermeslink/app/tools/emu_drive.py

Requires: ssh key auth to <user>@<tailscale-ip>, emulator running, app installed.
"""

from __future__ import annotations

import re
import os
import subprocess
import sys
import time
from pathlib import Path

HOST = os.environ.get("ADB_HOST", "user@host")
REMOTE_PATH = "export PATH=$HOME/android-sdk/platform-tools:$PATH;"

# --- 网关选择 + 生产硬护栏（与 gw/tests/devhost.py 同一份口径）-------------------------
# 2026-11-18 事故（A-376 收口）：设备靶 App 的驱动把设备的 Server URL / 直连地址**写死成生产**
# （SERVER=https://gateway.example.com、直连=https://203.0.113.10:50191），而 gw/tests 夹具已按
# 被测网关（staging）播种 —— 设备拿着被测网关的凭据去问生产，并把它自己写成生产地址。
# 设备驱动必须跟被测网关同源，并**拒绝**生产（除非显式 HERMESLINK_ALLOW_PROD_TESTS=1）。
GW_ENVS = {
    9890: Path.home() / ".hermes" / "hermeslink-gw-staging.env",
    8890: Path.home() / ".hermes" / "hermeslink-gw.env",
}
PROD_PORTS = frozenset({8890, 50191, 50192, 50193})
PROD_HOSTS = frozenset({"gateway.example.com", "gw.example.com", "203.0.113.10"})
# 主机优先（#297 跨仓依赖）：staging 直连腿与 prod 共享端口 50191，主机名点名的就是 staging。
STAGING_HOSTS = frozenset({"staging.example.com"})


def prod_marker(url: str) -> str:
    """url 命中生产标记时返回标记（''=不是生产）。主机优先于端口，不做字符串包含猜测。"""
    if not url:
        return ""
    from urllib.parse import urlsplit

    u = urlsplit(url if "://" in url else "//" + url, scheme="http")
    host = (u.hostname or "").lower()
    try:
        port = u.port
    except ValueError:
        port = None
    if host in PROD_HOSTS:
        return f"主机 {host}"
    # 主机优先：staging 直连腿与 prod 共享端口 50191，主机名说了算 —— 放行再判端口。
    if host in STAGING_HOSTS:
        return ""
    if port in PROD_PORTS:
        return f"端口 {port}"
    return ""


def require_staging(url: str) -> str:
    """硬护栏：设备驱动指向生产 → 报错退出（除非 HERMESLINK_ALLOW_PROD_TESTS=1）；返回 url。"""
    mark = prod_marker(url)
    if mark and os.environ.get("HERMESLINK_ALLOW_PROD_TESTS", "").strip() != "1":
        raise SystemExit(
            f"[app/tools] 拒绝：设备靶 App 指向**生产**网关 {url!r}（命中 {mark}）。\n"
            "            设备驱动只许跟被测网关同源（默认 staging，见 HERMESLINK_GW_BASE）。\n"
            "            非要做必须显式设 HERMESLINK_ALLOW_PROD_TESTS=1，后果自负。")
    return url


def gw_base() -> str:
    return os.environ.get("HERMESLINK_GW_BASE", "http://127.0.0.1:9890").rstrip("/")


def gw_env_file() -> Path:
    base = gw_base()
    for port, path in GW_ENVS.items():
        if f":{port}" in base:
            return path
    return GW_ENVS[9890]


def env_value(key: str) -> str:
    """被测网关 env 文件的一项（读不到再退回进程环境）——与 devhost.env_value 同一口径。"""
    try:
        for line in gw_env_file().read_text().splitlines():
            if line.strip().startswith(key + "="):
                return line.split("=", 1)[1].strip()
    except OSError:
        pass
    return os.environ.get(key, "").strip()


ENV_FILE = gw_env_file()
# 被测网关 base 本身也不许是生产（HERMESLINK_GW_BASE 指回生产要当场拦下，与 devhost 同款）。
require_staging(gw_base())
# 设备要填的 Server URL：显式覆盖 > 被测网关自己的公开地址（HERMESLINK_PUBLIC_URL）> staging 本机。
# 任何来源只要命中生产标记就拒绝（require_staging）—— 这就是「设备靶 App 不许打生产网关」。
SERVER = require_staging(
    os.environ.get("HERMESLINK_DEVICE_SERVER_URL", "").strip()
    or env_value("HERMESLINK_PUBLIC_URL")
    or "http://127.0.0.1:9890")


def app_token() -> str:
    for line in ENV_FILE.read_text().splitlines():
        if line.startswith("HERMESLINK_APP_TOKEN="):
            return line.split("=", 1)[1].strip()
    raise SystemExit("no app token in env file")


def ssh(script: str, stdin_data: str | None = None, timeout: int = 120) -> str:
    cmd = ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no", HOST, script]
    res = subprocess.run(
        cmd, input=stdin_data, capture_output=True, text=True, timeout=timeout
    )
    return res.stdout + res.stderr


def dump() -> str:
    """UI hierarchy XML, token scrubbed."""
    out = ssh(f"{REMOTE_PATH} adb shell uiautomator dump /sdcard/ui.xml >/dev/null 2>&1; "
              f"adb shell cat /sdcard/ui.xml")
    return out.replace(app_token(), "<REDACTED>")


def _group(pattern: str, tag: str) -> str:
    m = re.search(pattern, tag)
    return m.group(1) if m else ""


def nodes(xml: str):
    for m in re.finditer(r"<node[^>]*>", xml):
        tag = m.group(0)
        cls = _group(r'class="([^"]*)"', tag)
        text = _group(r'text="([^"]*)"', tag)
        bounds = re.search(r'bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', tag)
        if not bounds:
            continue
        x1, y1, x2, y2 = map(int, bounds.groups())
        yield cls.split(".")[-1], text, ((x1 + x2) // 2, (y1 + y2) // 2)


def screens() -> list[str]:
    return [t for _c, t, _pos in nodes(dump()) if t.strip()]


def tap(x: int, y: int) -> None:
    ssh(f"{REMOTE_PATH} adb shell input tap {x} {y}")
    time.sleep(0.8)


def main() -> int:
    token = app_token()

    xml = dump()
    parsed = list(nodes(xml))
    fields = [pos for cls, _text, pos in parsed if cls == "EditText"]
    # The settings screen grew fields (direct address, certificate pin) — position order is
    # not stable identity. The token field is the EditText nearest the "App token" label,
    # and the button's label is "Save & test", so match on the prefix, not equality.
    token_label = next((pos for cls, text, pos in parsed
                        if cls == "TextView" and text.strip().lower() == "app token"), None)
    if token_label is not None and fields:
        token_pos = min(fields, key=lambda p: abs(p[1] - token_label[1]))
    else:
        token_pos = fields[-1] if fields else None
    save_pos = next((pos for cls, text, pos in parsed
                     if cls == "TextView" and text.strip().lower().startswith("save")), None)
    if not fields:
        print("当前界面没有输入框；界面文本：", screens()[:10])
        print("（可能在联系人/聊天页，先 pm clear 再重来）")
        return 1

    print(f"找到 {len(fields)} 个输入框；token 字段：{token_pos}；Save 位置：{save_pos}")

    server_field = min(fields, key=lambda p: abs(p[1] - 415)) if fields else None
    if server_field is not None:
        tap(*server_field)
        ssh(f"{REMOTE_PATH} adb shell input keyevent KEYCODE_MOVE_END; "
            f"adb shell input keyevent $(printf '67 %.0s' $(seq 1 60)); sleep 0.3; "
            f"adb shell input text '{SERVER}'")
        time.sleep(0.6)

    def field_values() -> list[str]:
        return [text for cls, text, _pos in nodes(dump()) if cls == "EditText"]

    if token_pos is not None:
        # `adb shell input text` drops and interleaves characters on long strings (measured:
        # a 43-char token landed as "…-abc123Pycld…" — a silently corrupted credential).
        # So: type in small chunks, then verify the field equals the token, retry if not.
        for attempt in range(1, 4):
            tap(*token_pos)
            ssh(f"{REMOTE_PATH} adb shell input keyevent KEYCODE_MOVE_END; "
                f"adb shell input keyevent $(printf '67 %.0s' $(seq 1 60))")
            time.sleep(0.5)
            for i in range(0, len(token), 8):
                chunk = token[i:i + 8]
                ssh(f"{REMOTE_PATH} adb shell input text '{chunk}'")
                time.sleep(0.35)
            time.sleep(0.8)
            got = field_values()
            # Verify against the token field itself, not a positional index: the screen has
            # four fields and the token is not the second one anymore.
            txml = dump()
            tpos = [p for c, _t, p in nodes(txml) if c == "EditText"]
            tval = next((t for c, t, p in nodes(txml) if c == "EditText" and p == token_pos), "")
            if tval.strip() == token:
                print(f"token 字段校验通过（第 {attempt} 次尝试，长度 {len(token)}）")
                break
            print(f"token 字段不匹配（第 {attempt} 次）：实测长度 {len(tval.strip())}")
        else:
            print("→ 三次都写不进正确 token，中止（不点 Save）")
            return 3

    if save_pos is not None:
        tap(*save_pos)
    time.sleep(4)

    after = screens()
    print("点 Save 后界面文本：", after[:14])
    on_contacts = any(t in ("HermesLink", "No contacts yet.") or t == "HermesLink" for t in after) \
        and not any(t == "Gateway" for t in after)
    contact_rows = [t for t in after if t in ("default", "ada")]
    ok = on_contacts or bool(contact_rows)
    print("→ 已进入联系人页" + (f"，可见联系人 {contact_rows}" if contact_rows else "")) if ok \
        else print("→ 仍停在设置页")
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
