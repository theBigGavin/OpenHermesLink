"""网关出站统一格式化（M-440 / 账本 #362）。

为什么要有这一步（owner 2026-11-25 两段原话）：
  「不只是你自己，要看**网关或者 plugin**，**所有 node、profile 的消息都应该格式化**。」
  「我觉得不是到处打补丁，而是**在网关层统一拦截格式化**。」

病灶：节点（agent）发出的**纯文本多行块**（自省 review / cron 响应 / 内部运行日志 / 工具结果摘要）
在 markdown 里只是普通段落，换行会被并成一整行，读起来就是"一坨没格式化"；而这条路径原先
**一处都没有**做加工（分享页 `markdown.py` 只负责把**已经是 markdown** 的文本画出来）。修法不是
在各生产方各写一遍，而是在网关出站这一处收口：所有 node → app 的文本过同一个 normalizer。

口径（确定性、**禁 LLM**，复用治理仓 `ops/alert_format.py` 的既有约定）：
  · 多行纯文本块 → 段落 + 列表项；`标签：值`、`PASS|FAIL 名字 — 读数`、`R1/R2 …` 成条；
  · 已带 markdown 结构的行（标题/列表/有序/任务/引用/分隔线/围栏/表格）保持原样；
  · **幂等**：已经合规的文本逐字节不变（统一拦截不许变成统一改坏）；
  · **保护不可改内容**：代码围栏内的内容、行内代码、表格、URL 一个字都不动（单测钉住）；
  · **不通过也要可见**：规范化后仍不合规 → 计数 + 回帧原因，绝不静默放行。

块正则复用 `markdown.py` 那一套（分享页渲染器与客户端同源），避免两份正则各自漂移。
"""

from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple

# 块正则与分享页渲染器共用（都镜像两端客户端）。
from .markdown import (
    _BULLET,
    _FENCE,
    _HEADING,
    _NUMBERED,
    _TABLE_DIVIDER,
    _TASK,
)

# `PASS|FAIL 名字 — 读数`（alert_format._BULLET 同口径：破折号或连字符做分隔）。
_PASSFAIL = re.compile(r"^\s*(PASS|FAIL)\s+(\S.*?)\s+[—-]\s+(.*)$")
# `R1 …` / `Q3 …` 规则号条目（alert_format._RULE 同口径）。
_RULE_LINE = re.compile(r"^\s*((?:R|Q)\d+)\s+(.*)$")
# `标签：值`（半角/全角冒号都认；标签最长 20 字符）。值必须非空，纯标签行不算。
_KV = re.compile(r"^([^：:]{1,20})[：:]\s*(\S.*)$")
# alert_format._CMD：行内的 `bash …` 命令套反引号（可点可复制）。
_CMD = re.compile(r"(bash [^，。；\s][^，。；]*)")
# 这些"标签"其实是 URL scheme / 时间，不当作 `标签：值`。
_SCHEMES = frozenset({
    "http", "https", "ftp", "ftps", "file", "www", "ws", "wss", "mailto", "ssh", "git", "tel",
    "data", "irc", "ircs", "sftp",
})
# 标签里出现这些就不当作标签（避免把句子抄成列表项）。
_LABEL_FORBIDDEN = "`[]<>，。！？；、,;!?…"

_DISABLE_VALUES = frozenset({"0", "off", "false", "no", "disabled"})

# M-444：正文单行超过这个字数（且行内出现下面任一形态）就必须拆行 —— 一条 300+ 字的单行正文里
# `1. 2. 3.` 挤在一起，M-440 的"含标记即合规、只规范化多行块"口径会原样放行（changed=False），
# 老板看到的仍是一坨。阈值在判据 gw/tests/message_format_test.py 里钉死。
LONG_LINE_CHARS = 120

# M-445/M-447：一条消息"人读得动"的单行上限。取值 400 = owner 面向线上的口径
# `ops/checks/message_format_coverage.py`（`--max-line` 默认 400，"遮掉围栏/行内代码后最长行 > 400
# 即视为没格式化"）；模块与线上覆盖率共用同一数字，避免两份阈值各自漂移。判据里钉死（M-447：判
# **输出**——规范化之后的文本，而不是只看输入是否被判成要改）。
MAX_READABLE_CHARS = 400

# M-445：`标签：值` 的**值**是一整句话时不算标签对（`lesson: searching upstream …` / `Includes: …`）。
# 真实消息的英文长行里冒号满地都是，旧口径会把句中的 `word:` 当标签加粗成 `- **word**：`，
# 既把正文改坏、又破坏"只插换行"的可还原性。值里带句末标点、或超过这个长度，一律不当标签。
_KV_MAX_VALUE_CHARS = 40

# 行内连续编号项 token：`1.` / `1、` / `1）` / `（1）` / `(1)`（全/半角数字与括号/顿号）。
_INLINE_NUM = re.compile(r"[（(]?(\d{1,3})[）)、.．]")
# 行内 `标签：值`：标签 1–20 字、不含句读/空白，值非空（用于"一行塞多个标签"的形态）。
_INLINE_KV = re.compile(r"([^：:\s。！？；，、!?;,.]{1,20})[：:]\s*(\S)")
# 「值是一整句话」的标点集合（用于 `_kv_parts` 判定：值里含句末标点就不当标签对）。
# 中英文，M-445 起含全角冒号；M-447 起含省略号 `…`。
_SENTENCE_END = "。！？；!?;：…"
# M-473：真正**允许断行**的标点 = 句末标点 + 全角冒号 + 省略号。分号 `；`/`;` 是**分句**标点、
# 不是句末标点 —— owner 2026-11-27 实测投递结果：断在「；」之后读起来更乱（"不该断的地方乱断"），
# 故从断点集合**移出**（`_kv_parts` 的值判定仍按上面的 `_SENTENCE_END`，两处口径分开）。
# ASCII 句点 `.` 另判（见 `_sentence_points`）：仅当其后是空白/行尾且前一字非数字，避免把
# `v0.7.98`、`SKILL.md`、`example.com` 里的点号也当成断点。
# M-479：本集合是**连续标点 run** 的成员判定 —— 见 `_punct_run_points`，只在 run 之后断，绝不逐字符断。
# M-491：**全角冒号 `：` 移出断点集合**。它与 M-473 移出的 `；` 同类：是引导/分句标点，不是句末标点 ——
# 断在其后会把引导词单独甩成一行（`对应关系说清楚：` / 值另起一行，owner 当场抓到的"键:值重排"症状）。
# 值判定仍用 `_SENTENCE_END`（含 `：`），两处口径分开（见 `_kv_parts`）。
_BREAK_PUNCT = "。！？!?…"
# M-491 行首避头点：这些标点**不许出现在行首**（中文排版惯例）。断点若落在它们之前，必须后移越过整段
# 标点串，把标点留在上一行行尾。现场：断点落在「）」之后，紧跟的「，」被甩到下一行行首。
_CLINGY_PUNCT = "，。、；：！？）》」”’…"
# 成对保护符号：这些区间里的标点/编号不触发断行（避免把引文里的「。：」拆开、把括号内编号当条目）。
_QUOTE_PAIRS = (
    ("「", "」"), ("『", "』"), ("（", "）"), ("(", ")"),
    ("【", "】"), ("《", "》"), ("〔", "〕"), ("“", "”"), ("‘", "’"), ('"', '"'),
)
# M-445：「标题粘连正文」——`#{1,6}` 后面直接跟正文（`## 标题**加粗**正文`，有无空格都算；
# `##标题**加粗**正文` 这种缺空格的在 CommonMark 里不是标题、但线上覆盖率同样判它粘连）。
_HEADING_GLUED = re.compile(r"^\s{0,3}#{1,6}(?=[ \t]*\S)")
_INLINE_CODE = re.compile(r"`[^`]*`")
_INLINE_BOLD = re.compile(r"\*\*[^*]+?\*\*|__[^_]+?__")
_INLINE_URL = re.compile(r"(?:https?://|www\.)[^\s，。；！？、）】》]+")
# M-473：连续破折号（`—`/`–`）视作**一个序列**（中文破折号 `——` 就是两个 U+2014），只在序列
# 之后断，绝不在序列中间断。见 `_dash_paren_points`。
_DASH_RUN = re.compile(r"[—–]+")

# M-590：`_split_long_line` 快通道。上面每个断点/保护片段生成器都只可能在**特定字符**上匹配，
# 把它们的并集收成一个类；一行里一个都没有时，`_protected_spans` + 各 `*_points` 必然空手而归，
# 却要各扫一遍整行（约 20 遍）。60 KB 的单 token 行（fan-out 背压门禁 200×60KB 的帧）因此要
# 0.4 s/条，把节点摄入 event loop 堵死（门禁读数 59/200 ack）。命中快通道即跳过这些扫描，只留
# 末尾的硬换行兜底 —— 逐字节输出不变（判据 message_format_test 钉住）。
# 字符集 = 各正则实际会命中的字符的并集（数字除外：编号项要 `1.`/`1)` 这种数字**加标点**，
# 标点已在集合里，单有数字不产生断点，故不收数字，免得常见正文（含数字）也退出快通道）。
_SPLITTABLE = re.compile(
    r"[`*_#()\[\]<>\"'|"
    r"（）「」『』【】《》〔〕“”‘’"
    r".:：。．！？!?…—–，,、；;"
    r"/]"
)


def enabled() -> bool:
    """运行时开关（排障 / 判据反向自证用）。默认开。"""
    return os.environ.get("HERMESLINK_MESSAGE_FORMAT", "on").strip().lower() not in _DISABLE_VALUES


@dataclass(frozen=True)
class NormResult:
    """一次规范化的结果。`text` 是出站要用的文本（未变更时与入参逐字节相同）。"""

    text: str
    changed: bool
    compliant: bool
    reason: str = ""


def _bullet(text: str) -> str:
    if "bash " in text:
        text = _CMD.sub(lambda m: "`" + m.group(1).strip() + "`", text)
    return "- " + text


def _is_block_markdown(line: str) -> bool:
    """这一行本身已经是 markdown 块（或表格行）——原样保留，绝不给它加列表前缀。"""
    if _FENCE.match(line) or _HEADING.match(line) or _TASK.match(line):
        return True
    if _BULLET.match(line) or _NUMBERED.match(line):
        return True
    s = line.strip()
    if s.startswith(">") or s.startswith("|"):
        return True
    return s in ("---", "***", "___")


def _kv_parts(line: str) -> Optional[Tuple[str, str]]:
    """`标签：值` 拆成 (标签, 值)；不放心的一律返回 None（当作普通段落，绝不乱加粗）。"""
    m = _KV.match(line)
    if not m:
        return None
    label, value = m.group(1).strip(), m.group(2).strip()
    if not label or not value:
        return None
    if label.lower().rstrip(".") in _SCHEMES:
        return None
    if "://" in line:  # 这行含 URL（`见 https://…` 也会被误判成 `标签：值`）→ 整行不动
        return None
    if any(ch in label for ch in _LABEL_FORBIDDEN):
        return None
    if label.replace(".", "").isdigit():  # `12:30` / `127.0.0.1:8890`
        return None
    if line[: m.end(1)].count("`") % 2 == 1:  # 冒号落在行内代码里 → 别动
        return None
    if any(ch in label for ch in "*_~"):  # 标签自带行内标记（`**版本标识**：`）不是 `标签：值`
        return None
    if any(ch in value for ch in _SENTENCE_END):  # 值是一整句话，不是短值
        return None
    if len(value) > _KV_MAX_VALUE_CHARS:
        return None
    return label, value


def _format_item(line: str) -> Optional[str]:
    """把一行结构化文本格式化成列表项；认不出返回 None（=普通段落）。"""
    m = _PASSFAIL.match(line)
    if m:
        state, name, reading = m.group(1), m.group(2).strip(), m.group(3).strip()
        if state == "FAIL":
            return f"- **{name}：{reading}** ← 这条没过"
        return _bullet(f"{name}：{reading}")
    m = _RULE_LINE.match(line)
    if m:
        return _bullet(f"**{m.group(1)}** {m.group(2).strip()}")
    kv = _kv_parts(line)
    if kv:
        return _bullet(f"**{kv[0]}**：{kv[1]}")
    return None


def _is_strong(line: str) -> bool:
    return bool(_PASSFAIL.match(line) or _RULE_LINE.match(line))


def _format_run(run: List[str]) -> List[str]:
    """一个"纯文本块"（相邻、非空、非 markdown 结构行）→ 段落 + 列表项。

    结构信号（PASS/FAIL、R#，或出现 `标签：值`）决定是否成条：有信号才成条，否则整块当普通段落
    拆行。**无论哪种，每行都落成独立块**（列表项相邻仍是一张列表，其余行之间空行分隔），
    这样 markdown 渲染器就不会把本来分开的源行并成一整段 —— 这正是 #362 的症状。
    """
    if len(run) <= 1:
        return list(run)
    convert = any(_is_strong(line) or _kv_parts(line) is not None for line in run)
    out: List[str] = []
    prev_item = False
    for line in run:
        item = _format_item(line) if convert else None
        if item is not None:
            if out and not prev_item:
                out.append("")
            out.append(item)
            prev_item = True
        else:
            if out:
                out.append("")
            out.append(line)
            prev_item = False
    return out


def _protected_spans(line: str) -> List[Tuple[int, int]]:
    """行内不可断开的区间：行内代码 / 加粗 / URL / 成对引号括号。断点落进这些区间即作废。"""
    spans: List[Tuple[int, int]] = []
    for pat in (_INLINE_CODE, _INLINE_BOLD, _INLINE_URL):
        for m in pat.finditer(line):
            spans.append((m.start(), m.end()))
    for open_c, close_c in _QUOTE_PAIRS:
        if open_c == close_c:  # 直引号：按出现次序两两配对
            idxs = [i for i, ch in enumerate(line) if ch == open_c]
            for a, b in zip(idxs[0::2], idxs[1::2]):
                spans.append((a, b + 1))
        else:
            stack: List[int] = []
            for idx, ch in enumerate(line):
                if ch == open_c:
                    stack.append(idx)
                elif ch == close_c and stack:
                    spans.append((stack.pop(), idx + 1))
    return spans


def _in_spans(pos: int, spans: List[Tuple[int, int]]) -> bool:
    return any(s <= pos < e for s, e in spans)


def _strictly_in_spans(pos: int, spans: List[Tuple[int, int]]) -> bool:
    """只在区间**内部**才算；断点正落在区间起点（如粘连标题后的 `**`）是允许的。"""
    return any(s < pos < e for s, e in spans)


def _preceded_ok(line: str, pos: int) -> bool:
    """断点前一字允许是行首/空白/句读/收尾符号；挡掉 `v1.2`、`abc1.` 这类误判。"""
    if pos <= 0:
        return True
    ch = line[pos - 1]
    return not (ch.isalnum() or ch == "_")


def _numbering_points(line: str, spans: List[Tuple[int, int]]) -> List[int]:
    """行内连续编号项（`1./2./3.` 等）的断点（落在编号 token 之前）；非连续不算。"""
    cands: List[Tuple[int, int]] = []
    for m in _INLINE_NUM.finditer(line):
        if _in_spans(m.start(), spans) or not _preceded_ok(line, m.start()):
            continue
        if m.end() < len(line) and line[m.end()].isdigit():
            continue  # `1.5` 这种小数，不是编号项
        cands.append((m.start(), int(m.group(1))))
    points: List[int] = []
    run: List[Tuple[int, int]] = []
    for item in cands:
        if run and item[1] != run[-1][1] + 1:  # 编号不连续 → 收束当前串
            if len(run) >= 2:
                points.extend(p for p, _ in run)
            run = []
        run.append(item)
    if len(run) >= 2:
        points.extend(p for p, _ in run)
    return sorted(set(points))


def _kv_points(line: str, spans: List[Tuple[int, int]]) -> List[int]:
    """行内多个 `标签：值` 片段的断点（落在标签之前）；少于 2 个不算。"""
    mats = [m for m in _INLINE_KV.finditer(line)
            if not _in_spans(m.start(1), spans) and _preceded_ok(line, m.start(1))]
    if len(mats) < 2:
        return []
    return sorted({m.start(1) for m in mats})


def _heading_glue_points(line: str, spans: List[Tuple[int, int]]) -> List[int]:
    """「标题粘连正文」的断点（`## 标题**加粗**正文` → 在正文的 `**` 之前断）。

    M-445 病灶二：真实消息里 `## 验收清单 · … / 415**版本标识**：…` 这种标题后面直接粘着
    正文（无换行），旧口径把整行当 `_HEADING` 原样放行。断点取标题标记之后、**紧贴前一
    个非空白字**的第一个 `**` —— 只此一处，绝不因为行内别处有加粗就乱断。
    """
    m = _HEADING_GLUED.match(line)
    if not m:
        return []
    i = line.find("**", m.end())
    while i != -1:
        if i > 0 and not line[i - 1].isspace() and not _strictly_in_spans(i, spans):
            return [i]
        i = line.find("**", i + 2)
    return []


def _is_kv_list(line: str) -> bool:
    """整行是否像一串 `标签：值`（无句末标点）。只有这种行才走 KV 拆条 + 加粗。

    M-445 病灶：英文长句里满是 `lesson:` / `Includes:` 冒号，旧口径会当成标签对，
    拆出来的散文片段被 `_format_run` 加粗成 `- **lesson**：…`，就把"只插换行"改坏了。
    """
    for i, ch in enumerate(line):
        if ch in "。！？；!?;":
            return False
        if ch == "." and i > 0 and not line[i - 1].isdigit() \
                and (i + 1 >= len(line) or line[i + 1].isspace()):
            return False
    return True


def _punct_run_points(line: str, spans: List[Tuple[int, int]]) -> List[int]:
    """连续句末标点（`……`/`！！`/`？？`/`？！`/`。。。` 等）的断点：只在**整个 run 之后**断。

    M-479 根因：`_BREAK_PUNCT` 原先被**逐字符**当断点，任何连续标点串都会被从中间劈开
    （`……` → `…` + `…` 各占一行）。连续同类/混排标点在语义上是一个**序列**（中文省略号
    `……` 本身就是两个 U+2026），必须整体处理，只在 run 之后断。M-473 只给破折号做了
    `_DASH_RUN`，此处把同族的其余句末标点一次补齐（不是一处一补丁）。
    """
    pts: List[int] = []
    n = len(line)
    i = 0
    while i < n:
        if line[i] in _BREAK_PUNCT and not _in_spans(i, spans):
            j = i
            while j < n and line[j] in _BREAK_PUNCT and not _in_spans(j, spans):
                j += 1
            if j < n:  # run 落在行尾时换行点即行尾，`_split_long_line` 本就过滤 len(line)，无需记
                pts.append(j)
            i = j
        else:
            i += 1
    return pts


def _sentence_points(line: str, spans: List[Tuple[int, int]]) -> List[int]:
    """长行按句末标点断句（断点在标点之后）。

    中英文句末标点（`。！？…`）都认；**M-473 起不再认分号** `；`/`;`、**M-491 起不再认全角冒号** `：`
    （都是分句/引导标点，断在它之后读起来更乱，见 owner 实测：`对应关系说清楚：` 被单甩成一行）。
    英文 `.` 只认真正的句末（后面是空白/句首大写/CJK，且前面不是
    数字），挡掉 `0.7.98`、`SKILL.md`、`it.Now` 之外的误判。**M-479 起连续标点当一个 run**（见
    `_punct_run_points`），只在 run 之后断，绝不在 run 中间劈开。
    """
    pts: List[int] = []
    for i, ch in enumerate(line):
        if i + 1 >= len(line):
            break
        if _in_spans(i, spans):
            continue
        if ch == ".":
            if line[i - 1].isdigit():
                continue
            nxt = line[i + 1]
            if not (nxt.isspace() or nxt.isupper() or ord(nxt) > 127):
                continue
            pts.append(i + 1)
    pts.extend(_punct_run_points(line, spans))
    return sorted(set(pts))


def _hard_spans(line: str) -> List[Tuple[int, int]]:
    """M-447 硬保护片段：行内代码 / 加粗 / URL。

    这些区间内**绝不**断行（完成定义 #2：代码/链接/URL 内部不许断）。与之相对，`_protected_spans`
    还把成对引号/括号整段保护起来（用于 `_sentence_points` 不把引文里的标点当断点）；M-447 的
    `_dash_paren_points` 只认硬保护，故括号**内部**的子句仍可在破折号处拆开。
    """
    spans: List[Tuple[int, int]] = []
    for pat in (_INLINE_CODE, _INLINE_BOLD, _INLINE_URL):
        for m in pat.finditer(line):
            spans.append((m.start(), m.end()))
    return spans


def _paired_closers(line: str, open_c: str, close_c: str) -> List[int]:
    """成对括号收尾字符（`)` / `）`）的索引，只取真正配对的那些。"""
    out: List[int] = []
    stack: List[int] = []
    for idx, ch in enumerate(line):
        if ch == open_c:
            stack.append(idx)
        elif ch == close_c and stack:
            out.append(idx)
            stack.pop()
    return out


def _dash_paren_points(line: str) -> List[int]:
    """M-447 扩展断点（长跑句兜底，只在长行时并入句末断点集合）。

    依据（owner 2026-11-26 口径）：只认 `。！？` 这类句末标点时，用 `；`/`;`/`：`/`—`/`–`/`|`
    连接的长跑句没有可断点。这里补三类：
      · `—`(U+2014)/`–`(U+2013)：破折号 / 连接号，断在其**后**（"两侧"取其后的等价断点）；
        **M-473 收紧**：只把**作为分隔符**的破折号当断点（序列左右至少一侧是空白，即 ` — ` 那种
        连接号）；连续破折号（`——` 即中文破折号）是**一个序列**，只在序列之后断，绝不在序列中间
        插换行；紧贴文字两侧都不是空白的 `——` 按行内标点处理，不断（旧口径对每个 `—` 都断 →
        `设备没锁—\\n—\\n宿主机…`，owner 实测投递结果）；
      · `…`(U+2026)：句末停顿 —— **M-479 起移交 `_sentence_points`/`_punct_run_points`** 按 run
        整体处理（原先这里逐字符补 `…` 断点，会把 `……` 从中间劈开，与 `_sentence_points` 同族病灶）；
      · 紧跟成对 `)` / `）` **之后**：括号子句整体受 `_protected_spans` 保护，故只在收尾括号后断。
    M-473 起 `；`/`;` 是分句标点，**不再**当断点（`_sentence_points` 口径同步收紧）。
    硬保护（行内代码 / 加粗 / URL）内部不断；括号内部允许在破折号处断。**只插换行，不改一字**。
    """
    hard = _hard_spans(line)
    pts: List[int] = []
    for m in _DASH_RUN.finditer(line):
        a, b = m.start(), m.end()
        if _in_spans(a, hard):
            continue
        # M-473：破折号只有作为**分隔符**时才断 —— 即序列左右至少一侧是空白（` — ` 这种连接号）。
        # 连续破折号（`——` 即中文破折号）视为**一个序列**，只在序列**之后**断，绝不在序列中间
        # 插换行；紧贴文字的 `——`（两侧都不是空白）按行内标点处理，不断
        # （旧口径对每个 `—` 都断 → `设备没锁—\n—\n宿主机…`，owner 实测）。
        left_space = a > 0 and line[a - 1].isspace()
        right_space = b < len(line) and line[b].isspace()
        if left_space or right_space:
            pts.append(b)
    for i in _paired_closers(line, "(", ")") + _paired_closers(line, "（", "）"):
        if i + 1 < len(line) and not _in_spans(i, hard):
            pts.append(i + 1)
    return sorted(set(pts))


def _hard_wrap_points(line: str, spans: List[Tuple[int, int]], lo: int, hi: int,
                      limit: int) -> List[int]:
    """兜底硬换行断点：无句末标点的长跑句（英文逗号/空格连接）也能压到 `limit` 以内。

    M-445 复派实测（2026-11-28，线上库 seq=116360）：一条 node→owner 的英文日志单行 512 字，
    只有逗号与连字符，`_sentence_points`（无 `。！？`/句末 `.`）与 `_dash_paren_points`
    （无 `—`/`…`、收尾 `)` 恰在行尾）都取不到断点 → `changed=False`，owner 读到一整面墙。
    这里补最低优先级的一类：在逗号（`,`/`，`）**之后**断，其次在空白**之后**断；**不**在保护
    片段（行内代码 / 加粗 / URL / 成对引号括号）内部断。只在某一段 > limit 时才用（前面的
    高优先级断点先切），故不会把 owner 说的"不该断的地方"（短行、有句末点）乱断。
    **只插换行，不改一字**。
    """
    cuts: List[int] = []
    start = lo
    while hi - start > limit:
        end = min(start + limit, hi)
        cut = -1
        i = end - 1
        while i > start:  # 优先：窗口内最后一个逗号之后
            if line[i] in "，," and not _in_spans(i, spans):
                cut = i + 1
                if cut < hi and line[cut] in " \t":  # 吃掉逗号后的一个空格，段以词开头
                    cut += 1
                break
            i -= 1
        if cut == -1:  # 其次：窗口内最后一个空白之后
            i = end - 1
            while i > start:
                if line[i] in " \t" and not _in_spans(i, spans):
                    cut = i + 1
                    break
                i -= 1
        if cut == -1:
            # M-479 最后兜底：窗口内既无逗号也无空白（纯中文 / 只有连字符的长行，整行一个断点都没有）
            # → 在窗口末尾硬切。两条铁律：不许切进保护片段（行内代码/URL）内部；不许切进连续标点 run
            # 的中间（run 整体，见 `_punct_run_points`）。故窗口末尾若落在其中，退到其起点；退无可退
            # （保护片段贴着窗口起点）则保持窗口末尾，至少保证每轮向前推进、不死循环。
            cut = end
            for s, e in spans:
                if s < cut < e:
                    cut = s
                    break
            if 0 < cut < len(line) and line[cut - 1] in _BREAK_PUNCT \
                    and line[cut] in _BREAK_PUNCT:
                k = cut
                while k > start and line[k - 1] in _BREAK_PUNCT:
                    k -= 1
                cut = k
            if cut <= start:
                cut = end
        cuts.append(cut)
        start = cut
    return cuts


def _clingy_shift(line: str, pos: int) -> int:
    """M-491 行首避头点：断点 `pos` 若使下一行以标点（`_CLINGY_PUNCT`）开头，就把断点后移越过整段
    标点串 —— 标点留在上一行行尾（中文排版「避头点」）。越过行尾则返回 `len(line)`，由调用方过滤。
    """
    n = len(line)
    while pos < n and line[pos] in _CLINGY_PUNCT:
        pos += 1
    return pos


def _sanitize_points(line: str, points: List[int]) -> List[int]:
    """把断点集合里所有会造出行首避头点的位置后移（并去重、去掉行首/行尾点）。

    这是**整族收口**：无论断点来自句末标点、破折号/括号、还是兜底硬换行，只要它让下一行以标点
    开头就修正 —— 不是给某一处打补丁（M-491：断点落在「）」之后，紧跟的「，」被甩到行首）。
    """
    n = len(line)
    out = set()
    for p in points:
        if not (0 < p < n):
            continue
        p = _clingy_shift(line, p)
        if 0 < p < n:
            out.add(p)
    return sorted(out)


def _split_long_line(line: str) -> List[str]:
    """长单行 → 多行（确定性、禁 LLM；**只在断点插入换行，不改、不删、不重排任何字**）。

    阈值以下 / 无可断点 / 断点全在保护区间内 → 原样返回 `[line]`。断点优先级：
    标题粘连 > 连续编号项 > 整行 `标签：值` > 句末标点（含 M-447 扩展断点：`—`/`–`/`…` 与紧跟
    成对 `)`/`）` 之后）> **M-445 兜底硬换行**（逗号/空白，仅在前面所有策略之后某段仍
    > `MAX_READABLE_CHARS` 时启用，保证"人读得动"）。只插入换行的性质由判据钉住：去掉全部
    换行后与原文逐字节相等。
    """
    # M-590 快通道：这一行里没有任何"断点/保护片段生成器可能命中的字符"时，下面那一整串扫描
    # （`_protected_spans` + 各 `*_points`，约 20 遍整行）必然空手而归 —— 直接跳过，只留末尾硬换行
    # 兜底。输出逐字节相同（`message_format_test` 钉住）；大帧不再堵死节点摄入 event loop。
    if _SPLITTABLE.search(line) is None:
        spans: List[Tuple[int, int]] = []
        points: List[int] = []
    else:
        spans = _protected_spans(line)
        # 标题粘连是**结构**缺陷，与行长无关：`## 标题**正文**` 即便只有几十字也要拆（线上覆盖率
        # 的 glued 口径不设长度门槛）。所以先判粘连，再判行长。
        points = _heading_glue_points(line, spans)
        if not points and len(line) >= LONG_LINE_CHARS:
            points = (_numbering_points(line, spans)
                      or (_kv_points(line, spans) if _is_kv_list(line) else [])
                      or sorted(set(_sentence_points(line, spans)) | set(_dash_paren_points(line))))
    # M-491：所有断点先过一遍「行首避头点」修正——断点后若紧跟标点串，后移越过它（标点留在行尾）。
    base = _sanitize_points(line, points or [])
    bounds = [0] + base + [len(line)]
    # M-445 兜底：主断点切完后仍有 > MAX_READABLE_CHARS 的段（或整行本就无主断点却超长）→ 硬换行。
    extra: List[int] = []
    for a, b in zip(bounds, bounds[1:]):
        if b - a > MAX_READABLE_CHARS:
            extra.extend(_hard_wrap_points(line, spans, a, b, MAX_READABLE_CHARS))
    if not bounds[1:-1] and not extra:
        return [line]
    if extra:
        bounds = [0] + _sanitize_points(line, list(base) + list(extra)) + [len(line)]
    pieces = [line[bounds[j]:bounds[j + 1]] for j in range(len(bounds) - 1)]
    pieces = [p for p in pieces if p]
    return pieces if len(pieces) > 1 else [line]


def _is_table_start(lines: List[str], i: int) -> bool:
    return (
        i + 1 < len(lines)
        and lines[i].strip().startswith("|")
        and "|" in lines[i + 1]
        and _TABLE_DIVIDER.match(lines[i + 1]) is not None
    )


def _normalized_lines(text: str) -> List[str]:
    """按块走一遍：围栏/表格原样搬，markdown 结构行原样搬，纯文本块交给 _format_run。"""
    lines = text.split("\n")
    out: List[str] = []
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        if _FENCE.match(line):
            out.append(line)
            i += 1
            while i < n:  # 直到收尾围栏（含），缺失则到末尾
                out.append(lines[i])
                if _FENCE.match(lines[i]):
                    i += 1
                    break
                i += 1
            continue
        if _is_table_start(lines, i):
            out.append(lines[i])  # 表头
            out.append(lines[i + 1])  # 分隔行
            i += 2
            while i < n and lines[i].strip().startswith("|"):
                out.append(lines[i])
                i += 1
            continue
        if not line.strip():
            out.append(line)
            i += 1
            continue
        # M-445：块结构行（标题/列表/编号/引用…）里的超长行也要拆 —— 真实消息的病灶正是
        # `- **…** Anchored …`、`## 标题**正文**`、`1. **…**lesson: …` 这些**结构行内**的长行。
        # 拆出的片段当新行走一遍块逻辑（与纯文本块同一路径），保证幂等。
        if _is_block_markdown(line):
            pieces = _split_long_line(line)
            if len(pieces) > 1:
                lines[i:i + 1] = pieces
                n = len(lines)
                continue
            out.append(line)
            i += 1
            continue
        start = i
        while i < n and lines[i].strip() and not _is_block_markdown(lines[i]) \
                and not _is_table_start(lines, i):
            i += 1
        run = lines[start:i]
        pieces: List[str] = []
        for ln in run:
            pieces.extend(_split_long_line(ln))
        if pieces != run:  # 有长单行被拆 → 拆出的行（编号项等）当新行重新走一遍块逻辑
            lines[start:i] = pieces
            n = len(lines)
            i = start
            continue
        out.extend(_format_run(run))
    return out


def _plain_run_exists(text: str) -> bool:
    """是否还有不合规的纯文本块：≥2 行会被并成一行；或单行超阈值且行内可拆（M-444）。"""
    if not text:
        return False
    lines = text.split("\n")
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        if _FENCE.match(line):
            i += 1
            while i < n:
                if _FENCE.match(lines[i]):
                    i += 1
                    break
                i += 1
            continue
        if _is_table_start(lines, i):
            i += 2
            while i < n and lines[i].strip().startswith("|"):
                i += 1
            continue
        if not line.strip() or _is_block_markdown(line):
            i += 1
            continue
        start = i
        while i < n and lines[i].strip() and not _is_block_markdown(lines[i]) \
                and not _is_table_start(lines, i):
            i += 1
        run = lines[start:i]
        if len(run) >= 2:
            return True
        if run and _split_long_line(run[0]) != [run[0]]:
            return True
    return False


def is_compliant(text: str) -> bool:
    """出站合规 = "按人读得动"：没有会被并成一行的多行块，也没有超阈值仍是一坨的长单行（M-444）。

    不再是"含 markdown 标记即合规"—— 一条 300+ 字、`1./2./3.` 挤在一起的长单行不放行。
    """
    return not _plain_run_exists(text)


def normalize(text: Optional[str]) -> NormResult:
    """网关出站唯一入口：一条 node → app 文本 → 规范化后的文本 + 读数。

    幂等：`normalize(normalize(x).text).text == normalize(x).text`，且已合规文本逐字节不变。
    永不抛异常、永不丢文本。
    """
    raw = "" if text is None else str(text)
    if not raw:
        return NormResult("", False, True, "")
    # 统一换行，再决定是否需要动它。
    canonical = raw.replace("\r\n", "\n").replace("\r", "\n")
    had_trailing = canonical.endswith("\n")
    body = canonical[:-1] if had_trailing else canonical
    if not enabled():
        return NormResult(raw, False, is_compliant(canonical), "")
    formatted = "\n".join(_normalized_lines(body))
    if had_trailing:
        formatted += "\n"
    compliant = is_compliant(formatted)
    reason = "" if compliant else "规范化后仍有会被并成一行的多行纯文本块"
    return NormResult(formatted, formatted != raw, compliant, reason)


class NormalizeStats:
    """24h 出站格式化读数（diagnostics / gov 汇报用）。内存态，重启即清零。"""

    def __init__(self, window_seconds: float = 86400.0,
                 clock: Callable[[], float] = time.time) -> None:
        self.window_seconds = float(window_seconds)
        self._clock = clock
        self._events: List[Tuple[float, bool, bool]] = []

    def note(self, result: NormResult) -> None:
        self._events.append((self._clock(), bool(result.changed), bool(result.compliant)))
        self._prune()

    def _prune(self) -> None:
        cutoff = self._clock() - self.window_seconds
        while self._events and self._events[0][0] < cutoff:
            self._events.pop(0)

    def snapshot(self, hours: float = 24.0) -> Dict[str, object]:
        window = min(float(hours) * 3600.0, self.window_seconds)
        cutoff = self._clock() - window
        recent = [e for e in self._events if e[0] >= cutoff]
        return {
            "normalized": sum(1 for _, changed, _ in recent if changed),
            "failed": sum(1 for _, _, ok in recent if not ok),
            "checked": len(recent),
            "window_hours": hours,
        }
