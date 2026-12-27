#!/usr/bin/env python3
"""One-shot emulator configuration: server + direct address + token, by LABEL identity.

Field identity is the label text, never a positional index — the settings screen grew
fields twice and every positional script broke both times (the token once landed in the
direct field, which then saved a token fragment as a URL: probe failed with
"Expected URL scheme" forever and the app silently stayed on the tunnel).

    /usr/bin/python3 gw/tests/emu_setup.py
"""
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "app" / "tools"))
import emu_drive


def direct_url() -> str:
    """设备要填的直连地址：显式覆盖 > 被测网关自己的直连列表（HERMESLINK_DIRECT_URLS 第一项）。

    绝不写死生产直连腿 —— 2026-11-18 事故：设备被送到生产（A-376）。与 device_first_run 同一
    口径。取不到就返回空串（隧道仍可用），不再硬编 https://203.0.113.10:50191。
    """
    override = os.environ.get("HERMESLINK_DEVICE_DIRECT_URL", "").strip()
    if override:
        return override.rstrip("/")
    return next((u.strip().rstrip("/") for u in
                 emu_drive.env_value("HERMESLINK_DIRECT_URLS").split(",") if u.strip()), "")

def field_by_label(parsed, label_prefix):
    label = next((p for c, t, p in parsed if c == "TextView"
                  and t.strip().lower().startswith(label_prefix)), None)
    if label is None:
        return None
    fields = [p for c, t, p in parsed if c == "EditText"]
    if not fields:
        return None
    return min(fields, key=lambda p: abs(p[1] - label[1]))

def type_into(pos, text, clear_len=80):
    emu_drive.tap(*pos)
    time.sleep(1.0)
    emu_drive.ssh("export PATH=$HOME/android-sdk/platform-tools:$PATH; adb shell input keyevent "
                  "KEYCODE_MOVE_END; adb shell input keyevent $(printf '67 %.0s' $(seq 1 "
                  + str(clear_len) + "))")
    time.sleep(0.4)
    for i in range(0, len(text), 8):
        emu_drive.ssh(f"export PATH=$HOME/android-sdk/platform-tools:$PATH; adb shell input text '{text[i:i+8]}'")
        time.sleep(0.3)
    time.sleep(0.6)

def main():
    token = emu_drive.app_token()
    direct = direct_url()  # 跟被测网关同源；空串=该网关没广播直连，跳过直连字段
    # A permission dialog can sit on top of a fresh install; dismiss by tapping ALLOW if present.
    parsed = list(emu_drive.nodes(emu_drive.dump()))
    allow = next((p for c, t, p in parsed if t.strip().upper() in ("ALLOW", "允许")), None)
    if allow:
        emu_drive.tap(*allow); time.sleep(1.5)
        print("notification permission granted via dialog")
    for attempt in range(3):
        parsed = list(emu_drive.nodes(emu_drive.dump()))
        if not any(p for c, t, p in parsed if c == "EditText"):
            print("no fields on screen; screen:", [t for c, t, p in parsed if t.strip()][:8])
            return 1
        f_server = field_by_label(parsed, "server url")
        f_direct = field_by_label(parsed, "direct address")
        f_token = field_by_label(parsed, "app token")
        # Both the direct field and the password-semantics token field can be absent from the
        # a11y tree (measured). Position-by-label then silently targets the WRONG field — a
        # token once landed in the pin field, and every direct dial since failed the pin
        # check. Geometry (label y + 61) is the identity that held true on screen.
        def geom(label_prefix):
            lb = next((p for c, t, p in parsed if c == "TextView"
                       and t.strip().lower().startswith(label_prefix)), None)
            return (540, lb[1] + 61) if lb else None
        f_direct = f_direct or geom("direct address")
        f_pin = geom("certificate pin")
        if f_token is None or (f_token == f_pin):
            f_token = geom("app token")
        if not (f_server and f_token) or (direct and not f_direct):
            print("label-identified fields missing:", bool(f_server), bool(f_direct), bool(f_token))
            return 1
        type_into(f_server, emu_drive.SERVER)
        if direct:
            type_into(f_direct, direct)
        if f_pin:
            type_into(f_pin, "")  # empty = DEFAULT_PIN; clears any stale garbage
        type_into(f_token, token)
        vals = {tuple(p): t for c, t, p in emu_drive.nodes(emu_drive.dump()) if c == "EditText"}
        ok_server = any(emu_drive.SERVER in v for v in vals.values())
        ok_direct = (not direct) or any(direct in v for v in vals.values())
        print(f"server ok={ok_server} direct ok={ok_direct} (token masked, verified by probe)")
        if not (ok_server and ok_direct):
            continue
        save = next((p for c, t, p in emu_drive.nodes(emu_drive.dump())
                     if c == "TextView" and t.strip().lower().startswith("save")), None)
        if save is None:
            print("save button not found")
            return 1
        emu_drive.tap(*save)
        time.sleep(12)
        ts = [t for c, t, p in emu_drive.nodes(emu_drive.dump()) if t.strip()]
        linked = any("linked" in t.lower() for t in ts)
        print("after save:", [t for t in ts if "linked" in t.lower() or "direct" in t.lower()
                              or "401" in t or "Cannot" in t or "Token OK" in t][:3])
        if linked:
            print("LINKED")
            return 0
    return 2

if __name__ == "__main__":
    sys.exit(main())
