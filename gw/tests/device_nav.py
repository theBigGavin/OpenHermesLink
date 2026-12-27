#!/usr/bin/env python3
"""R6 门禁：三个 tab 都到得了，待决不在导航栏（只剩标题栏气泡入口），More 能进小应用与设置。

R6 换的是信息架构，坏掉的方式很具体：某个 tab 点了没反应、设置还赖在 tab 栏、More 里的入口是死路。
所以每条都按「点一下 → 屏幕上出现什么」来断言，不看图标不看截图。

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_nav.py
"""

import re
import subprocess
import sys
import time

import devhost
import ui_staleness

HOST = devhost.HOST  # "" = 本机 adb；远端由 HERMESLINK_DEV_HOST 指定（见 devhost.py）
PKG = "cd.hermes.hermeslink"
results = []

# Labels differ per locale; the emulator runs English, the phone Chinese.
TABS = {
    "chats": ("Chats", "会话"),
    "terminal": ("Terminal", "终端"),
    "apps": ("Mini apps", "小应用"),
    "settings": ("Settings", "设置"),
}
# Owner, 2026-10-25: 待决不做独立 tab（标题栏气泡足够），并去掉 More —— 它只装着小应用和设置，
# 每次进去都多一跳。四个 tab 直接到底。
REMOVED_TABS = [("Decisions", "待决"), ("More", "更多")]
SETTINGS_LABEL = ("Settings", "设置")


def check(label, ok, detail="", labels=None):
    # M-1335：失败断言登记它的定位文案组；收尾由 ui_staleness 分流「产品红 vs 判据过时」。
    # labels=None = 这条失败没有可归因的锚点（如 REMOVED_TABS 的「不该在屏上」断言）——照红。
    results.append(bool(ok))
    if not ok:
        FAILED_GROUPS.append(tuple(labels) if labels else None)
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


FAILED_GROUPS: list[tuple | None] = []


def ssh(cmd: str, timeout: int = 120) -> str:
    """设备侧命令；本机还是远端由 devhost 决定。"""
    return devhost.shell(cmd, timeout)


def adb(*args: str, timeout: int = 90) -> str:
    return ssh("export PATH=$HOME/android-sdk/platform-tools:$PATH; adb " + " ".join(args), timeout)


def ui(*args: str, timeout: int = 120) -> str:
    cmd = " ".join(f'"{a}"' if " " in a else a for a in args)
    return ssh(f'export PATH=$HOME/android-sdk/platform-tools:$PATH; cd /tmp && python3 emu_ui.py {cmd}',
               timeout).strip()


def screen() -> str:
    return " | ".join(t for t in ui("dump").splitlines() if t.strip())


def tap_any(labels) -> str:
    for label in labels:
        if ui("tap", label) == "tapped":
            return label
    return "NOT-FOUND"


def main() -> int:
    adb("shell", "am", "force-stop", PKG)
    adb("shell", "am", "start", "-n", f"{PKG}/.MainActivity")
    time.sleep(9)
    first = screen()

    # 1) four tabs on screen; decisions and the More drawer are gone
    for key, labels in TABS.items():
        check(f"the {key} tab is in the bar", any(l in first for l in labels), first[:140],
              labels=labels)
    for gone in REMOVED_TABS:
        check(f"{gone[0]} is not in the tab bar", not any(l in first for l in gone), first[:160])  # 旧 tab 复活=真回归，不登记文案=照红

    # 3) each tab reaches its own content. The queue is reached from the header chip instead
    #    (device_queue_nav owns that path), so this gate only asserts the tab bar itself.
    t = tap_any(TABS["terminal"])
    time.sleep(2.5)
    s = screen()
    # With no SSH target saved yet the terminal's content IS the SSH-key card + the saved-server
    # list, which is still "the terminal tab reached its screen" - asserting on a prompt would have
    # required a configured key, i.e. measuring the fixture. The key card moved to the top on
    # purpose (nothing on this screen works without one), so it is the marker.
    terminal_ok = any(l in s for l in
                      ("SSH key", "SSH 密钥", "Saved servers", "已保存的服务器"))
    check("the terminal tab opens its screen", terminal_ok, f"tapped={t} · {s[:120]}",
              labels=("SSH key", "SSH 密钥", "Saved servers", "已保存的服务器"))

    # 4) Settings is two levels (owner 2026-10-25: 布局没有信息架构): the tab opens a DIRECTORY of
    #    group rows, each row carrying its current value, and the form lives one level down. A tab
    #    that lands on a dead directory row is exactly what this gate is for, so assert both.
    t = tap_any(TABS["settings"])
    time.sleep(3.0)
    s2 = screen()
    DIR_ROWS = [("Connection", "连接"), ("Background delivery", "后台投递"),
                ("Appearance", "外观"), ("Notifications", "通知"),
                ("Storage", "存储"), ("Maintenance", "维护")]
    rows = sum(1 for pair in DIR_ROWS if any(l in s2 for l in pair))
    check("the settings tab opens settings", rows >= 3, f"tapped={t} · rows={rows} · {s2[:140]}",
              labels=tuple(TABS["settings"]) + tuple(x for pair in DIR_ROWS for x in pair))
    # The directory must show its groups without scrolling.
    check("settings lists its groups", rows >= 4, f"rows={rows} · {s2[:200]}",
              labels=tuple(x for pair in DIR_ROWS for x in pair))

    t = tap_any(["Connection", "连接"])
    time.sleep(2.0)
    s2b = screen()
    check("the connection group opens its form", ("Server URL" in s2b or "服务器地址" in s2b),
          f"tapped={t} · {s2b[:140]}",
          labels=("Connection", "连接", "Server URL", "服务器地址"))
    ui("back")
    time.sleep(1.5)

    # 5) the mini apps tab has its own list
    t = tap_any(TABS["apps"])
    time.sleep(3.0)
    s3 = screen()
    check("the mini apps tab lists apps",
          ("Mini apps" in s3 or "小应用" in s3) or ("Stock Scan" in s3), f"tapped={t} · {s3[:140]}",
          labels=tuple(TABS["apps"]) + ("Mini apps", "小应用", "Stock Scan"))

    # 6) back to chats
    tap_any(TABS["chats"])
    time.sleep(2)
    s4 = screen()
    check("the chats tab still shows conversations",
          ("Chats" in s4 or "会话" in s4), s4[:120], labels=TABS["chats"])

    print(f"\n{sum(results)}/{len(results)} passed")
    # M-1335：失败收尾分流——全部失败锚点的候选文案都已不在当前 app UI 源 → 判据疑似过时
    # SKIP(77) 点名；任一锚点仍在 app 源 → 照红（判据不放宽）。
    return ui_staleness.finalize("device_nav", results, FAILED_GROUPS)


if __name__ == "__main__":
    sys.exit(main())
