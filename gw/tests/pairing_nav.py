#!/usr/bin/env python3
"""配对导航的**纯函数**判据：输入一份 uiautomator dump 文本，输出下一步该点的控件。

拆出这个文件的原因（#93 #94，判据侧）：`pm clear` 后 App 落在设置页「未配置」，配对表单在
`Connection` 这层二级页里 —— 判据必须先按界面内容决定下一步，而不是假设「清完数据就在表单上」。
这条决策链原来长在 device_ui.open_pairing_form 里，和 adb 缠在一起，没法在没有设备的沙箱里测；
抽成纯函数后可以用 hand-write 的 dump 文本直接单测（test_pairing_nav.py），判据对不对不再
依赖真机。

约定：
* 输入是 **uiautomator dump 的 XML 原文**（不是拼过的 screen() 摘要）—— 摘要丢 class/enabled/
  bounds，失败时说不清「实际 dump 里有什么」。
* 输出永远带「下一步该点的控件」的原文文本与命中方式，调用点照它点，不许再自己找坐标。
* 空 dump / 坏 XML 一律回 `retry-dump`，**不是** tap —— 空 dump 是「读不到」不是「控件不在」
  （device_ui.dump_nodes 的 docstring 记着这条，2026-10-26 门禁因此把 BACK 拍在空白上过）。

    python3 -c "import pairing_nav as p; print(p.next_nav_step(open('/tmp/ui.xml').read()))"
"""

from __future__ import annotations

import ui_xml

# 界面语言：门禁启动 App 时带 hl_locale=en（device_ui.launch_app），但 2026-11-08 的 sweep
# 实测同一场里两种语言都出现过，所以两套文本都认。
CONNECTION_LABELS = ("Connection", "连接")
SERVER_URL_MARK = "server url"
PAIR_CODE_MARK = "pairing code"
PAIR_BUTTON_TEXTS = ("pair",)
PAIR_BUTTON_MARKS = ("pair",)
UNCONFIGURED_MARKS = ("未配置", "not configured")
ALLOW_LABELS = ("Allow", "允许")
NOTIFICATION_MARKS = ("notification", "通知")

# 表单的可辨识元素：地址框标签 + 配对码区（标签或按钮）。两者都在才算「到了表单」，
# 只看到一个会把「滚动到一半的设置页」误判成到达。
FORM_REQUIRED = (SERVER_URL_MARK,)
FORM_ANY = (PAIR_CODE_MARK, "pair")


def parse_nodes(dump_text: str) -> list[dict]:
    """uiautomator XML → 节点列表（text / desc / id / class / clickable / box）。

    坏 XML / 空串返回空列表，不抛 —— 调用点要的是「读不到」这个事实，不是 traceback。
    """
    return ui_xml.parse_nodes(dump_text)


def _fold(text: str) -> str:
    """比较前把全角 ASCII 折回半角（ZTE 上 `：／` 之类的字形映射，见 ui_xml.fold_fullwidth）。"""
    return ui_xml.fold_fullwidth(text)


def _texts(nodes: list[dict]) -> list[str]:
    return [n["text"] for n in nodes if n["text"]]


def _hits(nodes: list[dict], needle: str, exact: bool = False) -> list[dict]:
    low = _fold(needle).lower()
    out = []
    for n in nodes:
        t = n["text"]
        if not t:
            continue
        t = _fold(t).lower()
        if (t == low) if exact else (low in t):
            out.append(n)
    return out


def at_pairing_form(dump_text: str | list[dict]) -> bool:
    """界面上是不是配对表单（Server URL + 配对码标签/Pair 按钮都在）。"""
    nodes = dump_text if isinstance(dump_text, list) else parse_nodes(dump_text)
    if not nodes:
        return False
    texts = [_fold(t).lower() for t in _texts(nodes)]
    if not any(SERVER_URL_MARK in t for t in texts):
        return False
    return any(any(mark in t for mark in FORM_ANY) for t in texts)


def at_settings_unconfigured(dump_text: str | list[dict]) -> bool:
    """界面上是不是设置首屏的「未配置」落点（#93 要断言的那一屏）。

    判据是「Connection 行在 + 没有表单标记」：行文本来自 SettingsNavRow 的标题，
    未配置徽标是它的 value（hostOf 空地址时打「未配置」）。不认坐标。
    """
    nodes = dump_text if isinstance(dump_text, list) else parse_nodes(dump_text)
    if not nodes or at_pairing_form(nodes):
        return False
    has_row = any(_hits(nodes, label, exact=True) or _hits(nodes, label)
                  for label in CONNECTION_LABELS)
    if not has_row:
        return False
    texts = [_fold(t).lower() for t in _texts(nodes)]
    return not any(SERVER_URL_MARK in t for t in texts)


def permission_dialog_up(dump_text: str | list[dict]) -> bool:
    """首启的通知权限弹窗是否盖在界面上（它会吞掉第一次点击）。"""
    nodes = dump_text if isinstance(dump_text, list) else parse_nodes(dump_text)
    texts = [_fold(t).lower() for t in _texts(nodes)]
    has_allow = any(t == a.lower() or a.lower() in t for t in texts for a in ALLOW_LABELS)
    has_notif = any(m in t for t in texts for m in NOTIFICATION_MARKS)
    return has_allow and has_notif


def summarize(dump_text: str | list[dict], limit: int = 14) -> str:
    """失败报告用的界面摘要：前 limit 个有文本的节点，带 resource-id（若有）。"""
    nodes = dump_text if isinstance(dump_text, list) else parse_nodes(dump_text)
    if not nodes:
        return "<no parseable dump>"
    parts = []
    for n in _texts_nodes(nodes)[:limit]:
        label = n["text"] if n["text"] else (n["desc"] or f"<{n['class'].split('.')[-1]}>")
        if n["id"]:
            label += f" [{n['id']}]"
        parts.append(label)
    return " | ".join(parts) if parts else "<dump had no text nodes>"


def _texts_nodes(nodes: list[dict]) -> list[dict]:
    return [n for n in nodes if n["text"] or n["desc"]]


def _step(action: str, *, target: str = "", mode: str = "exact", expect: str = "",
          why: str = "", hit: dict | None = None, seen: str = "") -> dict:
    """统一形状：action / target（控件原文）/ mode（tap 还是 tap-contains）/ expect（到达判据）
    / hit（命中的控件读数）/ seen（失败时给的实际界面）。"""
    out: dict = {"action": action, "target": target, "mode": mode, "expect": expect, "why": why}
    if hit is not None:
        out["hit"] = {"text": hit["text"], "id": hit["id"], "class": hit["class"], "box": hit["box"]}
    if seen:
        out["seen"] = seen
    return out


def next_nav_step(dump_text: str) -> dict:
    """给当前界面快照，说下一步该点哪个控件（真实用户路径，不写坐标、不写死后门）。

    决策优先级（每一步都要断言到达，见 device_pairing.py 的分步表）：
      1. 读不到界面（空/坏 dump）→ retry-dump，不许点；
      2. 权限弹窗盖在上面 → 先点 Allow（它会吞掉后面的点击）；
      3. 已在配对表单 → arrived（到达，别再点）；
      4. 设置首屏有 Connection 行 → tap 该行的原文（expect: 表单出现）；
      5. 都不像 → unknown，带界面摘要 —— 调用点据此报「卡在第几步」。
    """
    nodes = parse_nodes(dump_text)
    if not nodes:
        return _step("retry-dump", expect="a parseable a11y tree",
                     why="dump is empty or unparsable — that is 'could not read', not 'not on screen'")
    seen = summarize(nodes)
    if permission_dialog_up(nodes):
        allow = None
        for label in ALLOW_LABELS:
            got = _hits(nodes, label, exact=True) or _hits(nodes, label)
            if got:
                allow = got[0]
                break
        return _step("tap", target=allow["text"] if allow else "Allow",
                     mode="exact" if allow else "contains",
                     expect="the permission dialog is gone",
                     why="first-run permission dialog swallows the next tap",
                     hit=allow, seen=seen)
    if at_pairing_form(nodes):
        # 下一步要点的是地址框本身：hit 给出拥有 "Server URL" 标签的那个 EditText
        # （Compose 浮label 坐在框的上边框上，标签中心落在框 bounds 内 —— tap_field_below 实测的同一条规则）。
        labels = _hits(nodes, "Server URL")
        edits = [n for n in nodes if "EditText" in n["class"]]
        hit = labels[0] if labels else None
        if labels and edits:
            ly = (labels[0]["box"][1] + labels[0]["box"][3]) // 2
            # 容差只用于「哪个框拥有这个标签」，不改变点哪里：浮label 中心实测就在框顶线附近，
            # 字体缩放会让它差出十几像素，没有容差就会退化成 label 读数（丢 resource-id）。
            TOL = 30
            owner = [n for n in edits if n["box"][1] - TOL <= ly <= n["box"][3] + TOL]
            if owner:
                hit = owner[0]
        return _step("arrived", target="Server URL", expect="pairing form on screen",
                     why="Server URL and the pairing field/button are both visible",
                     hit=hit, seen=seen)
    if any(SERVER_URL_MARK in t for t in (_fold(x).lower() for x in _texts(nodes))):
        # 已经在表单上了，只是配对码区还滚在屏幕外 —— 顶栏标题也叫 Connection，
        # 所以这个分支必须排在点 Connection 之前，否则会在表单上再点一次顶栏。
        return _step("scroll-down", target=PAIR_CODE_MARK,
                     expect="Pairing code field visible",
                     why="form is partially scrolled — the pairing field sits below the fold",
                     seen=seen)
    for label in CONNECTION_LABELS:
        got = _hits(nodes, label, exact=True)
        mode = "exact"
        if not got:
            got = _hits(nodes, label)
            mode = "contains"
        if got:
            return _step("tap", target=got[0]["text"], mode=mode,
                         expect="pairing form (Server URL + Pairing code) on screen",
                         why="the pairing form is one hop behind the Connection row (settings list is the landing page)",
                         hit=got[0], seen=seen)
    return _step("unknown", expect="settings list (Connection row) or the pairing form",
                 why="neither the landing page nor the pairing form is recognisable in this dump",
                 seen=seen)


def nav_plan() -> list[dict]:
    """导航段本身的静态步表（--dry-run 打印、单测比对用；真机执行时逐步取 next_nav_step）。"""
    return [
        {"step": "N1", "action": "read-dump", "expect": "a parseable a11y tree",
         "decides": "next_nav_step(dump)"},
        {"step": "N2", "action": "tap-permission-if-present", "target": "Allow",
         "expect": "permission dialog gone"},
        {"step": "N3", "action": "tap-connection-row", "target": "Connection | 连接",
         "expect": "pairing form (Server URL + Pairing code)"},
        {"step": "N4", "action": "assert-arrived", "target": "Server URL",
         "expect": "at_pairing_form(dump) == True"},
    ]
