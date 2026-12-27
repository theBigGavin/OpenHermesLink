# 现状（已实现 / 未实现 / 已放弃）

**这份文件支撑什么决策**：现在到底有什么能用的、什么只是计划、什么已经明确不做。
任何"这个功能有没有"的问题都先看这里，不要从 `docs/history/` 或旧对话里找答案。

更新方式：一个 story 落地就改这张表；读数来自门禁或实测，不写"应该可以"。

---

## 已实现（在跑，有读数）

| 块 | 状态 | 证据 |
|---|---|---|
| 网关（`gw/`） | 运行中：TLS 按 SNI 三证书分流（IP 自签 / `gw.` LE / `*.d.` 自签 CA）、媒体签名短链 24h、增量补丁下发、小程序 bundle 与自检页 | `systemctl --user status hermeslink-gw`；`curl -k https://127.0.0.1:50191/healthz` |
| Hermes 平台插件（`plugin/hermeslink`） | 5 个节点在跑，`hello` 上报 `agent_version` | 节点 `node-1 / m1 / m4 / node-3 / devbox` |
| Android 客户端 | **0.7.56 (366)**：聊天（分组时间戳/已读回执/撤回/转发/多选、会话历史走 SQLite、打开会话先渲染缓存再对账）、终端、小程序（WebView + Bridge）、**多小程序浮窗**（每小程序一个 WebView；收起的会话合成一只「浮窗小球」：主题色宠物球 + 角标数字，点开扇形展开子球、点子球开窗，长按出会话清单；列表页「已开 N」会话面板；上限 4 拒绝而不丢弃）、设置两级、外观、增量更新 + 后台预下载、记住滚动位置、PIN 锁 | 本机全量单测 **349/349**；`check_float_hosts` 8/8、`check_miniapp_nav` 5/5；模拟器 E2E：两会话 → 手柄 `1`/`2`、点手柄互换、长按出确认框、面板列出 2 个会话、点列表进新会话后 0.7 s 内已是新页面（无旧浮窗闪回） |
| macOS 客户端 | **0.7.93 (410)，迭代 M-1…M-6 追平完成**：PIN 锁、渲染窗口 400 行、导航栏 88pt、列表栏不透明底、气泡宽度按实测几何、远程桌面卡片、**会话历史改 SQLite（`messages.sqlite`，打开会话不再等网络）**，并补齐 M-1 会话详情 / M-2 决策面板 / M-3 离线快照·诊断上报·调试 HUD / M-4 小程序多会话浮窗 / M-5 维护面板 / M-6 VNC 直连择优 | m1 实测 `swift test` **238/238**（`mac_gate` M0–M4 全 PASS、`failed: 0`）；历史库实测 `731 行 / 10 会话`，旧单文件 JSON 596,696 B → SQLite |
| 小程序运行时 | WebView + 一份 JS SDK，方法名五端统一（`invoke(method, argsJson)`）；**Lynx 已整块移除**，最后一个原生小程序 `nodestatus` 已改写成网页版 | Android 模拟器实测 `节点状态` 显示 `5/5 在线`；macOS `/miniapp/selftest` 全绿；APK 从 90,077,086 → 89,040,900 B |
| **会话详情页（两端，S1–S4）** | 点聊天标题栏进入独立页面：身份（profile 作标题、node 作副行、在线/最近活动）、状态（当前模型+提供商+目录上报时间、运行状态、未读/队列）、动作（切换模型 = 发一条 `/model <id>`，交接 = `handoff/start` 认领后由网关推进，取证 = 维护 agent）、附件四桶计数（服务端算，非本机缓存）。换模型与交接都先弹二次确认 | 网关 `gw/tests/chat_detail_test.py` **29/29**（401/404/字段/四桶之和 == 库里附件条目数/12 条桶判据）；Android 单测 **359/359**、spacing 74 处=基线、`tokens=19/19`、`file_sizes=2/2`、`audit_surfaces` 全绿；模拟器实测 `node-1/default`：`online`、当前模型 `smart-auto`、目录 `17 min ago`、`Working now`、附件 **77 / 0 / 24 / 0**；附件分页实测翻完 image 77 条（16 页）/ document 24 条（5 页）无重复、页总数==计数；临时会话实测 `/model probe-model-b` 到节点（`DELIVER` 帧 + `messages.seq=36794`）、交接 `POST /handoff/start 200` 且行内显示「Handoff in progress…」。**macOS（M-1，2026-11-13）**：新增 `macos/Sources/HermesLink/SessionDetail.swift:SessionDetailView`（身份/状态/组件版本/动作/附件四桶+分页，动作二次确认；走网关唯一聚合端点），入口在聊天标题栏；m1 `swift test` **192/192**（含 `SessionDetailTests` 9 条：解析四桶/计数、分页不重复且页数==计数、动作未确认不发请求），`mac_gate` M0–M4 全 PASS、`failed: 0`；m1 真链路 `--detail-probe node-1/default`：`online`、目录 `最后上报 40 分钟前`、附件 **85 / 0 / 59 / 2**，四桶翻完 `items==count` 且零重复 |
| 版本 | **两端已同号 0.7.93 (410)**：Android 0.7.93/410（路 A 不重发、不爬号）＋ macOS 0.7.93/410（M-6 追平完成后补号，`media_id RUyAFYkBaDKat02JkfqoJLz9`，dmg sha256 `c16d175834cbc96270f0584954a122f0be248981447bbaf0892e4d276ce3b257`） | `tools/check_version_parity.py --phase post` 实测 `rc=0` 且**无一条 WAIVED**（两处临时 waiver 已撤）、`fails=0`；`/api/v1/app-version?platform=macos` 与 android 端点均 `0.7.93 / 410`，macos sha256 == dmg sha256；`VERSION-LOG.tsv` 末行 `0.7.93 410 2026-11-13 d42d432`（本单未新增 release 行） |
| 决策面板（mac，M-2） | 聊天标题栏「决策面板」入口：按 profile 读 `GET /api/v1/decisions`（`status` 服务端筛选：待决策/全部），裁决 `POST /decisions/{id}/decide`、顺延 `POST /decisions/{id}/defer`；已决/未决完全以服务端返回为准（mac 端不另维护状态，写入成功后把服务端回传行就地折叠）；裁决/顺延都先弹二次确认（未确认不发请求）。审批/交互卡请求体统一带身份三元组 `(node, profile, card_id)`，审批卡另带 `session_key`（同一行的老式别名，旧卡兜底），不再各写各的 | m1 `swift test` **199/199**（含 `DecisionPanelTests` 7 条：列表已决/未决解析、请求体身份键字段、未确认不发请求），`mac_gate` M0–M4 全 PASS、`failed: 0`；`check_feature_parity` 真表 `fails=0`、扣 waiver 临时表 `decision_resolve`/`approval_card` 两行 PASS；m1 真链路 `--decisions-probe default create`：`all=1 pending=0` → `created id=D-2 pending` → `decided id=D-2 status=decided option=批准` → `relisted id=D-2 status=decided option=批准`（跨端同步）；`--approval-probe node-1/default`：对齐身份 POST `/api/v1/approval` **409 already resolved**（非 400），缺身份键对照 **400**、对齐合成 id **404** |
| 决策生产端（M-438，插件+网关） | `decisions` 表此前**没有真实生产端**（只有人跑 `ops/ask_decision.sh` 写一行），面板靠客户端「服务端 decisions + 本地待决卡」的合并才有内容。补**节点侧生产者**：插件在**每写一张要 owner 拍板的卡**（exec 审批卡、`offer_choices` 选择卡）之后，经网关 `op=decision` 帧自动落一行 `D-<n>`（`plugin/hermeslink/adapter.py:_announce_decision`，帧由 `plugin/hermeslink/choices.py:decision_frame` 构造）——不靠人跑脚本、也不靠模型记得另调工具。网关 `handle_node_decision` 用**卡的 message seq** 链接该行（`decisions.message_seq`，同一张卡至多一行，重发幂等）；卡在对话里被答（`card.resolved`/`approval.resolved`）时 `decide_decision_by_message_seq` 把该行翻成 `decided`。**触发条件**＝发出上述两类卡；**合并口径**＝服务端 decisions + 本地待决卡，被卡背着的**待决**行在卡未答前从 `/api/v1/decisions` 隐藏（否则与卡的合并行重复），答后随状态翻转成为唯一可见行（`gw/hermeslink_gateway/decision_merge.py`）。两端读同一份端点、同一合并函数，口径一致 | `gw/hermeslink_gateway/tests/decision_producer_selftest.py` **16/16 `fails=0`**：A 帧形状（独立加载 `choices.py`，不依赖 Hermes core）；B `op=decision` 落行并链到卡的 seq；C 重发同卡不重复落行；D 答审批卡翻转该行；E 答选择卡翻转该行；F 模型选择器（UI 控件，非决策）不落行；G 合并隐藏规则（待决卡背着的决定不返回 / 卡答后返回 / 同输入同输出）。设备门禁 `device_list` 读数见提交报告 |
| 网关出站统一格式化（M-440 / #362） | 所有 node → app 文本在**网关出站一处**过同一个 normalizer（`gw/hermeslink_gateway/message_format.py`，接线 `app.py:Gateway._normalize_outbound_text`，`op=message/card/approval` 调用）：多行纯文本块 → 段落 + 列表项（`标签：值` / `PASS\|FAIL 名字 — 读数` / `R1/R2 …` 成条），已合规 markdown **逐字节不变**（幂等），代码围栏 / 表格 / 行内代码 / URL **一字不动**，未通过回帧 `format.warn` 不静默放行；读数经 `/api/v1/diagnostics` 的 `message_format` 暴露。两端渲染覆盖清单（#362）见 `docs/MESSAGE-FORMATTING.md` | 单测 `gw/tests/message_format_test.py` **45/45 `fails=0`**（三类纯文本形状 + 幂等 + 保护片段 + 先红后绿 M>0→M=0 + 接线断言）；回归 `markdown_render_test` / `markdown_blocks_test` / `markdown_blocks_compat_test` / `share_render_test` 全 PASS。`hlops gov report` 增行需治理仓 `ops/` 接线（本 lane 禁改，见文档 §5）；设备级两端读数与网关端到端**未测**（沙箱无靶、不许重启服务） |
| 长单行/粘连形态拆行（M-444 + M-445 + M-447 + M-473，续 M-440） | 修「单行 ≥120 字、`1./2./3.` 或 `## 标题**正文**` 挤在一行 → 旧口径判『含标记即合规』放行」：`_split_long_line` 改成**只插换行**（不改/不删/不重排一个字），断点优先级 标题粘连 > 连续编号项（全/半角 `1.`/`1、`/`1）`/`(1)`/`（1）`）> 整行 `标签：值` > 句末标点（`。！？：…` + 英文 `.` 只认句末）；**M-447 扩断点集**：`—`/`–`、紧跟成对 `)`/`）` 之后（长跑句用 `；`/`：`/`—` 连接，只认 `。！？` 时没有可断点 → 判据改判**输出**后必须 ≤400）；**M-473 收紧**：`；`/`;` 移出断点集合（分句标点，owner 实测断在它之后读起来更乱），`—`/`–` 只作**分隔符**时断（序列左右至少一侧空白，` — ` 那种）、连续破折号 `——`（中文破折号）是一个序列只在**其后**断、绝不中间断、紧贴文字的 `——` 不断（旧口径 → `设备没锁—\n—\n宿主机…`）；硬保护行内代码 / 加粗 / URL，成对括号内部仍受保护故只在**收尾括号后**断；`标签：值` 收紧（值带句末标点或 >40 字不算）；块结构行（列表/编号/标题）内的长行也拆。真实样本夹具 `gw/tests/fixtures/message_format_samples.json`（12 条 syslog 原文） | 单测 `gw/tests/message_format_test.py` **190 passed / 0 failed**：含 M-445 的 12 条（`changed=True` + **输出最长行 ≤400** + **去换行后与原文逐字节相等** + 幂等 + 无标题粘连 + 无 `**N.…**N+1.` 连写 + 行内代码逐字节不变）+ M-447 扩展断点（`—`/`–`/收尾括号；URL / 行内代码内部不断）+ **M-473 收紧**（`——` 序列不在中间断、`；` 后不断、M-447 不回退；先红后绿）。**M-445 复派续修（2026-11-28）**：先复跑两条线上覆盖率门禁，发现两类红要分开：①**真缺陷 1 条**——线上 `seq=116360`（node→owner 英文日志）单行 512 字、只有逗号/连字符，`_sentence_points`/`_dash_paren_points` 都取不到断点 → `changed=False`，owner 读到一整面墙（判据 `why=long454`）。修法：`message_format.py:_hard_wrap_points`（逗号后优先、其次空白后的**兜底硬换行**，只在前面所有断点策略之后某段仍 >400 时启用，不碰保护片段），`_split_long_line` 主断点切完后对超长段兜底。②**其余红全是判据口径误报**——逐条打印，命中的一律是行内 `#<编号>`（issue/PR 号，如 `#101`/`#362`/`#1687`/`#4）`）正好落在某段 `**…**` 前；M-474（2026-11-28 01:27）给 `ops/checks/message_format_coverage.py` 加的 `GLUED = #{1,6}[^\n\s][^\n]{0,60}\*\*` 没锚行首、也不要求 `**` 紧贴标题字，把这类引用判成「标题粘连」。产品自己的粘连契约是**行首** `FIX_GLUED`（`gw/tests/message_format_test.py:248`），与它一致；该 metric 的修法（行首锚 + `**` 前不留空格）属 ops lane。复跑读数：修前 `message_format_live_coverage`（syslog 200）`changed=22 fails=4`（含 1 条 `long454`）、`push_markdown_shape`（node 300）`changed=0 fails=8`；修后**长行红清零**（node 1000 条：`idem_bad=0 loss_bad=0 long_violations=0`），只剩 `glued_head` 误报（syslog 3 / push 7）。回归 `markdown_render_test` / `markdown_blocks_compat_test` / `share_render_test` 全 PASS。产物见 `gw/tests/message_format_test.py` [12]（粘连边界）+ [13]（长跑句兜底，用 seq=116360 原文）。story 点名长跑句「最长行 前→后」：`114155 410→183`、`114068 648→187`、`113969 434→166`、`113939 527→226`、`113925 435→394`、`113612 472→272`。回归 markdown 三套 PASS（`markdown_render_test` / `markdown_blocks_compat_test` / `share_render_test`）；`markdown_blocks_test` 曾因 M-427 把夹具升到 v2 而**预存红**（判据仍按 v1 的 `expect.spans`/`expect.block` 读，未触碰 `message_format`）——**M-589 已定性并迁移到 v2 `expect.parse` 口径，现 28/28 PASS**；1500 条幂等/围栏抽查 `idem_bad=0 fence_bad=0` |
| 离线快照 / 诊断上报 / 调试 HUD（mac，M-3） | 三件与 Android **同字段同判据**：① 详情页**离线快照**（`ProfileSnapshot.swift`，字段集合固定、旧快照缺字段按缺省处理不解析成半张空卡；每次成功读到现在详情后落一份「显示字段」，断网显示并明标「快照 · N 分钟前」，绝不假装现状）；② **结构化诊断上报**（`DiagnosticsReport.swift`，请求体 `{kind,node,profile,app_version,app_build,payload}`，实现 `chat.load` 与 `render.anomaly` 两类，首屏加载完/渲染异常各发一次，后台队列不阻塞渲染）；③ **调试 HUD**（`DebugHud.swift`，纯函数 raw 快照含版本/构建、端点、最近一次成功读数、未读/队列、渲染计数；默认关，开关在设置→维护，主窗口右上角可复制） | m1 `swift test` **210/210**（M-3 新增 `ProfileSnapshotTests`/`DiagnosticsReportTests`/`DebugHudTests` 11 条）；`mac_gate` M0–M4 全 PASS、`failed: 0`；`check_feature_parity` 真表 `fails=0`，扣三行 waiver 的临时表 `profile_page`/`debug_hud`/`diagnostics_report` 三行 PASS；m1 真链路 `--snapshot-probe node-1/default`：在线 `last_seq=95513`、四桶 **85/0/59/2**，端点指到不可达（127.0.0.1:1）后显示 `快照 · 3 分钟前` + 同批字段；`--diagnostics-probe node-1/default`：`chat.load` **HTTP 200 `{"ok":true,"stored":true}`**，缺 kind 对照 **HTTP 200 `{"ok":true,"dropped":"kind"}`**（网关按契约宽容处理，非 400；落库行未查）；`--hud-probe node-1/default` 打印 raw 快照 |
| 远程桌面（VNC） | 网关 `/vnc/` → websockify(127.0.0.1:5902) → ssh -L(5901) → m1:5900；m1 不开入站端口。两端小程序首格「远程桌面 · m1」按设备换 5 分钟短票；查看器支持双指缩放/平移、适应/1:1、全屏、横屏、软键盘（页面隐藏 input → X11 keysym）；页面自带会话遥测（帧数/帧率/解码耗时/收发字节/像素亮度），上报到 `/vnc/probe` | 实测：短票 200 → 页面 200 → `/vnc/ws` 101 → m1 回 `RFB 003.889`（`tools/vnc_e2e_probe.py`）；真实 Chromium 提交错误密码得到服务端 Authentication failure；**手机端拿下画面尚未验证**（需要输入 VNC 密码那一步） |
| 小程序多会话（Android） | 每个小程序一个会话（WebView + 自己的浮窗位置/收起态），`activeSlug` 指向占屏那个；**收起的会话合成一只 48dp 浮窗小球**（深海军蓝描边 + 内阴影、中心深边缘亮的径向渐变「宠物绿」、白色竖向胶囊眼（略不对称）、眨眼；>1 个会话挂带白色隔离环的角标数字）—— 点球扇形展开子球（角度等分、贴右边时朝里侧开、两个会话时张角 44°），点子球开该浮窗并收扇，点空白收扇；只有一个会话时直接打开；长按球出会话清单；Mini apps 页「已开 N」可逐个/批量关闭；上限 4 个，超出拒绝新开 | `MiniAppSessionTest` 13/13、`MiniAppPetTest` 6/6（等分/对称/半径/朝向）、`check_miniapp_nav` 5/5、`check_float_hosts` 8/8；模拟器实测：球角标 `2` 完整可读、子球左右对称、球离边 8dp 不裁切；取色实测球心 rgb(66,149,50) → 边缘 rgb(137,188,127)、描边 rgb(26,36,50) |
| 小程序多会话（mac，M-4） | 把 Android 的**多会话**在 mac 上做出来（我方设计选择（未获 owner 明示，见 #222）：一个占屏会话 + 其余收成小球，与 Android 同形态，不是多窗口平铺）：每个小程序一个独立会话（各自的 `WKWebView` 实例 + 收起态/浮窗位置，`activeKey` 指向占屏那个），会话按 **`(node, slug)`** 定位（`MiniAppSessionKey`，不用 slug 单键）。**两种形态**：`mode == .full` 画整页（`MiniAppFullPage`：顶栏标题 = 小程序名、动作 = 收起为浮窗 / 关闭，内容 = 该会话自己的 `WKWebView`；页面 `window.hermeslink.ui({fullscreen})` 请求全屏时顶栏收起、内容铺满，状态记在**会话**上，缩浮窗再还原不丢）；`mode == .float` 画展开的浮窗（标题栏可拖动、位置记忆）。整页 ↔ 浮窗只换容器、不重建 `WKWebView`。两种形态下非 active 会话都以**一只小球**可见（角标数字 >1 时显示），点球扇形展开子球、点子球把该会话换上来（整页模式保持整页、浮窗模式换浮窗），点空白收扇、长按（右键）出会话清单；列表页「已开 N」可逐个/批量关闭；**上限 4**，第 5 个被拒绝并给可见反馈、已有会话一个都不丢。实现 `macos/Sources/HermesLink/MiniAppFullPage.swift:MiniAppFullPage` + `macos/Sources/HermesLink/MiniAppFloat.swift:MiniAppFloat` | **本 lane 实测（无 swift / 连不上 m1）**：`tools/check_feature_parity.py` 真表 `fails=0` —— M5-2 起判据升级为「行为可断言」：除代码符号外还核 `mac_test_anchor`，该行带 4 条测试锚点（`macos/Tests/HermesLinkTests/MiniAppFloatTests.swift` 的整页 `testEnterRendersFullPageWithBarAndTitle` / 浮窗 `testShrinkToFloatRendersFloatWindowAndNoPage` / 小球 `testSecondSessionRendersFullPageAndCollapsesFirstIntoBall` / 整页保持 `testRevealCollapsedSessionInFullModeStaysFullPage`）；先红①：临时把该行测试锚点指向不存在的符号 → `FAIL  miniapp_multi_session — mac 测试锚点符号找不到：macos/Tests/HermesLinkTests/MiniAppFloatTests.swift:testThisSymbolDoesNotExist fails=1`，还原后 PASS；`tools/check_feature_parity_test_anchor_test.py` **12/12**（合成树覆盖：坏测试符号 / 缺测试锚点 / 整页分支被删 / 测试锚点不在测试目录 / 多锚点其一坏）；`tools/check_token_usage.py` `token usage: 0 处裸色值/裸尺寸`；`tools/check_file_sizes.py` `file_sizes=2/2`（基线未调大）。**未就绪（reason：本 lane 无 swift、ssh m1 无法解析主机名）**：`swift test`（含新增 `MiniAppFloatTests` 8 条：整页/浮窗/回整页/小球角标/整页内切换不降级/全屏收顶栏/全屏态跨收起保持/上限不丢）与 `mac_gate` M0–M4、m1 `--miniapp-sessions-probe` 三段真机读数（打开 A→整页、再开 B→A 进小球可点、点回 A→整页标题 A）—— 待 m1 复跑 |
| 维护面板（mac，M-5） | 把 Android 的**维护仪表盘**在 mac 上做出来，**同一批指标行、同一聚合窗口、同一空态语义**：`MaintenanceDashboards.swift` 的 `MetricRow` 与 Android `data/Entities.kt:MetricEntity` 逐字段对应（`bucketMs/batteryPct/charging/pingP50Ms/reconnects/outboxPeak/webviewsRunning/firstRowsMs/rssMb`），15 分钟一桶、留 14 天、只在本机；两张卡 `BatteryChartCard`（电量趋势：卡头先给"现在多少 · 充/放电"、≥2 点才画线并给 >0.2h 的斜率，1 点说"等下一个 15 分钟样本"、0 点说"还没有样本"）与 `ConnectivityHeatmapCard`（7 天 × 96 格，分档照抄 `LATENCY_STEPS=[50,150,400,1000]`；`missing` 无数据 / `down` 连不上 / `latency0..3` 三态分开，空窗留空不插值）。数据走 mac 本机采集 `LocalMetrics.swift`（镜像 Android `Metrics.kt`：IOKit 电量 + 实时链路往返 p50），空态文案与 Android 同一批 key | m1 `swift test` **230/230**（新增 `MaintenanceDashboardsTests` 8 条：空态/单点/多点排序去 0 值/窗口/斜率阈值、分档边界 50/150/400/1000 与 >1000、`missing` vs `down`、672 格窗口形状、缺窗口不插值、`anyData`）；`mac_gate` M0–M4 全 PASS、`failed: 0`；`check_feature_parity` 真表 `fails=0`，扣 `maintenance_dash` waiver 的临时表该行 **PASS**（锚点为真符号）；m1 `--maintenance-probe` 实测：endpoint `https://gw.example.com:50191`、`rtt_samples=[136,37,34,31,34] p50=34ms`、`backfill=125` 桶（本机 `pmset -g log` 真值/真时间）；电量卡 `state=line now="80% · 充电中" window=1793963700000→1794567600000 n=126`，值序列含 `…79,76,76,71…70,41,80`（真放电段）、`slope=0.00%/h`；热力卡 `anyData=true cells=672 tiers={latency0=1,missing=671}`；空态实测：电量 `"还没有样本——开着 App 就会落下第一个。"`、热力 `"这个窗口还没有采样。"` |
| 远程桌面 · m4 | 同一份 noVNC 页，网关按 `?target=` 白名单路由（m1→5902、m4→5904）；m4 无公网 IPv6，链路是本机 websockify → ssh -L 5903 → Tailscale 100.86.72.93:5900。客户端第二格「远程桌面 · m4」 | 门禁 `gw/tests/vnc_target_test.py` **11/11**：两台握手后第一帧都是各自的 `RFB 003.889`，m1 的 URL 不带参数、未知 target 回落 m1；`tailscale ping` m4 **8ms 直连**、m1 342ms DERP(lax) |
| 远程桌面 · IPv6 直连入口 | 节点上报「手机公网 v6 + 中继端口」到 `/api/v1/vnc/announce`（300 s 心跳、900 s 过期）；`/api/v1/vnc/url` 多下发 `direct[]`（`ws`/`health`/`pin`）；客户端**实测**探针后择优，画面那条 WS 走 `?direct=wss://[v6]:8889/websockify`，页面仍由网关下发；直连一次都没连上时页面自动退回同源链路 | 单测 `gw/tests/vnc_direct_test.py` 24/24、`VncDirectParseTest` 4/4；m1 上报实测 `HTTP 200`（`supervisor.log`）、网关 `vnc announce` 落 `ws=wss://[2408:…]:8889/websockify pin=zA0+AVE…`；m1 websockify 换用网关叶子后 `[::1]:5902` 指纹 = `zA0+AVE/SeIFqAKyNcbWIcpUaq5S4kmbmTrOT7aJQjM=`；**手机侧直连画面待 owner 实测** |
| 远程桌面直连路由（mac，M-6） | 把 Android 的 **VNC 直连择优**在 mac 上做齐，口径一致：`macos/Sources/HermesLink/VncDirectRoute.swift:VncDirectRoute` 从 `/api/v1/vnc/url` 取 `direct[]`（`ws`/`health`/`pin`），**逐个探针**（同一条 TCP/TLS 路径真发 HTTPS GET `health`，2xx 才算通，TLS 只认下发的那张 pin —— 地址是 IP 字面量，主机名校验无意义），取第一条可达的 `ws`；单个候选抛错/超时按"这条不通"跳过，**不让整轮失败**。全部不可达或超出总预算 → 明确回退同源链路（交由页面现有语义处理，**不静默卡住**）。单条探针 2.5 s、一轮总预算 5 s；`pin` 随选中条目一起交出并登记进 `VncDirectRoute.acceptedPins()`（与 Android 同语义）；入口 `SettingsView.openDesktop` 选中就拼 `&direct=`，否则原样交网关票 | m1 `swift test` **238/238**（新增 `VncDirectRouteTests` 8 条：①首条可达即选且不再探 ②全不可达回退网关、空候选也回退 ③探针抛错跳过、超时跳过且不拖到 sleep 结束（<1 s）④pin 不丢并登记 ⑤解析丢掉缺 `ws`/`health` 的条目、空响应不崩）；`mac_gate` M0–M4 全 PASS、`failed: 0`；`check_feature_parity` 真表 `fails=0`，扣 `vnc` waiver 的临时表该行 **PASS**（锚点为真符号）；m1 `--vnc-route-probe`：真分配 `direct=0`（网关此刻无节点候选）→ `pick: fallback gateway elapsed=0ms`；直连可达（m1 中继回环真叶子）`reachable: direct device=m1-relay-loopback elapsed=107ms ws=wss://127.0.0.1:5902/websockify pin=zA0+AVE/SeIFqAKyNcbWIcpUaq5S4kmbmTrOT7aJQjM=`；不可达 `unreachable: link=gateway elapsed=5ms budget=5000ms` |
| 远程桌面直连腿落地（mac，#220 / M-220） | M-6 的择优逻辑**在真机上从未被采用**（页面遥测长期 `direct=false`，见 #216/#217）：两处 mac 侧缺口 —— ① `SettingsView.openDesktop` 只 `pick()` 后拼 `&direct=`，**从不先判本机有没有公网 IPv6**、也**从不把 `dev6`/`dev4` 交给页面**（Android `MiniApps.vncEntry` 两步都有）；② `WKWebView` 没有 TLS 挑战回调，直连那条 WS 的中继自签叶子（网关下发的 `direct[].pin`）不在系统根里 → 即使路由选中也会在 TLS 阶段被拒、只能退回网关。修：`VncDirectRoute.swift` 新增 `decide(allocation:device:)`+`pageURL(...)`（有公网 v6 才逐条探、`dev6`/`dev4` 恒带）+ `trustsWebViewLeaf(...)`；`MiniAppWeb.swift` 的 `WKNavigationDelegate` 认「本次分配登记过的直连叶子」放行（与 Android `MiniAppPins.accepts` 同口径）；本机网络事实由 `DeviceNet.swift`（`getifaddrs`，只读，`2000::/3`）算出 | 判据（先红后绿）：`macos/Tests/HermesLinkTests/VncDirectRouteTests.swift` 新增 4 条 —— ①有 v6 且候选可达 → 选直连并且 URL 带 `&direct=`+`&dev6=`+`&dev4=`；②无 v6 → **不探**、回退、URL 带空 `dev6`；③有 v6 但全不可达 → 回退但仍带网络事实；④登记过的直连叶子放行、未登记/空不放；加 `DeviceNetTests.swift` 6 条与反向自检（旧拼法必红，证明判据非恒绿）。**本机（Linux 沙箱）无 swift、`ssh m1` 不可解析主机名 → `swift build`/`swift test`、m1 `--vnc-route-probe` 真机读数为「未测」**；机器读数待协调者跑 `mac_gate` 与 `vnc_direct_route` |
| 聊天视口（反序布局） | 0.7.66：规则收敛成**单一真源** `docs/CHAT-SCROLL.md`（两态 TAIL/FREE、事件→动作表、六条不变量）＋ `ChatScrollModel`（纯 Kotlin）。删掉 `userScrolledAway`/`programmaticScroll`/`following`/`followArmed`/`followedSeq`/`tailSeq`/`initialJump` 七个标志位和 6 个各自滚动的 effect；滚动目标只在**执行时**从 `listState` 现取（空列表不再把"滚到尾"解释成"滚到 0"），回底落到真底（含 12dp 内边距） | 0.7.53–0.7.56 又补了三次同族根因：① `onOpened` 拿 0 当基线（首屏未到时整段历史算未读 →「↓123」）；② 一次性定位意图在空列表上静默作废（`ToTail` 等布局、`ToIndex` 挂 `pendingAnchor`）；③ `applyScroll` 闭包捕获组合期 `timeline`，加载更多后按旧下标算落点（跳新页顶部）。**0.7.65 起改成反序布局**（`reverseLayout = true` + 数据最新在前，照 Google Jetchat 示例，见 `docs/CHAT-SCROLL-REFERENCES.md`）：回底 = `scrollToItem(0)`，「加载更早」= 末尾追加、视口零位移，`pendingAnchor`/`anchorTo`/`awaitItemCount` 整块删除。`ChatScrollModelTest` **17/17**；`device_load_older` **9/9，漂移 0px**（正序时代修三轮：314→83→整页跳）；`device_tall_bubble` **4/4 全 0.00**、`device_unread_pill` 5/5、`device_catchup_poll` 3/3、`device_keyboard_scroll` 4/4；设备 `device_follow_anchor`（新行/流式/重连三种到达）**5/5**、`device_tall_bubble` **4/4**（四处帧差全 0.00）、`device_unread_pill` 11、`device_catchup_poll` 3、`device_client_at_order` 5/5 |
| 聊天回底（超高气泡） | 0.7.50：`userScrolledAway` 从**索引**判据改成**位置**判据（最后一项的底边 vs 视口底）。单条气泡高于视口时，索引判据恒为 false，用户停在长回答中部时没有回底入口 | `device_tall_bubble` **4/4**（原 3/4）；同批复验 `device_unread_pill` 11、`device_catchup_poll` 3、`device_client_at_order` 5/5 全绿（防"自己发消息也弹 ↓"回退） |
| 网关：一个安装一个 socket | 0.7.55：`hello` 按 `(device_id, client_id)` 关闭该安装更早的连接（close 4409），再登记新连接。重连会与旧连接重叠（手机 50s 静默后重拨，旧 TCP 半开、没有写就不会失败），两个 socket 同时处理同一批上行帧 —— 诊断里一条消息两行 `receipt persist` 就是这个。不同 `client_id` 的安装不互踢；60s 内顶掉 5 次只记 ERROR 不再关（防互踢风暴） | `app_socket_supersede_test` **10/10**（旧连接回 4409、诊断里该安装只剩一条、换 client_id 不互踢） |
| 视频 / 图片 / 文件投递（插件） | 0.7.56：插件此前有 `send_document`、`send_image_file`，**没有 `send_video`** —— 核心落到基类兜底，用户看到「⚠️ Couldn't deliver the video attachment.」（devbox 实测 `send_video fallback`），上传本身一直是好的。补 `send_video` 转发同一条上传路径，网关按扩展名记 `video/mp4` | `plugin_send_video_test` **7/7**（上传→落库 name/mime/size→`/m/` 取回字节一致） |
| 备份可恢复性 | 0.7.50：`backup.sh` 在 dump **前**取计数写 manifest（下限语义，dump 后取会领先归档一行）；`restore_drill.sh` / `backup_restore_test.py` 先用备份密钥 gpg 解密，再按 manifest 下限逐表比对 | `backup_restore_test.py` **14/14**（原红 3 条：密文直接喂 pg_restore）；`restore_drill.sh` messages/seq/profiles/devices/audit 五项均与 floor 一致 |
| 附件分片上传 / 断点续传（A-377，两端） | 大附件在拥塞链路上按 offset 续传：网关新增 `/api/v1/media/session`（POST 开/复用会话、GET 查偏移、PUT 发块，`sha256+total` 定位同一会话、会话落 `.uploads/`）；下载 `/m/{id}` 支持 `Range`（206 + Content-Range）。Android `GatewayApi.uploadMediaResumable` 逐块 PUT、断线查 offset 接着发、旧网关退回整包；`LinkMedia.downloadToFileWithResume` 落 `.part` 带 Range 续传；失败按 `MediaResume` 分类成可读原因；旧整包路径不变（H4） | 门禁 `attachment_resume`（壳 `ops/checks/attachment_resume.sh` → `gw/hermeslink_gateway/tests/attachment_resume_selftest.py`）：60 MB / 丢包模拟，H1 收 62914560 B、ratio **1.000**（<1.3）、sha256 一致；H2 关续传 ratio **1.900**（≥1.3，能判红）；H3 7 类可读原因；H4 旧路径在；`fails=0`。Android `MediaResumeTest` **9/9**（0 failures/0 errors）；`compileDebugKotlin` BUILD SUCCESSFUL |
| 上传链抖动收口（M-464，网关侧） | A-377 的续传逻辑本就在，但失败**没有唯一出口/归因**：现场（2026-11-27）带图发不出、app 只给「连接反复中断（5 次）」。补：①所有 media/upload 失败走**同一出口** `Gateway._media_fail`，`reason` 一律取自单一词表 `resume.UPLOAD_REASONS`（新增 `chain_superseded` 链被顶替 / `proxy_interrupted` 代理中断，超时/大小超限/未授权原本就有）；②分块被切断的 499 响应带回**断点 `offset`**（不必再查一次）；③落库后会话留 `done.json`（去掉 part 体）到 TTL —— 末块 ACK 丢失时重发同块/查状态拿回**同一个 `media_id`**（幂等，不产生第二份）；④`/api/v1/diagnostics.uploads_in_flight` 暴露在途进度（upload_id/offset/total/age_s）。app 侧埋点另立 M-465 | 门禁 `attachment_upload_resumable`（壳 `ops/checks/attachment_upload_resumable.sh` → `gw/hermeslink_gateway/tests/attachment_upload_resumable_selftest.py`，跑在真 handler 上造「上传到一半被切断」）：修前 **fails=16**（无 reason/offset/progress），修后 **fails=0**（27 项）；回归 `attachment_resume_selftest` fails=0、`media_upload_abort_selftest` fails=0 |
| mac 端附件上传中途「没了」（M-776，两端） | owner 2026-12-02：「mac 端怎么发不了附件了？附件上传一阵就没了」。根因两层：①mac 端只有整包 `POST /api/v1/media`，细链路上几十 MB 的附件一超时/被切断就整条丢（不是 UI 问题，是传输层没有断点续传）；②网关把「offset==total」（字节收齐）误判成 `done`，末块 ACK/`_store_media` 被切断时下一次 `begin` 会跳过这个已收齐未落库的会话、另开一个从 0 的新会话 —— 已收字节被搁浅，`uploads_in_flight` 也看不到它（`progress()` 同样按 `done` 过滤）。修：`resume.UploadSessions._find_incomplete` 改按 `not completed`（无 media_id）匹配，把半成品按 `offset==total` 交回，客户端 0 字节收尾块即落库成唯一 media；`progress()` 同口径（含 `done` 字段）；mac `GatewayAPI.uploadResumable` 分片 PUT + 断线查 offset 续传 + 旧网关退回整包，`attach()/pasteImage()` 改走它 | 门禁 `attachment_upload_resumable` 扩 R4（收齐未落库不丢）：修前 **fails=2**（`progress` 里看不到、re-begin 返回新 0 会话），修后 **fails=0**（31 项）；回归 `attachment_resume_selftest` fails=0、`media_upload_abort_selftest` fails=0。mac Swift 侧**未测**（本 lane 无 swift / 无 mac 靶，`swift test`、`mac_gate` 待协调者跑） |
| 网关在「链接被顶替」时丢弃在飞派发（M-463，网关侧） | owner 发 m1 的消息**间歇**发不出去、app 只给「连接反复中断（5 次）」；网关同一秒是 `node m1 reconnected; closing the superseded socket`。根因是 App→节点的**唯一派发出口**（`app.py:Gateway._deliver_to_node`，`handle_app_send` / 交接都走它）：旧码 `hub.get(node)` 取一次链再 `await link.send(deliver)`，这期间重连顶替掉那条 socket → 帧随旧 socket 丢（`send` 返 False）；而客户端幂等重试是同一 `msg_id` → 落成 duplicate、旧分支把 duplicate 一律当"已到过节点"**不再推**、还回 `delivered=true` —— 消息静默丢。修：①派发失败时**判断旧链是否已被顶替**（`hub.is_current`），顶替就**转移到当前链重推一次**（`_deliver_to_node` 重解析当前链），危险**只剩一次**且以"是否已交给当前链"（`hub.dispatched_on_current`，按 link generation 精确）判定 duplicate 是否重推；②失败在唯一出口打带 `reason=`（`superseded` 链被顶替 / `write_failed` 写失败 / `offline` 无活链）的日志并计入 `/api/v1/diagnostics.dispatch_failures`；③节点链抖动按节点计 60 分钟计数，经 `/api/v1/diagnostics.node_churn_60m` 暴露（`hub.churn_counts`），"某个节点开始抖"在 owner 撞上之前可见。「整点汇报」加行需治理仓 `ops/` 接线（本 lane 禁改）；app 侧原因文案另单 | 门禁 `dispatch_no_loss_on_supersede`（壳 `ops/checks/dispatch_no_loss_on_supersede.sh` → `gw/hermeslink_gateway/tests/dispatch_no_loss_on_supersede_selftest.py`，真 `Gateway.handle_app_send` + 两条模拟链造「派发在飞时被新链顶替」）：修前 **fails=6**（重试被 duplicate 吞、新链收不到、无归因/无 churn），修后 **fails=0**（15 项）；回归 `plugin_send_delivery_result_test` fails=0、`handoff_signal_test` 12/12、`handoff_model_switch_test` fails=0 |
| 通知栏直回 | 0.7.50：「通知带 Reply 动作」改问 `dumpsys notification`（动作按钮要行展开才存在，分组折叠时 shade dump 里根本没有）；门禁开场先清栏，避免历史探针遗留的 31 条通知把本次这条埋进分组 | `device_remote_input` **4/4**（原 0/4） |
| 流式门禁 | 假 Adapter 补 `msg_id`：`_broadcast_stream` 传 msg_id，旧签名每次 submit 抛 TypeError 被内部 `except` 吞掉，帧数恒为 0 | `stream_buffer_test` **9/9**、`stream_guard_test` **6/6**（原 2 红 / 3 红） |
| 聊天滚动（mac） | 0.6.2：位置记忆、贴底、跳动次数、历史中段往返；`ChatScroller` 单一所有者；0.6.3 加渲染窗口 400 行（锚点/搜索目标强制留在窗口内） | `tools/mac/scroll_suite.py` A–E 5/5；`swift test` 77/77 |
| 更新气泡四态（两端） | 0.6.2：可更新 / 下载中（百分比+字节+来源）/ 已下载 / 失败（重试 n/3） | `tools/check_update_states.py` → `update_states=4/4  reuse=hit`；Android 单测 308/308 |
| 滚动时效基准（mac） | `HermesLink --bench-scroll <node/profile> [--synthetic N] [--window N]`；`--window` 与 `ChatView` 共用 `ChatListModel.renderWindow` | 0.6.3 渲染窗口 400：1200 行 顶→底 **69.8ms**（窗口外 149.0ms）、400 行 66.5ms；底→顶 32.9 / 36.0ms |
| 智能交接（两端） | 0.6.2：网关驱动、客户端只认领与显示；mac 新增状态镜像/四态横幅/设置页（开关 + 按节点模型） | mac `--selftest --handoff` 5/5；`--handoff-live` 配置回读一致；swift test 57/57 |
| 文本附件预览（两端） | 0.6.2：md 格式化（可切源码）、csv 表格、源码高亮、行号；二进制/未知类型仍走系统应用 | Android 单测 302/302 + 模拟器三张截图；mac 单测 57/57 + `--render-text` 三张 |
| 协议单一真源 | `protocol/protocol.json` → 生成 Kotlin/Swift/Python 三端类型；**46 帧 + 5 HTTP 端点、52 个 fixture 三端往返一致**；两端出站 `hello`/`subscribe` 与入站 `message`、`app-version` 已改用生成类型 | `tools/check_protocol_parity.py`、Kotlin/Swift fixture 测试、`release.sh` 门禁 |
| 发布链路 | `VERSION`/`BUILD` 单一真源、两端同号、增量补丁、发布前五道门、publish 拒绝版本不符的包 | `tools/release-all.sh`、`tools/check_version_parity.py`、`VERSION-LOG.tsv` |
| 仓库卫生 | `desktop/` 已移出、运行期日志不入库、个人账号占位化 | `docs/REPO-HYGIENE.md` |
| 结构（mac/Android） | `AppState` 649 行（+Send/Handoff/Frames 三块）、`Link.kt` 3337 行（小程序清单已切出）；棘轮只许变小 | `tools/check_file_sizes.py` → `file_sizes=2/2` |
| 多端设计 token | Android `ui/DesignTokens.kt` 是唯一真源，mac `DesignTokens.swift` 逐项镜像（行高/间距/圆角/字号） | `tools/check_design_tokens.py` → `tokens=19/19`（mac 多出任何一项也报红） |
| 重复气泡（数据层） | 库里「同 base msg_id + 方向 + 文本 + 媒体」的组数为 0；两端渲染层也各自折叠 | `tools/check_duplicate_bubbles.py` → `dup_groups=0`；备份表 `messages_dup_backup_20261030` |

---

## 门禁扫描（0.7.65，2026-11-03 04:22 起，91 条）

全量扫完：**11 条红**。其中已确认是**门禁读法**、已修并复跑转绿：
`device_chat_dates`（日期分隔按 XML 顺序读反，改按 y）、`device_reply_order`（同上）、
`plugin_send_video_test`（媒体按 sha256 去重会沿用首次上传的文件名，改按 caption 认领）。

逐条复跑后的定性（0.7.66，2026-11-03 06:20）：

| 门禁 | 复跑读数 | 定性 |
|---|---|---|
| `device_approval_shade` | 10/13，仍是 `notification actions=0` | **真问题**：只读卡片的通知没有 approve 动作（`Notify.kt` 的 `readonly && session_key && allowChoice` 三条件之一没成立）。待查 app 收到的 meta |
| `device_receipts` | 6/7，只有"delivered 后显示一个勾"那一刻仍是 ⏱，下一步已 ✓✓ | 取样类（回执晚一拍） |
| `device_list` | 2 红：「本机」徽标、组头计数 `页 None / 服务端 8` | 待查（徽标与组头文案在反序/新驱动下没读到） |
| `device_typewriter` | 6/7，0.7.66 复跑仍是 6/7 | 稳定少一条，需单独看是哪条（不是随机取样） |
| `device_client_at_order` | 2/5，顺序已正确（`[0..9]`），但首两次 dump 为空 | 取样类：门禁自己的 dump 空读取 |
| `device_follow_anchor` | 4/5，plain message 未在 3.5s 内上屏 | **真问题，已定位到网关侧证据**：网关日志 `node … -> app: profile=… seq=61752 -> 1 client(s)`（送达了 1 个客户端），但 4 秒后界面仍只有旧的 8 行。复现脚本 `gw/tests/probe_live_merge.py`（8 行短会话 + 深链打开 + 发 1 条）。**判别结果**：重开会话后 P9 出现 → 帧已经落库，是**深链打开的那个会话没有把 live 帧反映到界面**（点击进入则正常，`device_unread_pill` 就是点击进入的，live 帧能计数）。疑点：深链路径没有像点击路径那样设置 `Link.openProfile/openNode`，界面按另一套上下文在读消息。
「缺 node 导致分桶错」已排除（网关三处 message 帧都带 node）。想用"停网关后离线重开"判别 Room 里有没有那行，
**判别失败**：深链打开的会话在离线状态下整屏为空（连已有的 Q0..Q7 都不显示），说明这条路径本身依赖在线解析，
不能用来证明 Room 内容。下一步改为在 socket 帧处理加一行 DebugLog（收到帧 / 列表长度），随下一版带出。

**已修（2026-11-03 07:10）—— subscribe 触发全量重放**：网关把 `hello` 与 `subscribe` 合在一个分支，
两者都调用 `_replay_for_app(since_seq)`；而 subscribe 帧不带游标 → `since_seq` 恒为 0 →
每次联系人刷新都把 **69 个会话各重放最新 50 条**。这就是「聊天窗狂刷」和「live 消息晚几秒才上屏」
（被重放洪峰挤在后面）的共同根因。改成只有 `hello` 回放。
读数：`probe_live_merge` 的 `after` 从「没有 P9」变成「立即有 P9」；`device_follow_anchor` **4/5 → 5/5**；
`device_client_at_order` **2/5 → 5/5**；`device_typewriter` **6/7 → 7/7**；`device_receipts` 转绿；
`device_approval_shade` **10/13 → 13/13**（原来缺的通知动作是被重放洪峰挤掉的）。
同时 app 侧加了代际校验（同一安装曾一分钟开出三个 cid）与 `rx op/profile/node/seq` 日志。

**0.7.67（内部诊断版，未发布）实测的矛盾（2026-11-03 06:46）**：
- app 侧：`socket open` 06:46:12.894 → `linked (hello.ack)` 06:46:13.544；对新包发送的消息**没有任何 `rx message` 行**；
- 网关侧：同一时段**没有对应的 `app hello` 记录**（窗口里第一条 hello 是 06:46:34 重开那次），
  但 06:46:21 的投递写着 `-> 1 client(s)`。
两边对不上 ⇒ 接下来不要再猜链路，**用网关侧 "哪条连接、哪个 client、什么时候建的" 与 app 侧的 socket 一一对齐**：
在 hello 处打印 `id(ws)`（或连接序号）+ client_id，在投递处打印接收方的 id，就能看出这条帧发给了谁。

**logcat 抓到的两条新事实（2026-11-03 06:27）**：
1. 每次收到普通消息帧都打印 `parseMessage: 行不符合契约，回退逐键读取 op=`，keys 里字段齐全
   —— 说明**契约（生成类型）那条路对所有消息都失效，全部走逐键回退**。单独记一笔，属契约漂移。
2. 缺 `frame: op=message seq=…` 这行 ⇒ `upsert()` 没被调用 ⇒ 该帧要么没到，要么在到达前被别处吞掉
   （去重那条会打 `duplicate dropped`，也没有）。下一步在 socket 读循环里给**每一条**非 ping 帧
   打一行 op+profile+seq，这是唯一能定位"到没到"的读数。

**已修（2026-11-03 11:00）—— 契约解析全线回退**：不是契约漂移，是**空串被判成缺字段**。网关对纯媒体消息发
`"text": ""`，而生成的 Kotlin 解析用 `Proto.str()`（空串 → null）去判必填 → `missing text` → 整条走逐键回退。
证据：库里 6 小时内 6 条空文本消息，`seq=63895` 的创建时间 01:15:44Z 与 logcat 第一条告警 09:15:44 分秒对齐。
修法：生成器为必填 string/literal/enum 发 `Proto.reqStr()`（只判缺席、允许空串），回退日志补上两条路各自的异常。
读数：新增 `MessageFrameLiveShapeTest`（含空文本帧）改前红、改后 **3/3**；Python `_req()` 与 Swift Codable 本来就不折叠空串。

**已修（2026-11-03 11:00）—— `update.check_failed: link not configured`**：`MainActivity.onCreate` 的升级预下载
在 `Link.start()` 建 api 之前就跑，冷启动必记一条假故障。改为 `Link.awaitApi(8s)` 后再查；冷启动实测该条 **0 次**。

**新发现（2026-11-03 11:40，全量扫描中）—— 慢客户端会反压节点摄入**：`device_cold_start_long_chat`
种子 100 条只落库 9 条（`rows=9`）。网关日志同一 node 的消息间隔从 30ms 塌到 1–2s/条，而客户端并没有丢帧 ——
`broadcast()` 在**节点摄入路径上顺序 await 每个 app 客户端的 `send()`**（`app.py:570-579`），
`AppClient.send` 又直接 await `ws.send_str`（`app.py:101-112`）：任何一个慢客户端（模拟器、后台手机、
大历史重渲染）都会把整条节点链路拖慢，表现为"消息延迟上屏 / 一批种子只进来几条"。
修法（待做，需重启网关）：每个 app 客户端一条有界队列 + 独立 writer 协程，入队非阻塞、满了丢最旧并计数；
摄入路径永不 await 客户端 I/O。判据：同一批 100 条种子在客户端不消费时也能在 1s 内全部落库。

**已定性（2026-11-03 11:18）—— `device_list` 18/19「被吊销的设备从列表消失」**：不是产品问题。夹具把访客设备
写死叫 `GateTest-7`（网关用 hello 的 model 当行标签），库里躺着两条 11-02 崩掉运行留下的同名行，判据命中的是
**别人的行**。修法：名字带时间戳（每轮唯一）+ `main()` 开头清 `model LIKE 'GateTest-%'` + `finally` 删自己那台。
读数：**19/19**（改前 18/19，连续两次复现同样的红）。残留的两条旧行已备份后删除（`~/.hermes/cache/scratch/device_fixture_backup_20261103.csv`）。
| `device_links` | select-text | 长期 flaky（交接里早有记录） |

已知系统性原因：**反序布局下 uiautomator 的 XML 树序是自下而上**，所有"按行号比先后"的判据都会读反。
驱动器 `app/tools/emu_ui.py::texts()` 已改为按 (y, x) 输出，之后写的判据按视觉顺序即可。

---

## 未实现（明确还欠着）

| 项 | 现状 | 卡在哪 |
|---|---|---|
| 远程桌面帧率 | 实测 8.5 fps（1920×1200，ZRLE）：手机解码仅 2.8ms/帧、链路 RTT 1.8ms、带宽约 2.7 Mbps —— 都不是瓶颈 | macOS 屏幕共享服务端本身只出这个帧率；换编码器等于引入第三方协议，与自托管要求冲突 |
| 远程桌面改分辨率 | `canResize=false`：苹果服务端不支持 RFB 的 ExtendedDesktopSize | 只能改 m1 的显示模式（`~/bin/hldisplay set WxH`，见下） |
| **iOS 客户端** | 无 | 可复用 `macos/` 的 Swift 层；协议类型已能直接生成（`gen_protocol.py` 加一个目标即可），缺的是工程与签名流程 |
| **Windows / Linux 客户端** | 无 | 需要先决定要不要开客户端（Compose Desktop 已归档）；不是补个模块的事 |
| **指纹解锁** | 未做 | 等你一句话：替代 PIN 还是 PIN 之外的快捷方式 |
| **主 app token 轮换** | 未做 | 需所有设备升到 0.4.28+ 且全部走设备身份；目前 `Mario_12_2_5G` 还在 0.4.48 |
| **网关 ~200 rps 串行点** | 未定位 | `py-spy` 需要 sudo（`ptrace_scope=1`） |
| **macOS 通知里的 App 图标** | 未验证 | `.app` 已带 `AppIcon.icns`，但无法截图确认；需你实际看一眼 |
| **`infra` 小程序数据区空白** | 未修 | 页面自身的 WebView 兼容问题，不在客户端 |

---

## 已放弃（别再提）

| 方案 | 为什么 |
|---|---|
| Flutter 写 macOS 客户端 | 原生体验与 iOS 复用都更好，已选 Swift/SwiftUI |
| 继续维护 Compose Desktop 客户端 | 已归档（`archive/hermeslink-legacy-*`），macOS 由 `macos/` 取代 |
| 第三方聊天 UI 库（`exyte/Chat`、MessageKit、Stream Chat） | 前两个只支持 iOS/UIKit，第三个绑云后端，违反自托管 |
| Matrix 作为协议 | 2026-10-20 实证否决（见 `docs/history/PLAN-v0.5-design.md`） |
| 只走 Cloudflare 域名 | 墙内慢/不稳；改为双通道（`*.d.` 直连 + `*.` 公信） |
| 共享 app token | 改为一台设备一张凭据；只放宽判据，不重新签发共享 token |
| Lynx 作为多端方案 | 只有 Android 有，另外四端要么各移植引擎要么没有；已于 2026-10-30 整块移除（依赖、引擎、R8 规则、许可条目、原生小程序） |
