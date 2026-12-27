# 聊天列表：先看业界怎么做（参考评审）

**这份文件支撑什么决策**：聊天列表要不要继续在"正序 + 主动滚到底"上加补丁，还是迁到
反序布局。结论：**迁**。依据是官方示例的现成做法，不是我们再推理一遍。

## 参考实现（一手来源）

| 来源 | 做法 | 出处 |
|---|---|---|
| **Google 官方 Compose 示例 Jetchat**（聊天场景就是为这个写的） | `LazyColumn(reverseLayout = true)`，数据**最新在前**（index 0 = 视觉底部 = 最新一条）；回底 = `scrollState.animateScrollToItem(0)`；"是否在底部" = `firstVisibleItemIndex == 0 && firstVisibleItemScrollOffset > 阈值` | `android/compose-samples` → `Jetchat/.../conversation/Conversation.kt`，`Messages()` 里 460（`reverseLayout = true`）、505–508（判据）、519（回底） |
| Android 平台（RecyclerView 时代至今） | `LinearLayoutManager.stackFromEnd = true` + 反向数据；Telegram / Signal / Element 的消息列表都是这个形态 | RecyclerView 的 chat 场景通用做法 |
| 我们这个仓库 | **正序（最旧在前）+ 每次主动 `scrollToItem(total-1, MAX)`** | `ChatScreen.kt` 的 `applyScroll` / `anchorTo` |

## 为什么正序是我们的根本问题

正序布局里，"贴底"和"头部插入"都得自己维护：

- 新行到达 → 算目标下标 → 动画 → 还要补内边距；
- 「加载更多」把 200 条插在头部 → `LazyColumn` 按下标记忆位置 → 必须记锚点（seq + 像素偏移）
  再锚回来，而插入的行**还没被测量**，落点只是估算（本项目实测：差 314px → 83px → 偶发整页跳）。

反序布局里这两件事消失：

- **贴底是布局性质**：index 0 在底部，不需要"滚到尾"，也就不需要"是否在尾部"的状态机；
- **加载更多是追加**：更早的消息追加到列表**末尾**（视觉顶部），已渲染部分的下标不变，视口零位移，
  锚点机制整块可以删（`pendingAnchor` / `anchorTo` 的多轮校正 / `awaitItemCount`）。

## 迁移方案（一个 story）

1. 渲染数据 `renderRows = timeline.asReversed()`（最新在前），key 不变；
2. `LazyColumn(reverseLayout = true)`；「加载更早」作为**最后一项**（视觉顶部）；
3. "是否在底部"改用 Jetchat 判据：`firstVisibleItemIndex == 0 && firstVisibleItemScrollOffset <= tol`；
4. `ToTail` → `scrollToItem(0)`；`ToIndex(seq)` → `renderRows` 里的下标；
5. 删除：`pendingAnchor`、`anchorTo`、`awaitItemCount`、`tailDistancePx` 的"最后一项底边"版本；
6. 保留：`ChatScrollModel` 两态（TAIL/FREE）、`↓N` 计数、拖拽期间不自动滚；
7. 已知残余（Jetchat 也没处理）：**用户在读历史时**新消息插到 index 0 会顶一下视口。做法是记
   "第一个可见项的 key + offset"，在 FREE 下新行到达后按 key 锚回（比现在少一半代码，因为只处理
   尾部插入，不处理头部插入）。

## 验收（沿用现有门禁，判据按新布局重写）

`device_load_older`（点击后零位移，不再是"≤1 行"）、`device_follow_anchor`（新行/流式/重连）、
`device_tall_bubble`（超高气泡回底）、`device_unread_pill`（↓N）、`device_catchup_poll`、
`device_client_at_order`、`device_keyboard_scroll`（IME 期间不跳）、`device_chat_dates`（日期分隔随反序）。
