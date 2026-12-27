# 消息格式化：网关统一拦截 + 两端渲染覆盖排查（M-440 / 账本 #362）

**这份文档支撑什么决策**：所有 node → app 的文本消息在**哪一处**被格式化、按什么口径，
以及 #362 要的那份「哪些消息类型没走 markdown 渲染」的清单。

规则：**一份文档只回答一类问题**。功能"有没有"看 [`STATUS.md`](STATUS.md)；本文只讲格式化
的收口点、口径、覆盖清单与读数。

---

## 1. 唯一收口点：网关出站

修法不是在各生产方（自省 review / cron / 内部运行日志 / 工具结果）各自打补丁，而是在**网关出站
这一处**收口。实现 `gw/hermeslink_gateway/message_format.py`，接线在
`gw/hermeslink_gateway/app.py` 的 `Gateway._normalize_outbound_text()`：

| 位置 | 作用 |
|---|---|
| `app.py:Gateway._normalize_outbound_text` | 唯一入口：读 `frame["text"]` → `message_format.normalize` → 记 24h 读数 |
| `app.py` `op == "message"` | 普通 agent 消息（含流式最终答案、内部运行日志、cron、自省 review）：规范化后**同一份**文本落库 + 下发，未通过回帧 |
| `app.py` `op == "approval"` / `op == "card"` | 审批卡 / 交互卡：两端都按 markdown 画卡片正文，故同一口径规范化 |

`op == "stream"`（流式草稿）**不**规范化：它是临时分片、不落库、非最终文本；最终答案以
`op == "message"` 帧到达，那条才走 normalizer（对半个句子做规范化只会改坏）。

## 2. 口径（确定性、禁 LLM）

复用治理仓 `ops/alert_format.py` 的既有约定（该模块只读引用，产品仓不 import 治理仓）：

1. **多行纯文本块 → 段落 + 列表项**：
   - `PASS|FAIL 名字 — 读数` → 一条列表项；`FAIL` 整条加粗并标「← 这条没过」；
   - `R1/R2 …`（也认 `Q`）→ 一条列表项，规则号加粗；
   - `标签：值`（半/全角冒号）→ 一条列表项，标签加粗；行内 `bash …` 命令套反引号；
   - 其余纯文本行各自成段（空行分隔），**不再被 markdown 渲染器并成一整段**。
2. **已合规 markdown 逐字节不变**：标题/列表/有序/任务/引用/分隔线/围栏/表格所在的行原样保留；
   已合规的整条消息 `changed=false`、`text` 与入参逐字节相同。
3. **保护不可改内容**：代码围栏**整段**、表格**整段**、行内代码、URL 一个字不动（单测钉住）。
   含 `://` 的行整体不当作 `标签：值`；冒号落在行内代码里也不动。
4. **不通过也要可见**：规范化后仍不合规 → `NormalizeStats` 计 `failed` + 回帧
   `{"op":"format.warn", "reason": …}` 给该节点 + 打 WARNING 日志，绝不静默放行。
5. **开关**：`HERMESLINK_MESSAGE_FORMAT=off` 关闭（排障 / 判据反向自证），默认开。

**长单行拆行（M-444 / M-445 / M-447 / M-473 / M-491）**：单行 ≥ `LONG_LINE_CHARS=120` 且行内出现下列任一形态时，
**只在断点插入换行**（确定性、禁 LLM；不改、不删、不重排任何字）——断点优先级：标题粘连 > 连续编号项
（`1./1、/1）/(1)/（1）`）> 整行 `标签：值` > 句末标点。
- **断点集合（M-447 扩展，M-473 / M-491 收紧）**：真正允许断行的标点 `。！？!?…`（省略号在内；英文 `.`
  只认句末）。**M-473 起分号 `；`/`;` 移出断点集合**——它是分句标点不是句末标点，断在其后读起来更乱
  （owner 2026-11-27 实测投递结果："不该断的地方乱断"）。**M-491 起全角冒号 `：` 同因移出**——它是引导/
  分句标点，断在其后会把引导词单甩成一行（`对应关系说清楚：` / 值另起一行，owner 2026-11-28 当场抓到的
  "键:值重排"症状；值判定仍用含 `：` 的 `_SENTENCE_END`，两处口径分开）。另认 `—`/`–`（破折号 / 连接号：**序列**左右至少
  一侧是空白的分隔符，` — ` 那种）与**紧跟成对 `)` / `）` 之后**——真实长跑句常用 ` — ` 连接子句，只认
  `。！？` 时没有可断点（M-447 病灶：410/648/434/527/435/472 字）。**连续破折号 `——`（中文破折号 = 两个
  U+2014）是一个序列，只在其后断、绝不在中间插换行**；紧贴文字两侧都非空白的 `——` 按行内标点处理、不断
  （M-473 病灶：旧口径对每个 `—` 都断 → `设备没锁—\n—\n宿主机…`）。
  行内代码 / 加粗 / URL 是**硬保护**（这些字符落在里面不断，完成定义 #2）；成对引号/括号内部仍受
  `_protected_spans` 保护，故只在**收尾括号后**断。
- **行首避头点（M-491）**：任何断点若使下一行**以标点开头**（`，。、；：！？）》」”’…`），就把断点
  后移越过整段标点串 —— 标点留在上一行行尾（中文排版「避头点」）。整族收口：无论断点来自句末标点、
  破折号/括号、还是兜底硬换行，都过同一道 `_sanitize_points` 修正（owner 现场：断点落在「）」之后，
  紧跟的「，」被甩到下一行行首）。
- **readable 上限（判输出）** `MAX_READABLE_CHARS=400`：与线上覆盖率度量同数
  （`message_format_coverage.py --max-line 400`）。判据看**规范化之后的文本**（那才是 owner 读到的
  样子）——遮掉围栏 / 行内代码后**最长行必须 ≤ 400**，只要仍有超长行就是没格式化；不许只看"输入
  是否被判成要改"（M-447 owner 验收口径）。
- **标题粘连正文**（M-445）：`## 标题**加粗**正文`（有无空格都算，`##标题**…**` 也拆）在正文的 `**`
  之前断行；**与行长无关**（结构缺陷，几十字也拆）；
- **保护片段一字不动**：围栏代码块 / 行内代码 / 表格 / URL / 成对引号括号内的标点不触发断行；
- **只插换行可还原**：`normalize(x)` 去掉全部换行后与 `x` 去掉换行后**逐字节相等**（判据钉住）；
- **幂等**：`normalize(normalize(x).text).text == normalize(x).text`；
- **`标签：值` 收紧**：值带句末标点或 > 40 字不算标签对（否则英文长句里的 `lesson:` / `Includes:`
  会被当成标签加粗成 `- **lesson**：…`，既改坏正文又破坏可还原性）。
- 真实样本夹具：`gw/tests/fixtures/message_format_samples.json`（12 条 syslog 原文：11 条 >400 字长单行 /
  1 条标题粘连 / 3 条内联编号），判据 `message_format_test` 逐条断言 `changed=True` / 可还原 / 幂等 /
  无粘连 / 行内代码逐字节不变。

读数走 `/api/v1/diagnostics` 的 `message_format`：
`{"normalized": N, "failed": M, "checked": T, "window_hours": 24}`。
`hlops gov report` 要增的「消息格式化（24h）：规范化 N · 未通过 M」即投影这三个数
（**治理侧接线见 §5**）。

## 3. #362 清单：两端渲染覆盖排查

问题从来不在渲染器（同一个人发的 markdown 表格/清单在两端都正常），而在**源文本本身不是 markdown**。
排查结论：**两端对下面每一类"消息"的正文都调 markdown 渲染器**，所以网关侧规范化一次，两端同时受益。

| 消息类型（`kind`） | 来源 | Android 渲染 | macOS 渲染 |
|---|---|---|---|
| `message`（普通 agent 回答 / 内部运行日志 / cron / 自省 review） | `op=message` | `MarkdownText`（`ChatScreen.kt:2527`） | `MarkdownText(source: msg.text)`（`ChatView.swift:517`） |
| `message` + `kind=card` | `op=card` | `InteractiveCard` → 描述走 `MarkdownText`（`ApprovalCards.kt:241`），描述空时回退 `msg.text`（同文件 `:243`） | `MarkdownText(source: msg.text)`（`ChatView.swift:517`）+ `InteractiveCardView`（`:524`） |
| `message` + `kind=approval` | `op=approval` | 同上（`ApprovalCards.kt`） | `MarkdownText`（`ChatView.swift:517`）+ 卡片（`CardView.swift:104-108` 描述/正文都 `MarkdownText`） |
| `stream`（流式草稿，最终答案另发 `op=message`） | `op=stream` | 草稿气泡 → `MessageBubble` → `MarkdownText`（`ChatScreen.kt:1408-1427`） | 草稿 → `MarkdownText`（`AppState+Frames.swift:55-59`） |
| `audit`（工具名/参数/返回摘要） | `op=audit` | 结构化字段（`Link.audits`），**不作聊天气泡文本** | 无渲染面（仅协议类型 `ProtocolGenerated.swift:361`） |

**没走 markdown 渲染的正文面（#362 的剩余清单）**：

| 面 | 端 | 现状 | 影响 |
|---|---|---|---|
| 待决队列行摘要 | Android `PendingQueueScreen.kt:~242` | `Text(item.text, maxLines=2)` **纯文本**、截断 2 行 | 只是列表摘要；单行卡文本不受影响。若卡片正文是多行纯文本块，规范化后这里会显示 `- **…**` 记号——属摘要面已知取舍，不在网关侧改 |
| `audit` 帧 | 两端 | 结构化字段，不是 markdown 正文 | 不在格式化范围（审计只存工具名/参数/摘要） |
| `typing` / `receipt` / `presence` 等 | 两端 | 非消息（无文本正文） | 不适用 |

两端口径一致性由**同一份共享构件夹具**保证：`tools/markdown_fixtures/constructs.json` 是两端共用的
行为锚点（M-429），网关块树 `markdown_blocks.parse` 对它逐构件断言（`gw/tests/markdown_blocks_test.py`
全绿）。网关规范化后的文本正是喂给这份解析器的文本，故两端读同一份口径。

## 4. 读数

- 单测 `gw/tests/message_format_test.py`：**190 passed / 0 failed**（`fails=0`）。含四类夹具 + 幂等 +
  保护片段 + 先红后绿（修前 M>0、修后 M=0）+ 接线断言 + M-445 的 12 条真实样本（`changed=True` /
  **输出最长行 ≤400** / 去换行可还原 / 幂等 / 无粘连 / 行内代码不变）+ M-447 扩展断点（` — ` 分隔、
  `…`、紧跟成对 `)`/`）` 之后；URL / 行内代码内部不断）+ M-473 断点收紧（`——` 序列不在中间断、`；` 不再
  是断点、M-447 不回退）+ readable 阈值 400 钉死。
- 线上覆盖率（本工位树，`WT=<worktree>`；度量本体 = 治理仓 `ops/checks/message_format_coverage.py`）。
  「修前」= 用 `git show e448dc3:gw` 组临时树当 `WT` 跑**同一度量本体**；「修后」= 本工位树
  （2026-11-26 实测，样本随线上消息滚动）：
  - `message_format_live_coverage`（syslog，最近 200 条）：修前 `changed=135`、**`fails=10`**
    （6 条长跑句 410/648/434/527/435/472 + …）→ **修后 `changed=140 unchanged=60`（70%）· `fails=0`**；
  - `push_markdown_shape`（`direction='node'`，最近 300 条）：修前 `changed=77`、**`fails=5`**
    → **修后 `changed=87 unchanged=213`（29%）· `fails=0`**。
  - story 点名的长跑句「最长行 前→后」：`114155 410→183`、`114068 648→187`、`113969 434→166`、
    `113939 527→226`、`113925 435→394`、`113612 472→272`（另 `113098 569→244`）。
- 同批回归：`markdown_render_test` / `markdown_blocks_test` / `markdown_blocks_compat_test` /
  `share_render_test` 均 `ALL PASS`。另对最近 1500 条消息做幂等 + 围栏不变抽查：`idem_bad=0`、`fence_bad=0`。

## 5. 未做 / 卡点（如实记录）

- **`hlops gov report` 增行**：读数已在网关 `/api/v1/diagnostics` 的 `message_format` 暴露，
  但把该读数投影成 gov 汇报的一行需要改治理仓 `ops/hlopd.py`（`render_gov_report` /
  `collect_gov_snapshot`）——**`ops/` 是本 lane 的禁改路径**，故该行留给治理 lane 接线：
  `collect_gov_snapshot` 里取 `http://127.0.0.1:8890/api/v1/diagnostics` 的
  `message_format.normalized/failed`（或直读网关计数落快照），`render_gov_report` 里加一行
  `消息格式化（24h）：规范化 N · 未通过 M`。
- **设备级两端口径读数（判据 ④ 的"两端渲染读数一致"）**：本 lane 沙箱无系统总线（`systemctl` 不可用）、
  无 docker socket、无设备靶连通，跑不了 `device_list` 与两端真机渲染对比 —— **未测**。
  代码层结论（§3）来自逐处读源码；机器读数待协调者在有靶环境复跑。
- 跑中的网关是**改动前**启动的进程；本 lane 不许重启服务，故网关侧端到端（真实 `op=message` 帧
  被规范化）**未测**，只有单测与接线断言。
- **`push_markdown_shape` 假红已由治理侧判据修掉**（历史）：`seq=114076` 的粘连标记只出现在行内代码
  里，曾被 `GLUED` 检索误判。治理仓 `ops/checks/message_format_coverage.py` 现对长度与粘连**用同一份
  遮罩**（`mask_code`），该假红消失；本 lane 不改 `ops/`。
