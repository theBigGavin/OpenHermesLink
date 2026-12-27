#!/usr/bin/env python3
"""ui_xml / ui_dump 的纯函数单测 —— 不需要设备、不需要 adb。

story A-293 的三样读数形态都钉在这里：
* **全角/字形映射** —— `fold_fullwidth` 把 `HTTPS：／／…` 折回 ASCII；比较用，不改节点原文；
* **带噪声的输出** —— `extract_xml` 从「UI hierchary dumped to: …」这类状态行里截出 XML；
* **输出不完整** —— `extract_xml` 对被截断的 `<hierarchy` 回 `truncated`（**不是**可用树），
  解析出 0 个节点时 `parse_nodes` 回 []，门禁据此判「读不到」而不是「控件不在」。

跑法：`python3 test_ui_dump.py`（沙箱无 pytest 时走 __main__，读数一样是 N/M passed）。
"""

from __future__ import annotations

import sys

import ui_dump
import ui_xml


def test_fold_fullwidth_ascii_and_ideographic_space():
    # 原始读数形状（#293）：字母/数字不变，冒号与斜杠被映射成全角。
    assert ui_xml.fold_fullwidth("HTTPS：／／203.0.113.10：50191") == "HTTPS://203.0.113.10:50191"
    # 表意空格 U+3000 → 普通空格。
    assert ui_xml.fold_fullwidth("Ｓｅｒｖｅｒ　ＵＲＬ") == "Server URL"
    # 中文与普通 ASCII 原样。
    assert ui_xml.fold_fullwidth("未配置 Connection") == "未配置 Connection"


def test_extract_xml_strips_status_line():
    raw = ("UI hierchary dumped to: /dev/tty\n"
           "<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>"
           '<hierarchy rotation="0"><node text="Connection" /></hierarchy>\n')
    xml, status = ui_xml.extract_xml(raw)
    assert status == "ok", status
    assert xml.startswith("<?xml")
    assert xml.endswith("</hierarchy>")
    assert ui_xml.parse_nodes(xml)[0]["text"] == "Connection"


def test_extract_xml_classifies_the_failure_forms():
    assert ui_xml.extract_xml("")[1] == "empty"
    assert ui_xml.extract_xml("   \n")[1] == "empty"
    assert ui_xml.extract_xml("ERROR: could not get idle state.")[1] == "no-xml"
    trunc, status = ui_xml.extract_xml(
        '<hierarchy rotation="0"><node text="Connection"')
    assert status == "truncated", status
    # 截断的树不算可用树：解析回 []。
    assert ui_xml.parse_nodes(trunc) == []


def test_parse_nodes_keeps_raw_text_and_bounds():
    raw = ('<?xml version="1.0"?><hierarchy rotation="0">'
           '<node class="android.widget.TextView" text="Server URL" '
           'content-desc="" resource-id="cd.hermes.hermeslink:id/label" clickable="false" '
           'enabled="true" bounds="[95,404][280,448]" /></hierarchy>')
    n = ui_xml.parse_nodes(raw)[0]
    assert n["text"] == "Server URL"
    assert n["id"] == "cd.hermes.hermeslink:id/label"
    assert n["box"] == (95, 404, 280, 448)


def test_parse_nodes_keeps_fullwidth_text_verbatim():
    """节点原文不折叠：失败报告要能贴出设备上的真实字节。"""
    raw = ('<hierarchy rotation="0"><node class="android.widget.EditText" '
           'text="HTTPS：／／203.0.113.10：50191" bounds="[0,0][10,10]" /></hierarchy>')
    assert ui_xml.parse_nodes(raw)[0]["text"] == "HTTPS：／／203.0.113.10：50191"


def test_dump_unavailable_report_names_every_strategy():
    """读不出时报告必须逐条点名读法 + 原始输出 —— 不许只回一句「读不到」。"""
    readings = [
        {"strategy": "exec-out-tty", "status": "no-idle-state", "parse_error": "",
         "bytes": 0, "output_snippet": "ERROR: could not get idle state."},
        {"strategy": "file-cat", "status": "truncated", "parse_error": "",
         "bytes": 42, "output_snippet": '<hierarchy rotation="0"><node'},
        {"strategy": "compressed", "status": "no-xml", "parse_error": "",
         "bytes": 7, "output_snippet": "error\n"},
    ]
    exc = ui_dump.DumpUnavailable(readings, attempts=2)
    rep = exc.report()
    for name in ("exec-out-tty", "file-cat", "compressed"):
        assert name in rep, rep
    assert "could not get idle state" in rep, rep
    assert "truncated" in rep, rep


class _FakeProc:
    def __init__(self, stdout=b"", returncode=0, stderr=b""):
        self.stdout = stdout
        self.returncode = returncode
        self.stderr = stderr


GOOD_XML = ('<?xml version="1.0" encoding="UTF-8" standalone="yes" ?><hierarchy rotation="0">'
            '<node index="0" text="Connection" class="android.widget.TextView" '
            'bounds="[88,445][799,493]" /></hierarchy>')

# devbox 模拟器实测（2026-11-16）：uiautomator dump 的 stdout/stderr 是这一行，但**文件照写有效 XML**；
# 旧实现只看 stdout/rc，于是把这条噪音判成 no-xml（门禁在 step 5/8 卡死）。
NULL_ROOT_NOISE = "ERROR: null root node returned by UiTestAutomationBridge."
DUMP_DEFAULT_PATH = "/sdcard/window_dump.xml"


def _noisy_dump_stub(cat_payload, dump_stderr=NULL_ROOT_NOISE):
    """造一台「dump 打印 null root 噪音、文件却有效」的设备（devbox 的形状）。

    cat_payload(path) 决定某个路径被 cat 时回什么：读不到就回 `cat: <path>: No such file...`。
    """
    def behavior(cmd, text=True):
        if "/dev/tty" in cmd:
            return "", dump_stderr
        if "uiautomator dump" in cmd:
            # stdout 空（噪音在 stderr），文件照写；判据绝不能是这行 stdout。
            return "", dump_stderr
        if "exec-out cat" in cmd:
            path = cmd.rsplit(" ", 1)[-1]
            return cat_payload(path), ""
        return "", ""
    return behavior


def test_read_recovers_when_dump_noise_but_default_file_is_valid():
    """A-302 核心回归：噪音 + 有效文件 → 必须读到树（旧实现判 no-xml）。

    设备只有 ROM 默认落点 /sdcard/window_dump.xml 有内容，旧的硬编码 /sdcard/ui.xml 不存在 ——
    正是 devbox 上 `cat: /sdcard/ui.xml: No such file or directory` 的形状。
    """
    real = ui_dump.devhost.run
    behavior = _noisy_dump_stub(
        lambda path: GOOD_XML if path == DUMP_DEFAULT_PATH
        else f"cat: {path}: No such file or directory")

    def run(cmd, timeout=120, text=True):
        out, err = behavior(cmd, text)
        return _FakeProc(out.encode() if not text else out,
                         stderr=err.encode() if not text else err)

    ui_dump.devhost.run = run
    try:
        res = ui_dump.read(retries=1, pause=0)
    finally:
        ui_dump.devhost.run = real
    assert res.ok(), "noise+valid file must still read the tree:\n" + res.failure().report()
    assert res.nodes[0]["text"] == "Connection", res.explain()


def test_read_stays_red_on_pure_noise():
    """反向自检①：只有噪音、哪个路径都没有文件 → 必须仍判红，且点名策略/路径/原始输出。"""
    real = ui_dump.devhost.run
    behavior = _noisy_dump_stub(
        lambda path: f"cat: {path}: No such file or directory")

    def run(cmd, timeout=120, text=True):
        out, err = behavior(cmd, text)
        return _FakeProc(out.encode() if not text else out,
                         stderr=err.encode() if not text else err)

    ui_dump.devhost.run = run
    try:
        res = ui_dump.read(retries=1, pause=0)
    finally:
        ui_dump.devhost.run = real
    assert not res.ok(), res.explain()
    rep = res.failure().report()
    assert "null root node" in rep or "null-root" in rep, rep
    assert "file-cat" in rep and DUMP_DEFAULT_PATH in rep, rep


def test_read_stays_red_on_truncated_file():
    """反向自检②：文件存在但被截断 → 判红，且读数里出现 truncated（不是可用树）。"""
    real = ui_dump.devhost.run
    behavior = _noisy_dump_stub(
        lambda path: '<hierarchy rotation="0"><node text="Connection"',
        dump_stderr="")

    def run(cmd, timeout=120, text=True):
        out, err = behavior(cmd, text)
        return _FakeProc(out.encode() if not text else out,
                         stderr=err.encode() if not text else err)

    ui_dump.devhost.run = run
    try:
        res = ui_dump.read(retries=1, pause=0)
    finally:
        ui_dump.devhost.run = real
    assert not res.ok(), res.explain()
    statuses = [r["status"] for r in res.readings]
    assert "truncated" in statuses, res.failure().report()


def test_read_falls_back_to_the_file_transport():
    """模拟「exec-out /dev/tty 读不出、落地文件读得读」的 ROM：必须换读法拿到树。"""
    real = ui_dump.devhost.run

    def behavior(cmd, text):
        if cmd.endswith("/dev/tty"):
            return "ERROR: could not get idle state."
        if "uiautomator dump" in cmd:
            return "UI hierchary dumped to: /sdcard/ui.xml"
        if "exec-out cat" in cmd:
            return GOOD_XML
        return ""

    ui_dump.devhost.run = lambda cmd, timeout=120, text=True: _FakeProc(
        (behavior(cmd, text).encode() if not text else behavior(cmd, text)))
    try:
        res = ui_dump.read(retries=1)
    finally:
        ui_dump.devhost.run = real
    assert res.ok(), res.readings
    assert res.strategy == "file-cat", res.strategy
    assert res.nodes[0]["text"] == "Connection"


def test_read_reports_when_every_transport_fails():
    """三种读法全失败：ok() 为假，且读数里三种都在，原因可点名。"""
    real = ui_dump.devhost.run
    ui_dump.devhost.run = lambda cmd, timeout=120, text=True: _FakeProc(b"" if not text else "")
    try:
        res = ui_dump.read(retries=1)
    finally:
        ui_dump.devhost.run = real
    assert not res.ok()
    names = [r["strategy"] for r in res.readings]
    assert names == ["exec-out-tty", "file-cat", "compressed"], names
    assert not res.failure().report().strip().endswith(":")  # 有内容，不是空报告


def test_device_ui_screen_falls_back_when_emu_returns_empty():
    """emu_ui 读成空时 screen() 走多策略回读（不再把「读不到」当成「屏幕是空的」）。"""
    import device_ui
    real_ui, real_nodes = device_ui.ui, ui_dump.read_nodes
    device_ui.ui = lambda *a, **k: ""
    ui_dump.read_nodes = lambda *a, **k: [
        {"text": "Connection", "box": (0, 100, 10, 120)},
        {"text": "未配置", "box": (0, 200, 10, 220)},
    ]
    try:
        s = device_ui.screen()
    finally:
        device_ui.ui, ui_dump.read_nodes = real_ui, real_nodes
    assert "Connection" in s and "未配置" in s, s
    assert s.index("Connection") < s.index("未配置"), s  # 视觉顺序：y 小的在前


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
