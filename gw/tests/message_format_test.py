"""网关出站统一格式化判据（M-440 / 账本 #362）。

Run: .venv/bin/python gw/tests/message_format_test.py

判据不是"没崩"，是四类夹具的**实测输出**：
  ① 纯文本多行（`标签：值` / `PASS|FAIL` / 混合段落三种形状）→ 出站后合规；
  ② 已合规 markdown 逐字节不变（幂等）；
  ③ 代码围栏 / 行内代码 / 表格 / URL → 这些片段逐字节不变；
  ④ 两端同一条消息渲染口径一致（用网关自己的块树 + 分享页渲染器当两端共同基准）；
  ⑤ 不通过也要可见：修前未通过 M>0、修后 M=0（读数）。
"""

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "gw"))

from hermeslink_gateway import message_format as mf  # noqa: E402
from hermeslink_gateway import markdown as md  # noqa: E402
from hermeslink_gateway import markdown_blocks as mb  # noqa: E402

APP_PY = ROOT / "gw/hermeslink_gateway/app.py"

FAILS = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(f"{'PASS' if cond else 'FAIL'}  {name}{(' — ' + detail) if detail else ''}")
    if not cond:
        FAILS.append(name)


# ---- 夹具（三种纯文本形状 + 已合规 markdown + 保护片段） -------------------------------

PLAIN_KV = "自省报告\n状态：完成\n本次检查了 3 个文件"
PLAIN_PASSFAIL = "PASS smoke — 3/3\nFAIL link — timeout 5s"
PLAIN_MIXED = "R1 检查了 A\nR2 检查了 B\n结论：可以发版"
PLAINS = [PLAIN_KV, PLAIN_PASSFAIL, PLAIN_MIXED]

COMPLIANT = (
    "# 报告\n\n"
    "- 一\n- 二\n\n"
    "| 指标 | 值 |\n| --- | --- |\n| 企业 | 142 |\n\n"
    "> 引用\n\n"
    "```py\nprint(1)\n```"
)

PROTECTED = (
    "正文第一行\n"
    "正文第二行\n"
    "```bash\nPASS fake — not real\n标签：别动\n```\n"
    "| a | b |\n| --- | --- |\n| 1 | 2 |\n"
    "行内 `code：inside` 保持\n"
    "见 https://example.com/a_b?x=1&y=2 结束\n"
)

# ---- M-444 反例：长单行正文（owner 2026-11-25 贴的 syslog profile 消息，逐字） -------------
# 病灶：单行 300+ 字、`1./2./3.` 挤在一起、有加粗/反引号 → 旧口径判「含标记即合规」原样放行。
LONG_LINE_SAMPLE = (
    "💾 Internal run log\n"
    "\n"
    "Skill 库更新完成，全部落在 `hgm-daily-pov`（本次会话加载并主导的 skill）：**SKILL.md 修正（3 处 patch）**"
    "1. **去重 + 清理病句**：「faststart remux」在早前误 patch 中重复了 3 份、「三模脸漂」2 份、"
    "「动作 mod 存在性」2 份、「previz RefMod」带残句「。：」——合并为各 1 份。"
    "2. **新增规则：previz 相机双闸门**——低角度取景必须验「腾空最高点头部不出框」。"
    "3. **新增「说人话」条款**：向用户解释因果/给选项时用日常语言 + 可点选项。"
)
# 应收形态：只在编号项前断行，一字不改。
LONG_LINE_EXPECTED = (
    "💾 Internal run log\n"
    "\n"
    "Skill 库更新完成，全部落在 `hgm-daily-pov`（本次会话加载并主导的 skill）：**SKILL.md 修正（3 处 patch）**\n"
    "1. **去重 + 清理病句**：「faststart remux」在早前误 patch 中重复了 3 份、「三模脸漂」2 份、「动作 mod 存在性」2 份、「previz RefMod」带残句「。：」——合并为各 1 份。\n"
    "2. **新增规则：previz 相机双闸门**——低角度取景必须验「腾空最高点头部不出框」。\n"
    "3. **新增「说人话」条款**：向用户解释因果/给选项时用日常语言 + 可点选项。"
)
# 形态二：行内多个 `标签：值`（>阈值）→ 拆成列表项。
LONG_LINE_KV = (
    "节点：m1 状态：在线 版本：0.7.96 延迟：66ms 负载：0.12 磁盘：41% 内存：58% "
    "上次心跳：2026-11-25T10:00:00Z 队列：0 会话数：3 未读：12 最近错误：none "
    "备注：把这一行推到阈值以上以便验证拆条"
)
# 形态三：无结构长行、多句以句末标点分隔（>阈值）→ 断句成段。
LONG_LINE_SENTENCES = (
    "今天做完了三件事，件件都落在网关出站这一处收口。第一件是把网关的格式化补齐，覆盖所有 node 到 app 的文本，"
    "包括这种一整行不换行的长正文。第二件是补了判据夹具，让这条原文先红后绿钉死。"
    "第三件是回归了两端渲染，确保编号项与段落都读得动。"
)
# 保护片段：行内代码里的 `。` 不得触发断句（>阈值，且确实会被断成多句）。
LONG_LINE_PROTECTED = (
    "第一句说明这次把网关出站的格式化工作做完了，并且所有 node 到 app 的文本都落在这一处收口。"
    "第二句是命令 `echo 1。2。3` 必须原样执行、不可被拆开、里面的句号也不是断句的地方，"
    "反引号里的内容一个字都不许动。第三句是收尾，确认代码片段逐字节不变、URL 也照旧。"
)
# M-444 完成定义 #1：编号项要认全角/半角写法（`（1）`/`(1)`/`1）`/`1、`），不止 `1.`。
# 每段尾接同一段垫长句保证越过阈值（实测 125–128 字），一字不改地拆行。
_NUM_FORM_PAD = (
    "这次会话把网关出站的统一格式化补齐，覆盖所有 node 到 app 的文本，"
    "包含这种一整行不换行的长正文，逐字节不改动任何字句。"
)
LONG_LINE_NUMBER_FORMS = {
    "full_paren": "本次生效三处（1）去重清理：把重复段落各留一份。（2）新增规则：低角度取景必须验腾空最高点。"
                  "（3）说人话：用日常语言加可点选项。" + _NUM_FORM_PAD,
    "half_paren": "本次生效三处(1)去重清理：把重复段落各留一份。(2)新增规则：低角度取景必须验腾空最高点。"
                  "(3)说人话：用日常语言加可点选项。" + _NUM_FORM_PAD,
    "right_paren": "本次生效三处1）去重清理：把重复段落各留一份。2）新增规则：低角度取景必须验腾空最高点。"
                   "3）说人话：用日常语言加可点选项。" + _NUM_FORM_PAD,
    "ideographic": "本次生效三处1、去重清理：把重复段落各留一份。2、新增规则：低角度取景必须验腾空最高点。"
                   "3、说人话：用日常语言加可点选项。" + _NUM_FORM_PAD,
}


def main() -> int:
    print("[0] 先红后绿：纯文本多行修前不合规、修后合规")
    for t in PLAINS:
        check(f"修前不合规（红）：{t.splitlines()[0][:10]}", not mf.is_compliant(t))
    for t in PLAINS:
        check(f"修后合规（绿）：{t.splitlines()[0][:10]}", mf.is_compliant(mf.normalize(t).text))

    print("[1] ① 三种纯文本形状 → 出站后合规（列表项 / 段落）")
    out_kv = mf.normalize(PLAIN_KV).text
    check("`标签：值` 成列表项", "- **状态**：完成" in out_kv, out_kv)
    check("多行各自成块（不并成一行）", out_kv.count("\n") >= 3, repr(out_kv))
    out_pf = mf.normalize(PLAIN_PASSFAIL).text
    check("PASS 成列表项", "- smoke：3/3" in out_pf, out_pf)
    check("FAIL 点名「这条没过」", "← 这条没过" in out_pf and "**link：timeout 5s**" in out_pf, out_pf)
    out_mx = mf.normalize(PLAIN_MIXED).text
    check("R# 成列表项", "- **R1** 检查了 A" in out_mx, out_mx)
    check("混合里的 `标签：值` 也成条", "- **结论**：可以发版" in out_mx, out_mx)

    print("[2] ② 已合规 markdown 逐字节不变（幂等）")
    r = mf.normalize(COMPLIANT)
    check("已合规文本逐字节不变", r.text == COMPLIANT and r.changed is False, repr(r.text[:40]))
    for t in PLAINS + [COMPLIANT, PROTECTED]:
        once = mf.normalize(t).text
        twice = mf.normalize(once).text
        check(f"幂等：{t.splitlines()[0][:10]}", once == twice and not mf.normalize(once).changed)

    print("[3] ③ 保护片段逐字节不变（代码围栏 / 表格 / 行内代码 / URL）")
    out_prot = mf.normalize(PROTECTED).text
    fence_body = "```bash\nPASS fake — not real\n标签：别动\n```"
    check("代码围栏整段逐字节不变", fence_body in out_prot, out_prot)
    check("围栏内 PASS 未被成条", "- **fake" not in out_prot and "← 这条没过" not in out_prot, out_prot)
    table = "| a | b |\n| --- | --- |\n| 1 | 2 |"
    check("表格逐字节不变", table in out_prot, out_prot)
    check("行内代码逐字节不变", "`code：inside`" in out_prot, out_prot)
    check("URL 逐字节不变", "https://example.com/a_b?x=1&y=2" in out_prot, out_prot)

    print("[4] ④ 两端同一条消息渲染口径一致（块树 + 分享页渲染器读同一份文本）")
    norm = mf.normalize(PLAIN_PASSFAIL).text
    blocks = mb.parse(norm)
    bullet = next((b for b in blocks if b["type"] == "bullet"), None)
    check("块树里是 bullet 块（不是并成一个 paragraph）", bullet is not None,
          str([b["type"] for b in blocks]))
    check("bullet 块含两条", bullet is not None and len(bullet["items"]) == 2,
          str(bullet))
    html = md.render(norm)
    check("分享页渲染出两张列表项", html.count("<li>") == 2, html)
    # 修前的原文落成一个 paragraph：证明"修"确实改变了渲染读数。
    pre = mb.parse(PLAIN_PASSFAIL)
    check("修前原文落成一个 paragraph（症状）",
          [b["type"] for b in pre] == ["paragraph"], str([b["type"] for b in pre]))

    print("[5] ⑤ 不通过也要可见：修前 M>0、修后 M=0")
    before = mf.NormalizeStats()
    for t in PLAINS:  # 修前：出站就是原文，没有 normalizer
        before.note(mf.NormResult(text=t, changed=False, compliant=mf.is_compliant(t)))
    snap_before = before.snapshot(24)
    check("修前 未通过 M>0", snap_before["failed"] > 0, str(snap_before))
    after = mf.NormalizeStats()
    for t in PLAINS:
        after.note(mf.normalize(t))
    snap_after = after.snapshot(24)
    check("修后 规范化 N>0", snap_after["normalized"] > 0, str(snap_after))
    check("修后 未通过 M=0", snap_after["failed"] == 0, str(snap_after))

    print("[6] 边界：空文本 / 单行 / 关闭开关")
    check("空串不变、合规", mf.normalize("").text == "" and mf.normalize("").compliant)
    check("单行不改", mf.normalize("只有一行").text == "只有一行")
    check("单行合规", mf.is_compliant("只有一行"))
    check("尾随换行保留", mf.normalize("# h\n").text == "# h\n")
    import os as _os
    _os.environ["HERMESLINK_MESSAGE_FORMAT"] = "off"
    try:
        off = mf.normalize(PLAIN_MIXED)
        check("开关关闭时原文透传", off.text == PLAIN_MIXED and off.changed is False, repr(off.text))
    finally:
        _os.environ.pop("HERMESLINK_MESSAGE_FORMAT", None)

    print("[7] 接线：normalizer 落在网关出站一处，且未通过会回帧")
    src = APP_PY.read_text()
    check("app.py 调用 message_format.normalize", "message_format.normalize" in src)
    check("出站唯一入口 _normalize_outbound_text", "_normalize_outbound_text" in src)
    check("op=message 用了 fmt = self._normalize_outbound_text",
          "fmt = self._normalize_outbound_text(frame)" in src)
    check("未通过回帧 format.warn", '"op": "format.warn"' in src)
    check("diagnostics 暴露 24h 读数", "message_format_stats.snapshot(24)" in src)

    print("[8] M-444 长单行正文也必须拆（编号项 / 标签 / 断句；保护片段不破）")
    check("阈值钉住 120", getattr(mf, "LONG_LINE_CHARS", None) == 120,
          str(getattr(mf, "LONG_LINE_CHARS", None)))
    check("长单行修前不合规（红）", not mf.is_compliant(LONG_LINE_SAMPLE))
    longr = mf.normalize(LONG_LINE_SAMPLE)
    check("长单行 changed=True", longr.changed is True)
    check("规范化 == 应收形态（逐字节）", longr.text == LONG_LINE_EXPECTED, repr(longr.text))
    check("规范化后合规", longr.compliant is True, longr.reason)
    check("正文不再是单行（≥4 行）", longr.text.count("\n") >= 3, str(longr.text.count("\n")))
    longr2 = mf.normalize(longr.text)
    check("长单行幂等：第二次逐字节相同且 changed=False",
          longr2.text == longr.text and longr2.changed is False)
    html_long = md.render(longr.text)
    check("渲染出一个 <ol>、3 个 <li>（不是一坨）",
          html_long.count("<li>") == 3 and html_long.count("<ol>") == 1, html_long)
    pre_long = md.render(LONG_LINE_SAMPLE)
    check("修前原文没有编号项（症状：<li>×0）", pre_long.count("<li>") == 0, str(pre_long.count("<li>")))
    kvr = mf.normalize(LONG_LINE_KV)
    check("行内多个 `标签：值` 成条（- **节点**：m1）", "- **节点**：m1" in kvr.text, kvr.text)
    check("标签行不再是一坨（≥3 行）", kvr.text.count("\n") >= 3, str(kvr.text.count("\n")))
    sentr = mf.normalize(LONG_LINE_SENTENCES)
    check("长行按句末标点断句（≥3 行）", sentr.text.count("\n") >= 3, repr(sentr.text))
    check("断句不改字：每句都在",
          all(s in sentr.text for s in ("第一件是", "第二件是", "第三件是")), sentr.text)
    protr = mf.normalize(LONG_LINE_PROTECTED)
    check("长行里行内代码逐字节不变", "`echo 1。2。3`" in protr.text, protr.text)
    check("代码里的 `。` 未被断行", protr.text.count("`echo 1。2。3`") == 1
          and "`echo 1。2。3`\n" not in protr.text, protr.text)
    check("长单行幂等：KV / 断句 / 保护",
          all(mf.normalize(mf.normalize(t).text).text == mf.normalize(t).text
              and not mf.normalize(mf.normalize(t).text).changed
              for t in (LONG_LINE_KV, LONG_LINE_SENTENCES, LONG_LINE_PROTECTED)))
    for tag, t in LONG_LINE_NUMBER_FORMS.items():
        check(f"编号写法 {tag} 超阈值（>120）", len(t) > mf.LONG_LINE_CHARS, str(len(t)))
        rr = mf.normalize(t)
        check(f"编号写法 {tag} 被拆（changed=True，≥2 行）",
              rr.changed is True and rr.text.count("\n") >= 1, str(rr.text.count("\n")))
        check(f"编号写法 {tag} 幂等",
              mf.normalize(rr.text).text == rr.text and not mf.normalize(rr.text).changed)

    print("[9] M-445 真实样本（从夹具读，12 条）全部被格式化；只插换行可还原、幂等、保护片段不动")
    # 夹具来源：/home/user/.hermes_space/dispatch/M-445-samples.json（已复制进仓）。
    # 读不到就 FAIL 并打印路径，绝不静默跳过（否则判据绿了、真实样本照旧放行）。
    fixture = ROOT / "gw/tests/fixtures/message_format_samples.json"
    # 「标题粘连正文」两种真实写法都算：`##标题**…**`（# 后无空格）与 `## 标题**…**`（# 后有空格，
    # 与 M-445 夹具 113069 同形）。判据只看**出站后**：标题行里不能再出现紧贴非空白字的 `**`。
    FIX_GLUED = re.compile(r"(?m)^#{1,6}[^\n]*[^\s\n]\*\*")
    FIX_NUMGLUE = re.compile(r"\*\*\s*\d{1,3}\.\s[^\n]*\*\*\s*\d{1,3}\.")
    FIX_CODE = re.compile(r"`[^`\n]*`")
    FIX_FENCE = re.compile(r"^\s*(```|~~~)")

    def _masked_longest(x: str) -> int:
        """遮掉围栏/行内代码后的最长行（与线上覆盖率 message_format_coverage.py 同口径）。"""
        rows: list[str] = []
        infence = False
        for ln in x.split("\n"):
            if FIX_FENCE.match(ln):
                infence = not infence
                continue
            if infence:
                continue
            rows.append(FIX_CODE.sub("``", ln))
        return max((len(r) for r in rows), default=0)

    # 标题粘连是结构缺陷、与行长无关：`##标题**正文**`（# 后缺空格，CommonMark 不认它是标题，
    # 但线上覆盖率 glued 口径同样判粘连）也必须拆，且只插换行、一个字不改。
    _glue_nospace = "##更新内容**版本标识**：0.7.98（构建 415）"
    _gn = mf.normalize(_glue_nospace)
    check("M-445 标题粘连（# 后无空格）也拆且可还原",
          _gn.changed and _gn.text.replace("\n", "") == _glue_nospace.replace("\n", "")
          and "##更新内容\n" in _gn.text, repr(_gn.text))

    # readable 上限阈值钉死（完成定义 #1）：与线上覆盖率 message_format_coverage.py 的 --max-line 同数。
    check("M-445 readable 阈值钉住 400（200–400 区间内）",
          getattr(mf, "MAX_READABLE_CHARS", None) == 400, str(getattr(mf, "MAX_READABLE_CHARS", None)))

    if not fixture.exists():
        check(f"夹具存在（{fixture}）", False, "缺 M-445 真实样本夹具")
    else:
        samples = json.loads(fixture.read_text(encoding="utf-8"))["samples"]
        check(f"夹具条数 12（{fixture}）", len(samples) == 12, str(len(samples)))
        for s in samples:
            text = s["text"]
            tag = f'{s.get("seq")}/{str(s.get("why", "?")).strip() or "?"}'
            r = mf.normalize(text)
            check(f"{tag} changed=True", r.changed is True,
                  f"最长行 {_masked_longest(text)}→{_masked_longest(r.text)}")
            # M-447 完成定义 #1（判**输出**）：规范化后的文本，遮掉围栏/行内代码后最长行 ≤ 400。
            check(f"{tag} 输出最长行 ≤ {mf.MAX_READABLE_CHARS}",
                  _masked_longest(r.text) <= mf.MAX_READABLE_CHARS,
                  f"{_masked_longest(text)}→{_masked_longest(r.text)}")
            check(f"{tag} 去换行后与原文逐字节相等",
                  "".join(r.text.split("\n")) == "".join(text.split("\n")), repr(r.text[:40]))
            check(f"{tag} 幂等（二次逐字节相同、changed=False）",
                  mf.normalize(r.text).text == r.text and mf.normalize(r.text).changed is False)
            check(f"{tag} 规范化后合规", r.compliant is True, r.reason)
            check(f"{tag} 无「标题粘连正文」", FIX_GLUED.search(r.text) is None, repr(r.text[:60]))
            check(f"{tag} 无「**N. …**N+1. …」连写", FIX_NUMGLUE.search(r.text) is None, repr(r.text[:60]))
            check(f"{tag} 行内代码逐字节不变（顺序/内容一致）",
                  FIX_CODE.findall(text) == FIX_CODE.findall(r.text))

    print("[10] M-447 长跑句扩展断点：`—`/`–`/`…` 与紧跟成对 `)`/`）` 之后；代码/URL 内部不断")
    # 长跑句：用 `—` 连接子句、结尾带括号补充。只认句末标点时这类行没有可断点（M-447 病灶）。
    _dash = (
        "节点报告 — 第一段把网关出站的统一格式化补齐了，覆盖所有 node 到 app 的文本，"
        "并且所有消息都在网关层这一处收口处理 — 第二段说明编号项与段落都要读得动、不再是一整坨，"
        "也要保证规范化之后的文本里没有超过四百个字符的单行（括号里的补充说明刻意写得很长"
        "很长很长很长很长很长很长很长很长很长很长很长很长很长很长很长很长很长很长很长很长很长"
        "很长很长很长很长很长很长很长很长很长很长很长很长很长很长很长很长很长很长很长很长很长)"
        "这是收尾句。"
    )
    check("M-447 样本超阈值（>120）", len(_dash) > mf.LONG_LINE_CHARS, str(len(_dash)))
    _dr = mf.normalize(_dash)
    check("M-447 破折号/收尾括号处可断（≥2 行）", _dr.text.count("\n") >= 1, repr(_dr.text))
    check("M-447 输出最长行 ≤400", _masked_longest(_dr.text) <= mf.MAX_READABLE_CHARS,
          str(_masked_longest(_dr.text)))
    check("M-447 无损：去换行后逐字节相等",
          "".join(_dr.text.split("\n")) == "".join(_dash.split("\n")), repr(_dr.text[:40]))
    check("M-447 幂等（二次逐字节相同、changed=False）",
          mf.normalize(_dr.text).text == _dr.text and mf.normalize(_dr.text).changed is False)
    # 硬保护：URL 与行内代码里的 `—`/`)` 不算断点（完成定义 #2）。
    _prot = "说明 URL https://example.com/a(b)—c 与行内 `x—y(z)` 都原样保留。"
    check("M-447 硬保护：URL/行内代码内的 `—`/`)` 不断",
          mf._dash_paren_points(_prot) == [], str(mf._dash_paren_points(_prot)))
    check("M-447 URL 逐字节不变", "https://example.com/a(b)—c" in mf.normalize(_prot).text)

    print("[11] M-473 断点收紧：破折号序列（——）不在中间断、分号不再是断点")
    # owner 2026-11-27 实测投递结果：原句被断成三行（破折号中间插了换行、分号后也断）：
    #   「设备没锁— / — / 宿主机上同一时刻读到的前台就是…；」。
    # 这里用同一段文字（>120 字，触发长行拆分）钉死：`——` 保持一个序列、`；` 之后不再断。
    M473_OWNER = (
        "设备没锁——宿主机上同一时刻读到的前台就是 HermesLink 的 MainActivity；"
        "但判据一跑，它读到的还是系统状态栏那一屏。"
        "这次会话把网关出站的统一格式化补齐，覆盖所有 node 到 app 的文本，"
        "包含这种一整行不换行的长正文，逐字节不改动任何字句。"
    )
    check("M-473 样本超阈值（>120）", len(M473_OWNER) > mf.LONG_LINE_CHARS, str(len(M473_OWNER)))
    _r473 = mf.normalize(M473_OWNER)
    # 先红（旧口径）：`——` 被拆到两行 → `设备没锁—\n\n—\n\n宿主机…`；故这条在修前判红。
    check("M-473 破折号序列未被拆（`设备没锁——宿主机` 连在一起）",
          "设备没锁——宿主机" in _r473.text and "—\n—" not in _r473.text,
          repr(_r473.text))
    # 先红（旧口径）：`；` 之后插了换行 → `…MainActivity；\n\n但…`；故这条在修前判红。
    check("M-473 分号后不断行（`MainActivity；但判据一跑` 连在一起）",
          "MainActivity；但判据一跑" in _r473.text and "；\n" not in _r473.text,
          repr(_r473.text))
    check("M-473 无损：去换行后逐字节相等",
          "".join(_r473.text.split("\n")) == "".join(M473_OWNER.split("\n")), repr(_r473.text[:60]))
    check("M-473 幂等（二次逐字节相同、changed=False）",
          mf.normalize(_r473.text).text == _r473.text and mf.normalize(_r473.text).changed is False)
    # 断点函数直测：紧贴文字的 `——`（两侧非空白）不作为分隔符 → 不断；
    # 带空白的 ` ——— `（分隔符）只在**序列之后**断一次，绝不在序列中间断。
    check("M-473 紧贴 `——` 无断点", mf._dash_paren_points("设备没锁——宿主") == [],
          str(mf._dash_paren_points("设备没锁——宿主")))
    _dpts = mf._dash_paren_points("前 ——— 后")
    check("M-473 带空白的破折号序列只断一次（序列之后）", _dpts == [len("前 ———")], str(_dpts))
    # 分号移出断点集合；句末标点照旧。
    check("M-473 `；` 不再是断点", mf._sentence_points("甲；乙", []) == [],
          str(mf._sentence_points("甲；乙", [])))
    check("M-473 `。` 仍是断点", mf._sentence_points("甲。乙", []) == [2],
          str(mf._sentence_points("甲。乙", [])))
    # M-447 不回退：带空白的 ` — ` 连接的长跑句仍可断、仍 ≤400（上面 _dr 由 [10] 定义）。
    check("M-447 不回退：` — ` 长跑句仍可断", _dr.text.count("\n") >= 1, repr(_dr.text[:40]))
    check("M-447 不回退：输出最长行仍 ≤400", _masked_longest(_dr.text) <= mf.MAX_READABLE_CHARS,
          str(_masked_longest(_dr.text)))

    print("[12] M-445 复派边界：真实链路里被判「粘连」的形态其实是 `#编号` 引用，不是标题粘连")
    # 2026-11-28 复派读数（工位树）：两条线上覆盖率门禁（syslog 200 / node 300）全红，why 一律
    # `glued_head`，但逐条打出来全是**行内 `#<编号>` 引用**（issue/PR 号）恰好落在某个 `**…**` 前面，
    # 不是 `##标题**正文**` 那种结构粘连。下面的样本就是逐条从线上库取回的原文片段。
    # 产品自己的粘连契约是**行首**标题（`FIX_GLUED`，见上），这些行本就不该被判粘连、更不该被拆
    # （拆了就破坏正文、违背「只插换行可还原」）。判据钉住这条边界，防将来为了迎合更宽的判据误拆。
    ISSUE_REF_FORMS = [
        "discussion #1687 实测：偏置词表只是**换一种错法**（Mira→Nina），且会幻觉出没念的词（#1356）",
        "开红单 **#101**（P1，挂 story_gate_path_map/P-1），然后重派 lane。",
        "两轮对照后分得清稳定红和抖动红，同一族，也正是风险 **#362**。",
        "**1. 上一轮（#4）判完并已重派。** 时间线先说，因为这里有个机制缺口。",
    ]
    for i, t in enumerate(ISSUE_REF_FORMS):
        r = mf.normalize(t)
        check(f"[12] issue 引用 {i} 不被误拆（changed=False）", r.changed is False, repr(r.text))
        check(f"[12] issue 引用 {i} 输出可读（最长行 ≤ {mf.MAX_READABLE_CHARS}）",
              _masked_longest(r.text) <= mf.MAX_READABLE_CHARS, str(_masked_longest(r.text)))
        check(f"[12] issue 引用 {i} 不含行首标题粘连（FIX_GLUED）",
              FIX_GLUED.search(r.text) is None, repr(r.text[:60]))
        check(f"[12] issue 引用 {i} 逐字节不变", r.text == t, repr(r.text))
    # 对照：真正的「标题粘连正文」仍必须拆（`##标题**正文**` / `## 标题**正文**`）。
    for tag, glue in (("无空格", "##更新内容**版本标识**：0.7.98（构建 415）"),
                      ("有空格", "## 验收清单 · 415**版本标识**：本轮把网关出站格式化补齐。")):
        rg = mf.normalize(glue)
        check(f"[12] 真粘连（{tag}）仍被拆（changed=True）", rg.changed is True, repr(rg.text))
        check(f"[12] 真粘连（{tag}）拆后去换行可还原",
              "".join(rg.text.split("\n")) == "".join(glue.split("\n")), repr(rg.text))

    print("[13] M-445 兜底硬换行：无句末标点的长跑句（逗号/空白连接）也必须压到 ≤400")
    # 线上库 seq=116360 原文（node→owner 英文日志，512 字）：只有逗号与连字符，`_sentence_points`
    # 与 `_dash_paren_points` 都取不到断点，旧口径 changed=False → owner 读到一整面墙（判据 why=long454）。
    RUNON = (
        " the device/watchdog/liveness lessons this session produced were already fully present: "
        "`references/release-chain-liveness.md` already carries the three-part detached-chain shape, "
        "four-way liveness, `ActiveState=activating` for oneshot, resume-bound-to-build-identity, the "
        "self-test isolation trap *including* the load-time-variable-vs-export detail, and §6 on the "
        "target watchdog (chain-independent, stand down when a consumer runs, clear stale same-AVD "
        "before revive, host script wins over guessed flags)"
    )
    check("[13] 样本超阈值（> MAX_READABLE_CHARS）", len(RUNON) > mf.MAX_READABLE_CHARS, str(len(RUNON)))
    _rr = mf.normalize(RUNON)
    check("[13] 被拆（changed=True，≥2 行）", _rr.changed is True and _rr.text.count("\n") >= 1,
          repr(_rr.text[:60]))
    check(f"[13] 输出最长行 ≤ {mf.MAX_READABLE_CHARS}",
          _masked_longest(_rr.text) <= mf.MAX_READABLE_CHARS, str(_masked_longest(_rr.text)))
    check("[13] 无损：去换行后逐字节相等",
          "".join(_rr.text.split("\n")) == "".join(RUNON.split("\n")), repr(_rr.text[:40]))
    check("[13] 幂等（二次逐字节相同、changed=False）",
          mf.normalize(_rr.text).text == _rr.text and mf.normalize(_rr.text).changed is False)
    check("[13] 行内代码逐字节不变（顺序/内容一致）",
          FIX_CODE.findall(RUNON) == FIX_CODE.findall(_rr.text))

    print("[14] M-479 连续标点当序列（只在 run 之后断）+ 无断点长行兜底折行")
    # M-479 现场（2026-11-28）：M-473 只给破折号做了 `_DASH_RUN`，同族的其余句末标点仍**逐字符**
    # 作断点 → `……`/`！！`/`？？`/`？！`/`。。。` 都被从中间劈开；且整行一个断点都没有时（纯中文
    # 无标点 / 只有连字符）不进折行逻辑 → 620 字原样发出去。这里按阈值把序列压在折行边界上钉死。
    _pad = ("填充文本用于顶长度不带句末标点也没有逗号这样就可以逼出真正的折行位置" * 20)[: mf.MAX_READABLE_CHARS - 5]
    _tail = "尾部再堆一点字让它超过阈值" * 8
    for _nm, _run, _w in (("中文省略号", "……", "……"), ("感叹号序列", "！！", "！！"),
                          ("问号序列", "？？", "？？"), ("叹问混排", "？！", "？！"),
                          ("句号串", "。。。", "。。。")):
        _o = mf.normalize(_pad + _w + _tail)
        check(f"[14] {_nm}整体不跨行", _run in _o.text, repr(_o.text[:16]))
        check(f"[14] {_nm}行可达（最长行 ≤ {mf.MAX_READABLE_CHARS}）",
              _masked_longest(_o.text) <= mf.MAX_READABLE_CHARS, str(_masked_longest(_o.text)))
    # 无任何断点的长行（纯中文无标点 / 只有连字符）必须兜底折到 ≤ 阈值，且无损、幂等。
    for _nm, _src in (("纯中文无标点",
                       ("没有任何标点的纯中文长行一直堆下去看看会不会被兜底折行" * 30)[:620]),
                      ("只有连字符",
                       ("alpha-beta-gamma-delta-epsilon-zeta-eta-theta-" * 20)[:620])):
        _o = mf.normalize(_src)
        check(f"[14] {_nm}兜底折行（最长 ≤ {mf.MAX_READABLE_CHARS}）",
              _masked_longest(_o.text) <= mf.MAX_READABLE_CHARS, str(_masked_longest(_o.text)))
        check(f"[14] {_nm}无损：去换行后逐字节相等",
              "".join(_o.text.split("\n")) == "".join(_src.split("\n")), repr(_o.text[:30]))
        check(f"[14] {_nm}幂等（二次逐字节相同、changed=False）",
              mf.normalize(_o.text).text == _o.text and mf.normalize(_o.text).changed is False)
    # 断点函数直测：连续标点只在 run **之后**断一次，绝不在 run 中间断。
    check("[14] `……` 只在 run 之后断",
          mf._sentence_points("甲……乙", []) == [3], str(mf._sentence_points("甲……乙", [])))
    check("[14] `。。` 只在 run 之后断",
          mf._sentence_points("甲。。乙", []) == [3], str(mf._sentence_points("甲。。乙", [])))

    print("[15] M-491 行首避头点整族收口：断点不许造出以标点开头的段 + 全角冒号不再单甩成行")
    # owner 2026-11-28 当场抓到（逐字）：一句话被断在「）」之后，紧跟的「，」被甩到下一行行首。
    M491_OWNER = (
        "对应关系说清楚：M-479 的修复并进主仓是 `82bca25 → d147bd9`"
        "（主仓态复跑 run `20261128-165537-4136` 全绿），"
        "重启发生在它之后，所以**跑着的就是修好的代码**，不是“仓库里修了、线上还是旧的”。"
    )
    _r491 = mf.normalize(M491_OWNER)
    _bad491 = [l for l in _r491.text.split("\n") if l and l[0] in mf._CLINGY_PUNCT]
    check("[15] owner 那句无行首避头点", not _bad491, repr(_bad491[:1]))
    check("[15] owner 那句无损：去换行后逐字节相等",
          "".join(_r491.text.split("\n")) == "".join(M491_OWNER.split("\n")), repr(_r491.text[:40]))
    check("[15] owner 那句幂等（二次逐字节相同、changed=False）",
          mf.normalize(_r491.text).text == _r491.text and mf.normalize(_r491.text).changed is False)
    # 引导词不再被单甩：`对应关系说清楚：` 与它的值留在同一行（全角冒号移出断点集合）。
    check("[15] 全角冒号不再单甩成行（引导词与值同行）",
          any("对应关系说清楚：M-479" in l for l in _r491.text.split("\n")), repr(_r491.text[:60]))
    check("[15] `：` 已移出断点集合", "：" not in mf._BREAK_PUNCT, repr(mf._BREAK_PUNCT))
    check("[15] `：` 不再是断句点", mf._sentence_points("甲：乙", []) == [],
          str(mf._sentence_points("甲：乙", [])))
    # 断点函数直测：断点若落在标点串之前，后移越过整段（标点留行尾）。
    check("[15] 避头点断点后移越过标点串",
          mf._sanitize_points('前文（括号），后续', [len('前文（括号）')]) == [len('前文（括号），')],
          str(mf._sanitize_points('前文（括号），后续', [len('前文（括号）')])))
    # 第二个 D 类样本（短，本就不拆）：原样、无行首避头点。
    _short491 = "现场：设备已就绪（boot_completed=1），然后门禁开跑。"
    _rs = mf.normalize(_short491)
    check("[15] 短样本原样透传且无行首避头点",
          _rs.text == _short491 and not [l for l in _rs.text.split("\n") if l and l[0] in mf._CLINGY_PUNCT],
          repr(_rs.text))

    print(f"\n{'✅ ALL PASS' if not FAILS else '❌ FAILURES: ' + ', '.join(FAILS)}")
    return 0 if not FAILS else 1


if __name__ == "__main__":
    raise SystemExit(main())
