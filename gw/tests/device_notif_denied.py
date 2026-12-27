#!/usr/bin/env python3
"""N10 门禁：通知权限被拒是真机可见的状态——会话列表出现后果说明 + [去系统设置] + [暂不]。

状态的真实来源是系统（NotificationManagerCompat.areNotificationsEnabled），所以门禁直接
用 pm revoke/grant 制造真拒/真授，不碰 App 内部任何开关。

断言：
  1. revoke 后冷启：会话列表出现「Notifications are off / 通知已关闭」+ 两个按钮；
  2. 点「暂不 / Not now」：提示条消失（不阻塞）；
  3. grant 后（清掉 dismissal 再冷启）：提示条不再出现——状态自愈，不是一拒定终身。

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_notif_denied.py
"""

import subprocess
import sys
import time

import devhost
import device_ui

HOST = devhost.HOST  # "" = 本机 adb；远端由 HERMESLINK_DEV_HOST 指定（见 devhost.py）
PKG = "cd.hermes.hermeslink"
PERM = "android.permission.POST_NOTIFICATIONS"
TITLE_LABELS = ("Notifications are off", "通知已关闭")
OPEN_LABELS = ("Open system settings", "去系统设置")
SKIP_LABELS = ("Not now", "暂不")
# The system dialog's deny button (curly apostrophe on this ROM) and its title.
DENY_LABELS = ("n’t allow", "不允许")
DIALOG_TITLE = ("send you notifications", "发送通知")

results = []


def check(label, ok, detail=""):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def ssh(cmd: str, timeout: int = 90) -> str:
    """设备侧命令；本机还是远端由 devhost 决定。"""
    return devhost.shell(cmd, timeout)


def adb(*args: str, timeout: int = 60) -> str:
    return ssh("export PATH=$HOME/android-sdk/platform-tools:$PATH; adb " + " ".join(args), timeout)


def dev(*args: str, timeout: int = 90) -> str:
    cmd = " ".join(f'"{a}"' if " " in a else a for a in args)
    return ssh(f'export PATH=$HOME/android-sdk/platform-tools:$PATH; cd /tmp && python3 emu_ui.py {cmd}',
               timeout).strip()


def screen_text() -> str:
    """On-screen text OR content-description, visual order, via the multi-strategy reader.

    `emu_ui.py dump` has one transport, and while the permission dialog animates/closes it answers
    with nothing (or another window's tree) — a presence assertion ("the banner is visible") then
    reads FAIL while an absence assertion ("no re-prompt") reads PASS on the same empty read, which
    is exactly the 3-PASS/4-FAIL signature this gate showed (2026-12-02, issue #647). The same trap
    the A-302/A-342 family fixed by moving to `ui_dump.read_nodes()` (see device_image_failed.py).
    """
    rows = [(n["box"][1], n["box"][0], n["text"] or n["desc"])
            for n in device_ui.dump_nodes() if (n["text"] or n["desc"])]
    return " | ".join(t for _, _, t in sorted(rows))


def leave_chat_if_open(rounds: int = 4) -> bool:
    """The N10 banner lives on the chats list; a cold start can restore into a chat.

    Back out (bounded) so the banner's screen is on top. Reading the banner on a chat screen
    reports "state not visible" for a product that is fine.
    """
    for _ in range(rounds):
        if "Attach image" not in screen_text():
            return True
        dev("back")
        time.sleep(1.5)
    return "Attach image" not in screen_text()


def has_any(labels) -> bool:
    s = screen_text()
    return any(lbl in s for lbl in labels)


HINTS_PREFS_DEV = f"/data/data/{PKG}/shared_prefs/hermeslink_hints.xml"


def clear_dismissal():
    """Reset the app's one-shot hint flags and the system "asked" state.

    The flags live in the app-private shared_prefs. `run-as` only works on a debuggable build,
    and the released APK on the gate target is NOT debuggable — so the old `run-as rm` silently
    no-ops, a dismissal left by an earlier run survives, and the banner + system dialog stay
    hidden on every subsequent run (issue #647's self-poison). Measured 2026-12-02 on the release
    build: a granted cold start does NOT clear `notif_hint_dismissed`, so the reset cannot ride on
    the app (the app-side `Notify.resetHints` is not in the shipped APK). Clear the file as
    **root** and verify it is gone — the same `adb_root()` + trusted-removal the sibling fixtures
    use (`devhost.clear_dir` / `device_storage_cleanup.plant`); fire-and-forget is the A-503
    defect. Fall back to `run-as` only when root is unavailable (a debuggable build).
    """
    if devhost.adb_root():
        for _ in range(4):
            devhost.shell(devhost.device_cmd(f"rm -f {HINTS_PREFS_DEV}"))
            present = devhost.shell(devhost.device_cmd(f"test -e {HINTS_PREFS_DEV} && echo PRESENT"))
            if present.strip() != "PRESENT":
                break
            time.sleep(0.3)
    else:
        adb("shell", "run-as", PKG, "rm", "-f", "shared_prefs/hermeslink_hints.xml")
    # Denying twice (or back-dismissing) makes the SYSTEM stop showing the dialog
    # (user-fixed) — pm revoke alone does not reset that. The gate needs the
    # "never asked" system state back, or the one-time dialog never reappears (measured).
    adb("shell", "pm", "clear-permission-flags", PKG, PERM, "user-set", "user-fixed")


def cold_start_on_chats():
    dev("force-stop")
    dev("start")
    time.sleep(4.0)
    s = screen_text()
    # The one-time system dialog may be on top — leave it for the caller to answer. If it is up,
    # a restored chat can sit UNDER it; the caller backs out after denying (see main).
    if any(t in s for t in DIALOG_TITLE):
        return
    # A restored task can land back inside a chat; the state under test lives on the chats list.
    # ("has Send" would substring-match the dialog's "send you notifications" — measured trap.)
    leave_chat_if_open()


def app_configured(timeout: float = 12.0) -> bool:
    """靶上 App 是否**已配置网关**（冷启会去拨号 → 日志出现 `endpoint …` 行）。

    未配置的 App 冷启停在设置页而不是会话列表（MainActivity.kt: `nav` 的 `startDestination`
    = `if (store.isConfigured) "home" else "settings"`），而 N10 提示条只挂在会话列表
    ContactsScreen 上 —— 未配置的靶上它根本无处显示，旧版却把「没有会话列表」读成 4 条**产品**
    FAIL（实测 mini1 未配置：3/7 PASS）。这是**夹具/环境未就绪**，判不了就不该判产品红。

    `endpoint …` 行只在 App 真去拨号时才打（`store.isConfigured` 为真才会 `Link.start`），未配置的
    靶一行都没有；已配置但网关不可达时照样会打（拨号阶段就记 endpoint），所以它精确对应「配置」
    而不是「连接成功」——N10 提示条不依赖网关链路，只依赖会话列表可达，故用「已配置」而非
    device_notification 的 `linked (hello.ack)`（后者会把「已配置但网关抖动」也挡掉，过度跳过）。
    """
    deadline = time.time() + timeout
    while time.time() < deadline:
        if devhost.app_endpoint():
            return True
        time.sleep(2)
    return False


def main() -> int:
    sdk = adb("shell", "getprop ro.build.version.sdk").strip()
    if not sdk.isdigit() or int(sdk) < 33:
        check("runtime notification permission exists (SDK 33+)", False, f"sdk={sdk}")
        return 1

    # 前置（M-471）：干净日志窗口 + 靶上 App 必须已配置网关。`logcat -c` 先清，否则上一条会话残留的
    # `endpoint …` 行会把「未配置」误读成「已配置」（logcat 不随 App 重装清，同 device_notification）。
    adb("shell", "logcat", "-c")
    adb("shell", "pm", "revoke", PKG, PERM)
    clear_dismissal()
    cold_start_on_chats()
    if not app_configured():
        print("SKIP  靶上 App 未配置网关（冷启 12s 内日志里没有 `endpoint …` 行，未配对）：N10 提示条"
              "只在会话列表上，未配置的靶冷启停在设置页、判不了 —— 属夹具/环境未就绪，不判产品红"
              "（先 prepare_device 重配靶；与 device_notification 的 app_linked→SKIP(77) 同族）",
              flush=True)
        # 把设备留在其他门禁预期的状态（已授权），再按 runner 约定 SKIP(77)。
        adb("shell", "pm", "grant", PKG, PERM)
        return 77

    # First cold start after a revoke: the one-and-only system dialog. It can take several
    # seconds to surface (measured: missed at 4s, present at 6s) — wait for it, then deny
    # it for real. The N10 state is what a denial turns into.
    denied_via_dialog = False
    dialog_deadline = time.time() + 20
    while time.time() < dialog_deadline and not denied_via_dialog:
        for lbl in DENY_LABELS:
            if dev("tap-contains", lbl) == "tapped":
                denied_via_dialog = True
                break
        if not denied_via_dialog:
            time.sleep(2)
    check("system dialog shown once and denied for real", denied_via_dialog)
    time.sleep(2.0)
    # The dialog can sit on top of a restored chat; the state under test lives on the chats list.
    leave_chat_if_open()
    if "--debug" in sys.argv:
        print("DEBUG after deny:", screen_text()[:400])
    elif not denied_via_dialog:
        print("DEBUG (auto) no-dialog screen:", screen_text()[:400])

    # Wait for the WHOLE banner (title AND the way out) off one read per poll. The title had a 30s
    # retry but the "way out" check re-dumped once and asserted: a lone dump that landed while the
    # list was still settling read empty and failed "consequence + way out shown" while the title
    # check had just succeeded on the same banner — the 6-PASS/1-FAIL signature this gate showed on
    # a quiet device (2026-12-02). Same predicate, same 30s budget, no lone read.
    deadline = time.time() + 30
    visible = way_out = False
    while time.time() < deadline:
        s = screen_text()
        visible = visible or any(t in s for t in TITLE_LABELS)
        way_out = way_out or any(t in s for t in OPEN_LABELS)
        if visible and way_out:
            break
        time.sleep(2)
    check("denied state visible on chats list", visible)
    check("consequence + way out shown", way_out)

    # Second cold start: NO dialog again (the no was taken), the state carries it instead.
    cold_start_on_chats()
    time.sleep(2.0)
    s = screen_text()
    check("no re-prompt on next cold start", not any(t in s for t in DIALOG_TITLE))
    check("state still visible without re-prompt", has_any(TITLE_LABELS))

    tapped = None
    for lbl in SKIP_LABELS:
        if dev("tap-contains", lbl) == "tapped":
            tapped = lbl
            break
    time.sleep(1.5)
    check("「暂不」dismisses without blocking", tapped is not None and not has_any(TITLE_LABELS))

    # Healing: grant the permission back, forget the dismissal, and the state must lift itself.
    adb("shell", "pm", "grant", PKG, PERM)
    clear_dismissal()
    cold_start_on_chats()
    time.sleep(4.0)
    check("state heals after grant", not has_any(TITLE_LABELS))

    # Leave the device in the state the other gates expect: permission granted.
    ok = all(results)
    print("\n", "✅ NOTIFICATION DENIED STATE OK" if ok else "❌ FAILURES ABOVE")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
