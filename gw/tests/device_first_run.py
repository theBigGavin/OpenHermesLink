#!/usr/bin/env python3
"""R5 第一格：全新安装必须落在「等你填地址」，而不是连到某个别人的服务器。

这条门禁同时证明两件事，缺一件外部用户就用不了：
  1. 装机后没有任何预置网关（清掉应用数据 = 全新安装）；
  2. 拿到地址+令牌后能被拉起来并加载会话（配对路径本身是通的）。

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_first_run.py
"""

import os
import re
import subprocess
import sys
import time
from pathlib import Path

import devhost

HOST = devhost.HOST  # "" = 本机 adb；远端由 HERMESLINK_DEV_HOST 指定（见 devhost.py）
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
# 地址必须与被测网关同一个来源：写死生产 URL + staging 的配对码 = 设备去问错网关（见 devhost.public_url）。
PUBLIC = devhost.public_url()
GW = os.environ.get("HERMESLINK_GW_BASE", "http://127.0.0.1:9890")
results = []


def mint_pairing_code(app_token: str) -> str:
    """向网关要一个一次性配对码 —— 全新安装只能用这条路进网。

    以前这道门禁是往表单里**手输共享 app token**。设备身份改按节点/设备凭据之后
    （`HERMESLINK_NODE_TOKEN_STRICT=1` 与 `create_device`），共享 token 只是旧装回退，
    再拿它当"外部用户怎么进网"的答案就是在测一条已经退役的路。
    """
    import json
    import urllib.request

    req = urllib.request.Request(GW + "/api/v1/pairing", data=b"{}", method="POST")
    req.add_header("Authorization", "Bearer " + app_token)
    req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=20) as resp:
        return str(json.loads(resp.read() or b"{}").get("code") or "")


def wait_for_screen(seconds: int = 45) -> str:
    """等到真正画出界面再断言。

    `pm clear` 之后冷启动要重建进程、重开数据库；这台模拟器上 7 s 固定等待会拿到**空 dump**，
    于是"未配置"之类的前几条断言全部以"屏幕是空的"红掉（2026-10-31 实测）。等出结构标记
    再断言，才是"屏幕说了什么"，而不是"7 秒到了什么"。
    """
    end = time.time() + seconds
    last = ""
    while time.time() < end:
        last = screen()
        if any(k in last for k in ("Settings", "Chats", "未配置", "Connection", "Server URL")):
            return last
        time.sleep(2)
    return last


def check(label, ok, detail=""):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def env() -> dict:
    out = {}
    for line in ENV_FILE.read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            k, _, v = line.partition("=")
            out[k.strip()] = v.strip()
    return out


def ssh(cmd: str, timeout: int = 120) -> str:
    """设备侧命令；本机还是远端由 devhost 决定。"""
    return devhost.shell(cmd, timeout)


def adb(*args: str, timeout: int = 90) -> str:
    return ssh("export PATH=$HOME/android-sdk/platform-tools:$PATH; adb " + " ".join(args), timeout)


# Shared device-side helpers (scroll that survives the IME, and tapping a field by its label instead
# of the label itself). They live in device_ui.py so the next gate does not rediscover these traps.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from device_ui import (  # noqa: E402
    clear_field as ui_clear_field,
    focus_field as ui_focus_field,
    launch_app,
    open_pairing_form,
    screen as ui_screen,
    scroll_until as ui_scroll_until,
    tap_field_below as ui_tap_field,
)


def ui(*args: str, timeout: int = 120) -> str:
    cmd = " ".join(f'"{a}"' if " " in a else a for a in args)
    return ssh(f'export PATH=$HOME/android-sdk/platform-tools:$PATH; cd /tmp && python3 emu_ui.py {cmd}',
               timeout).strip()


def screen() -> str:
    """On-screen text via the shared reader (`device_ui.screen`).

    这条门禁原来自带一行 `ui("dump")`，**没有回退**：`pm clear` 后的冷启动里 uiautomator 会答
    "could not get idle state"、写在 `/sdcard/ui.xml` 的树读不出来，空串就被当成「这一屏就这些字」，
    于是 wait_for_screen 到点返回一个**空** first，第一条断言（干净安装应当显示未配置）把「读不到」
    读成了「没显示未配置」——2026-11-16 受保护扫里 device_first_run 那条唯一的红（10/11）就是它，
    而 #2/#3（断言「不包含 …」）在空串上反而照样绿。`device_ui.screen()` 是共用读屏入口：emu_ui
    读不出时回退到 `ui_dump.read_nodes()`（多读法 + 先删 + 重试），绝不把「读不到」混进断言。
    """
    return ui_screen()


def type_slowly(text: str, chunk: int = 10) -> None:
    """`input text` drops characters on long strings (measured), so it goes in short chunks."""
    for i in range(0, len(text), chunk):
        adb("shell", "input", "text", text[i:i + chunk])
        time.sleep(0.35)


def dismiss_system_dialogs(rounds: int = 3) -> None:
    """A fresh install asks for notification permission on first start.

    The dialog covers the app and every reading below it described the dialog instead of the app — the
    first gate run failed for that reason, not because the product was wrong. A real user answers it too,
    so the gate answers it the same way and then looks at the screen behind it.
    """
    for _ in range(rounds):
        text = screen()
        if "Allow" in text and ("notifications" in text or "通知" in text):
            ui("tap-contains", "Allow")
            time.sleep(1.5)
            continue
        break


def typing_channel_probe() -> tuple[bool, str]:
    """手输前提的只读自检：`input text` 会不会被 CJK IME 改写（拼音/全角）。

    为什么不能直接判红（M-1336 真机现场）：zte-real 出厂是中文系统 + Gboard 拼音 subtype，
    `adb shell input text` 走 IME 的按键通路——实测 `"zzzq7"` 落进字段的是「这种追求7」、
    `:` `/` `.` 变 `：／。`（run 20261225-123426-9cd7 的 Server URL 字段读数
    "HTTPS：／／staging。Hermes。从此。" 即此）。AVD 靶是 en + 拉丁键盘，同一串落字不变。
    这是**靶能力**差异（不是产品缺陷）：真机侧可选的 IME 全试过了（SwiftKey / voice IME 被
    IMMS 拒选、ime disable 被拒、keyevent 97 切不动），门禁不装第三方键盘、不改用户 IME，
    所以按 M-471 口径 SKIP(77) 交回，不把靶能力读成产品红。只读 getprop + settings get。
    """
    locale = adb("shell", "getprop", "ro.product.locale").strip()
    ime = adb("shell", "settings", "get", "secure", "default_input_method").strip()
    cjk = locale.lower().startswith(("zh", "ja", "ko")) or any(
        k in ime.lower() for k in ("sogou", "baidu", "swype", "xunfei", "iflytek"))
    detail = f"locale={locale or '?'} ime={ime or '?'}"
    return (not cjk), detail


def main() -> int:
    token = env()["HERMESLINK_APP_TOKEN"]

    # 2) 手输通道前置（M-1336，见 typing_channel_probe）：判不了就不赌——CJK IME 靶上 SKIP(77)。
    ok, why = typing_channel_probe()
    if not ok:
        print(f"SKIP  device_first_run: 靶的输入通道会把 `input text` 改写（{why} —— "
              "Gboard 拼音/全角标点），本门禁的用户路径靠手输 Server URL + 配对码，判不了；"
              "属**靶能力**不适用而非产品缺陷，按 runner 约定 SKIP(77) 不判红"
              "（真机现场：`zzzq7` 落进字段的是「这种追求7」）", flush=True)
        return 77

    # 1) A fresh install: no data, no stored gateway.
    adb("shell", "pm", "clear", "cd.hermes.hermeslink")
    # A cleared package also loses its grants; grant up front so the dialog cannot race the readings.
    adb("shell", "pm", "grant", "cd.hermes.hermeslink", "android.permission.POST_NOTIFICATIONS")
    # 启动必须走 device_ui.launch_app（带 hl_locale=en 的门禁契约，见其 docstring）：
    # `pm clear` 连门禁上次设的语言覆盖一起清掉，裸 am start 让 App 落回**系统语言**。
    # AVD 靶系统是英文（绿），zte-real 真机系统是中文 —— 同一份断言（Server URL / Pairing code /
    # Pair）在真机上逐条 NOT-FOUND（run 20261225-121518-b97e：屏上实测"服务器地址/配对码（6 位）/
    # 配对"，5/10）。真机现场复测：force-stop 后冷启带 hl_locale=en → 界面英文（Settings/Connection）。
    launch_app()
    time.sleep(7)
    dismiss_system_dialogs()
    first = wait_for_screen()
    # 0.7.x 的首启不是一张独立表单，而是「设置列表 + 未配置徽标」，字段在 Settings → Connection
    # 里。门禁以前断言"直接看到 Server URL"，0.7.x 之后必然红，而且它紧接着还会把 App 留在
    # 未配置状态，把后面每一道门禁一起带红（2026-10-31 实测级联）。
    check("a clean install is unconfigured, not pointing at someone's server",
          ("未配置" in first) or ("Not configured" in first), first[:160])
    check("the fresh install carries no pre-filled gateway",
          "example.com" not in first and "127.0.0.1" not in first, first[:160])
    check("no conversation is openable before pairing",
          "Message " not in first and "Message" not in first, first[:160])

    # 走用户同一条路：设置 → Connection → 配对表单。清数据后落在设置列表，单次 tap 会被冷启动
    # 吞掉（窗口未获焦点 / 通知弹窗晚到），所以走共享导航：找不到 Server URL 就按文本 Connection
    # 重试（最多 2 次、2s 间隔），见 device_ui.open_pairing_form。
    open_pairing_form()

    # 2) The external-user path: type the address, then enter the pairing code and pair.
    #    The Intent extras (`hl_server`/`hl_token`) are BuildConfig.DEBUG-only, and both shipped channels
    #    are release variants, so they are dead code for anything a user installs - typing is the only way
    #    in, which is exactly what this gate must exercise.
    started = time.time()
    direct = next(
        (u.strip() for u in env().get("HERMESLINK_DIRECT_URLS", "").split(",") if u.strip()), ""
    )
    # Tap the FIELD, not the floating label above it: in a Compose OutlinedTextField the label sits on
    # the border, the tap focuses nothing, and the next `input text` lands in the field that still has
    # focus (measured 2026-10-26: the token went into the URL box and "Save & test" was never reachable
    # because the form was scrolled with the IME up).
    check("the server field is on screen", ui_scroll_until("Server URL"))
    ui_clear_field("Server URL")
    type_slowly(PUBLIC)
    time.sleep(0.4)
    # 直连地址：证书 SAN 内的那个（`HERMESLINK_DIRECT_URLS` 的第一项）。不填也要能用，但门禁要
    # 覆盖它 —— 手机侧的真实用法就是填了直连、隧道只作回退。
    if direct:
        check("the direct field is on screen", ui_scroll_until("Direct address"))
        ui_clear_field("Direct address")
        type_slowly(direct)
        time.sleep(0.4)
    typed = screen()
    # A single-line field scrolls to the caret, so the dump shows the TAIL of a long URL. Assert the
    # part that cannot be cut off, not the prefix.
    check("the address reached the form", PUBLIC.split("//")[1][-8:] in typed, typed[:160])

    # 进网靠配对码，不靠手输共享 app token：设备身份是 create_device 发的一次性凭据，
    # 共享 token 已退役（节点侧 STRICT=1，设备侧也只作旧装回退）。
    code = mint_pairing_code(token)
    check("the gateway minted a pairing code", len(code) == 6, f"len={len(code)}")
    check("the pairing field is on screen", ui_scroll_until("Pairing code"))
    ui_clear_field("Pairing code")
    type_slowly(code)
    time.sleep(0.4)

    # 精确匹配：`tap-contains "Pair"` 会先命中 "Pairing code (6 characters)" 那个标签（同前缀），
    # 于是"点了 Pair"其实是点在自己的输入框标签上，配对请求根本没发出去（2026-10-31 实测）。
    tapped = ui("tap", "Pair")
    check("the pairing form can be submitted", tapped == "tapped", tapped)

    deadline = time.time() + 100
    provisioned = ""
    while time.time() < deadline:
        time.sleep(6)
        provisioned = screen()
        if ("Chats" in provisioned) or ("会话" in provisioned):
            break
    elapsed = int(time.time() - started)
    check("address + pairing code opens the chat list",
          ("Chats" in provisioned) or ("会话" in provisioned), f"{elapsed}s · {provisioned[:160]}")
    check("and reaches the gateway", "Cannot reach" not in provisioned, provisioned[:120])
    print(f"\nfirst-run by hand: {elapsed}s from empty install to chat list")

    print(f"\n{sum(results)}/{len(results)} passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
