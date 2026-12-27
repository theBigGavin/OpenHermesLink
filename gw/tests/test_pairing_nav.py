#!/usr/bin/env python3
"""pairing_nav 纯函数的单测 —— 不需要设备、不需要 adb、不需要网关。

夹具是 hand-write 的 uiautomator dump 文本，形状抄自真机：
* `DUMP_SETTINGS_UNCONFIGURED` —— `pm clear` 后 App 的落点：设置首屏，Connection 行挂着
  「未配置」值（#93 断言的那一屏）。真机读数为证的结构（main 上 6fdaf6c 的记录）：
  a11y 树是 `Settings / Connection / 未配置 / Appearance / …`，表单不在这一屏。
* `DUMP_PAIRING_FORM` —— 点进 `Connection` 后的配对表单：Server URL / Direct address (optional)
  / Certificate pin / Pairing code (6 characters) / Pair。文案取自 strings.xml
  （server_url / direct_url / direct_pin / pair_code / pair_connect）， bounds 是示意图形：
  判据只按文本命中，坐标改了也必须还能导航，所以测试里故意用**不同 bounds 的变体**再测一遍。

跑法（沙箱里没 pytest 时走 __main__，读数一样是 N/M passed）：
    python3 -m pytest test_pairing_nav.py -q
    python3 test_pairing_nav.py
"""

from __future__ import annotations

import sys

import pairing_nav as pn


def _node(text="", cls="android.view.View", rid="", box="[0,0][100,60]", clickable="false",
          desc=""):
    return (f'<node class="{cls}" bounds="{box}" text="{text}" resource-id="{rid}" '
            f'content-desc="{desc}" clickable="{clickable}" enabled="true" />')


def _xml(nodes: list[str]) -> str:
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>\n'
            '<hierarchy rotation="0">\n' + "\n".join(nodes) + "\n</hierarchy>")


# 1) pm clear 之后的落点：设置首屏「未配置」。Connection 行 = 可点击 Row + 两个文本子节点
#    （SettingsNavRow 的真实形状），值是 hostOf(空地址) 打出的「未配置」。没有 Server URL。
DUMP_SETTINGS_UNCONFIGURED = _xml([
    _node("Settings", cls="android.widget.TextView", box="[63,124][300,196]"),
    _node("", cls="android.view.View", box="[0,420][1080,520]", clickable="true"),
    _node("Connection", cls="android.widget.TextView", box="[88,445][400,493]"),
    _node("未配置", cls="android.widget.TextView", box="[600,449][799,489]"),
    _node("", cls="android.view.View", box="[0,520][1080,620]", clickable="true"),
    _node("Appearance", cls="android.widget.TextView", box="[88,545][400,593]"),
    _node("", cls="android.view.View", box="[0,620][1080,720]", clickable="true"),
    _node("Notifications", cls="android.widget.TextView", box="[88,645][500,693]"),
    _node("", cls="android.view.View", box="[0,1900][1080,2000]", clickable="true"),
    _node("About", cls="android.widget.TextView", box="[88,1925][300,1973]"),
    _node("0.7.2", cls="android.widget.TextView", box="[700,1929][799,1969]"),
    _node("Chats", cls="android.widget.TextView", box="[80,2210][300,2290]"),
    _node("Settings", cls="android.widget.TextView", box="[800,2210][1000,2290]"),
])

# 2) 点 Connection 之后：配对表单。字段是 Compose OutlinedTextField：标签浮在上边框，
#    EditText 自己成节点（label 与框的 bounds 重叠 —— tap_field_below 靠这个找框）。
DUMP_PAIRING_FORM = _xml([
    _node("Settings", cls="android.widget.TextView", box="[63,124][300,196]"),
    _node("Connection", cls="android.widget.TextView", box="[63,220][400,292]"),
    _node("Server address, direct endpoint, token and pairing",
          cls="android.widget.TextView", box="[63,300][1017,340]"),
    _node("", cls="android.widget.EditText", rid="cd.hermes.hermeslink:id/server",
          box="[63,420][1017,560]", clickable="true"),
    # 浮label 骑在框的上边框上：中心实测落在框 bounds 内（tap_field_below 靠这条找框）。
    _node("Server URL", cls="android.widget.TextView", box="[95,404][280,448]"),
    _node("", cls="android.widget.EditText", rid="cd.hermes.hermeslink:id/direct",
          box="[63,600][1017,740]", clickable="true"),
    _node("Direct address (optional)", cls="android.widget.TextView", box="[95,578][420,620]"),
    _node("", cls="android.widget.EditText", rid="cd.hermes.hermeslink:id/pin",
          box="[63,780][1017,920]", clickable="true"),
    _node("Certificate pin (sha256, base64)", cls="android.widget.TextView",
          box="[95,758][520,800]"),
    _node("This device signs in with its own paired credential — no shared token needed.",
          cls="android.widget.TextView", box="[63,960][1017,1000]"),
    _node("", cls="android.widget.EditText", rid="cd.hermes.hermeslink:id/pair_code",
          box="[63,1060][820,1200]", clickable="true"),
    _node("Pairing code (6 characters)", cls="android.widget.TextView",
          box="[95,1038][430,1080]"),
    _node("Pair", cls="android.widget.Button", rid="cd.hermes.hermeslink:id/pair",
          box="[840,1080][1017,1180]", clickable="true"),
    # 真机 dump 里 & 是转义过的（`Save &amp; test`）—— 夹具照真机的转义写，否则整份 XML 解析失败。
    _node("Save &amp; test", cls="android.widget.Button", box="[63,1260][360,1380]", clickable="true"),
])

# 3) 首启权限弹窗盖在设置首屏上（会吞掉第一次点击 —— #94 记录的形状之一）。
DUMP_PERMISSION_DIALOG = _xml([
    _node("Allow HermesLink to send you notifications?", cls="android.widget.TextView",
          box="[126,1250][954,1390]"),
    _node("Allow", cls="android.widget.Button", rid="android:id/button1",
          box="[600,1560][1000,1680]", clickable="true"),
    _node("Don't allow", cls="android.widget.Button", rid="android:id/button2",
          box="[200,1560][580,1680]", clickable="true"),
]) + ""  # 与设置首屏的节点混在一起也没关系：判据先看弹窗

# 4) 中文界面的设置首屏（launch_app 固定 en，但 sweep 实测两种语言都出现过 —— 657c513）。
DUMP_SETTINGS_ZH = DUMP_SETTINGS_UNCONFIGURED.replace('text="Connection"', 'text="连接"')

# 5) ZTE A2023P 把 ASCII 做了全角字形映射（story A-293，2026-11-16 实测）：
#    同一段界面截图里是 ASCII，dump 里却是全角。这里连字母一起全角（最坏情况），
#    判据必须折回半角后仍认得那一行。
DUMP_SETTINGS_FULLWIDTH = DUMP_SETTINGS_UNCONFIGURED.replace(
    'text="Connection"', 'text="Ｃｏｎｎｅｃｔｉｏｎ"')

# 6) 表单被全角映射：Server URL 变成全角字母 + 表意空格（U+3000），配对码区照旧。
DUMP_PAIRING_FORM_FULLWIDTH = DUMP_PAIRING_FORM.replace(
    'text="Server URL"', 'text="Ｓｅｒｖｅｒ　ＵＲＬ"')


def test_settings_landing_needs_the_connection_tap():
    """#94 的核心：落在设置首屏时，下一步必须是点 Connection，不是假定已在表单。"""
    step = pn.next_nav_step(DUMP_SETTINGS_UNCONFIGURED)
    assert step["action"] == "tap", step
    assert step["target"] == "Connection", step
    assert "server url" in step["expect"].lower(), step
    assert step["hit"]["text"] == "Connection", step


def test_settings_landing_is_not_the_form():
    """#93 的核心：这一屏判「到达表单」必须为假（旧判据就是这么红到 2/10 的）。"""
    assert pn.at_pairing_form(DUMP_SETTINGS_UNCONFIGURED) is False
    assert pn.at_settings_unconfigured(DUMP_SETTINGS_UNCONFIGURED) is True


def test_pairing_form_reads_as_arrived():
    """表单上 next_nav_step 必须回答 arrived，并给命中的控件（resource-id 可打印）。"""
    assert pn.at_pairing_form(DUMP_PAIRING_FORM) is True
    step = pn.next_nav_step(DUMP_PAIRING_FORM)
    assert step["action"] == "arrived", step
    assert step["hit"]["id"] == "cd.hermes.hermeslink:id/server", step


def test_form_arrival_survives_different_bounds():
    """判据不认坐标：同一表单换一套 bounds（不同设备/字体）仍然 arrived。"""
    moved = DUMP_PAIRING_FORM.replace("[63,420][1017,560]", "[40,380][980,540]") \
                            .replace("[95,398][280,440]", "[70,360][260,400]")
    assert pn.at_pairing_form(moved) is True
    assert pn.next_nav_step(moved)["action"] == "arrived"


def test_connection_found_by_text_when_layout_moves():
    """设置页行位置变了也要找到 Connection：按文本，不按坐标。"""
    moved = DUMP_SETTINGS_UNCONFIGURED.replace("[88,445][400,493]", "[120,640][460,700]")
    step = pn.next_nav_step(moved)
    assert step["action"] == "tap" and step["target"] == "Connection", step


def test_permission_dialog_goes_before_the_connection_tap():
    """弹窗盖着时先点 Allow —— 否则那一下被弹窗吞掉（#94 记录的形状 1）。"""
    step = pn.next_nav_step(DUMP_PERMISSION_DIALOG)
    assert step["action"] == "tap", step
    assert step["target"] == "Allow", step
    assert "dialog" in step["expect"].lower(), step


def test_empty_dump_retries_instead_of_tapping():
    """空/坏 dump 是「读不到」：回 retry-dump，绝不回一个 tap。"""
    for bad in ("", "   ", "<hierarchy>not xml", "<hierarchy></hierarchy>",
                # 被截断的输出（有 <hierarchy 但没有闭合标签）同样不是可用树 —— story A-293。
                '<hierarchy rotation="0"><node class="android.widget.TextView" text="Connection"'):
        step = pn.next_nav_step(bad)
        assert step["action"] == "retry-dump", (bad[:20], step)


def test_fullwidth_connection_row_is_accepted():
    """ZTE 全角映射（Connection → Ｃｏｎｎｅｃｔｉｏｎ）后仍要认得那一行并 tap。"""
    step = pn.next_nav_step(DUMP_SETTINGS_FULLWIDTH)
    assert step["action"] == "tap", step
    import ui_xml
    assert ui_xml.fold_fullwidth(step["target"]).lower() == "connection", step


def test_fullwidth_pairing_form_reads_as_arrived():
    """全角 Server URL（含表意空格）的表单仍判 arrived —— 折回半角后比较。"""
    assert pn.at_pairing_form(DUMP_PAIRING_FORM_FULLWIDTH) is True
    assert pn.next_nav_step(DUMP_PAIRING_FORM_FULLWIDTH)["action"] == "arrived"


def test_chinese_settings_row_is_accepted():
    zh = pn.next_nav_step(DUMP_SETTINGS_ZH)
    assert zh["action"] == "tap" and zh["target"] == "连接", zh


def test_partial_form_wants_a_scroll_not_another_tap():
    """只看到 Server URL、没看到配对码区：是表单滚了一半，不该判到达也不该乱点。"""
    partial = _xml([
        _node("Connection", cls="android.widget.TextView", box="[63,220][400,292]"),
        _node("Server URL", cls="android.widget.TextView", box="[95,398][280,440]"),
        _node("", cls="android.widget.EditText", box="[63,420][1017,560]", clickable="true"),
        _node("Direct address (optional)", cls="android.widget.TextView",
              box="[95,578][420,620]"),
    ])
    assert pn.at_pairing_form(partial) is False
    step = pn.next_nav_step(partial)
    assert step["action"] == "scroll-down", step


def test_unrecognised_screen_reports_what_it_saw():
    """既不是落点也不是表单 → unknown，且 seen 里带实际界面（失败报告的原料）。"""
    other = _xml([
        _node("Chats", cls="android.widget.TextView", box="[63,124][300,196]"),
        _node("No conversations yet", cls="android.widget.TextView", box="[63,900][600,950]"),
    ])
    step = pn.next_nav_step(other)
    assert step["action"] == "unknown", step
    assert "No conversations yet" in step["seen"], step


def test_failure_summary_names_the_landing_page():
    """失败报告要能说「实际 dump 里有什么」：设置首屏摘要里必须有 Connection 与 未配置。"""
    seen = pn.summarize(DUMP_SETTINGS_UNCONFIGURED)
    assert "Connection" in seen and "未配置" in seen, seen
    assert "Server URL" not in seen, seen


def test_nav_plan_matches_the_gate_dry_run():
    """静态步表：导航段就这四步（dry-run 打印它，协调者核对步序）。"""
    plan = pn.nav_plan()
    assert [s["step"] for s in plan] == ["N1", "N2", "N3", "N4"], plan
    assert "Connection" in plan[2]["target"], plan


def _selftest() -> int:
    fns = [f for name, f in sorted(globals().items()) if name.startswith("test_") and callable(f)]
    passed = 0
    for fn in fns:
        try:
            fn()
        except AssertionError as exc:
            print(f"FAIL  {fn.__name__} — {exc}")
        except Exception as exc:  # noqa: BLE001 — 夹具坏了要看得见，不许静默
            print(f"ERROR {fn.__name__} — {type(exc).__name__}: {exc}")
        else:
            passed += 1
            print(f"PASS  {fn.__name__}")
    print(f"\n{passed}/{len(fns)} passed")
    return 0 if passed == len(fns) else 1


if __name__ == "__main__":
    sys.exit(_selftest())
