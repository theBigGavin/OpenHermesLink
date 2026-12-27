# mac 迭代 1：从「能看」到「能干活」（4 个 story）

依据：`docs/audit/MAC-VS-ANDROID-GAP.md`（54 项：27 追平 / 13 部分 / 13 缺失）。
基线端是 Android；数值只能取自 `DesignTokens.swift`（`tools/check_design_tokens.py` 逐项对账）。

四条都是「有端点、有 Android 实现、mac 缺入口」的形状，所以不新增服务端语义 —— 谁要是为了
它们改网关，先停下来问：那说明找错了落点。

## M1 · 通知里能直接回、直接批准（半天）

**为什么第一个**：它是唯一「缺了会让 agent 干等人」的能力。

- 代码：`macos/Sources/HermesLink/Notifier.swift` 注册 `UNNotificationCategory`（`reply` 带
  `UNTextInputNotificationAction`、`approve`/`deny` 各一个普通 action），`HermesLinkApp.swift`
  的 delegate 实现 `didReceive` → 复用现有 `send()` 与 `resolveCard()`。
- 门禁（可复跑）：`swift test` 新增 `NotificationActionTests`：category 注册后
  `UNNotificationCategory` 里确有 3 个 action，且 reply 的 input 能取到文本；handler 分派到
  `send(text:)` / `resolveCard(choice:)`（用假实现断言调用参数）。
- 验收读数：`NotificationActionTests N/N` + 一条真通知在 m1 上回复成功（需 owner 在场，一条横幅）。

## M2 · 发送队列落盘 + 撤回入口（1 天）

**为什么第二个**：宽限窗已经写好了，但关窗即丢；没有入口则每条都白等 10 s。

- 代码：`AppState+Send.swift:94-191` 的 `sendTasks` 换成 SQLite `outbox` 表（`MessageStore`
  加表，schema 与 Android 同名同列）；气泡菜单接「撤回」与「立刻发送」，倒计时显示在气泡角标。
- 门禁：`OutboxStoreTests`（插入 → 重开进程 → 仍在且倒计时继续）+ `swift test` 里断言
  「撤回」删除行、「立刻发送」把 delay 归零并按原 seq 发出。
- 验收读数：`OutboxStoreTests N/N`；手测一次「发消息 → 立刻杀进程 → 重开 → 消息自动发出」。

## M3 · 会话详情页 S1–S4（1.5 天）

**为什么第三个**：它一次解锁换模型、主动交接、附件四桶三件事，而端点已经存在
（`GET /api/v1/chats/{node}/{profile}`）。

- 代码：新 `ProfileView.swift`（身份 → 状态 → 动作一行一个 → 附件），`GatewayAPI.chatDetail()`，
  `ChatView.swift:138` 标题点击进入。交接动作要二次确认且不与高频控件相邻。
- 门禁：`ProfileViewTests`（渲染四种空状态）+ AX 探针读段标题顺序。
- 验收读数：页面四段顺序断言通过；附件桶计数与网关 `count` 一致（同一分桶函数，客户端不重算）。

## M4 · 开新会话（半天）

**为什么带上来**：现在 mac 只能回已有会话，新节点的 profile 进不去 —— 这是「能不能用」级别。

- 代码：`ContentView.swift` 列表顶栏一个 sheet，取 `/api/v1/endpoints`（已在 `GatewayAPI.swift:361` 用过）。
- 门禁：`NewChatSheetTests`（空端点 / 一个节点多 profile / 选中后回调的 pair 正确）。
- 验收读数：`NewChatSheetTests N/N`。

## 收尾（一次性，不逐 story 跑）

- `swift test` 全绿 + `tools/check_design_tokens.py` + `tools/check_i18n_glossary.py`；
- 在 m1 上出包、装机、跑一遍 AX 探针读数；**发版前**才做一次全套。

## 不在本迭代（有据排后）

增量补丁（需重写 bzip2 解码）、小程序浮窗（3 天+）、存储清理页、远程桌面 IPv6 择优。
理由见差距报告第 3 节。
