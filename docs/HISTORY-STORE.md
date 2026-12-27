# 会话历史：存储与打开流程（两端共用契约）

**这份文件支撑什么决策**：历史怎么存、打开会话时谁先上屏、REST 对账能不能异步、两端凭什么算"同一套机制"。

## 现状（2026-10-31 实测）

| 端 | 存储 | 读数 | 问题 |
|---|---|---|---|
| Android | Room / SQLite，主键 `(node, profile, seq)`，索引 `(profile, seq)` | 打开聊天 = 一次索引查询 + 一次 REST 对账 | 首屏被 `seedHistory` 串行挡住（跳转等网络） |
| macOS | **单文件 JSON** `~/Library/Application Support/HermesLink/threads.json` | 596,696 B / 10 会话 / 689 条（每会话上限 400） | 保存是**全量重编码**（有变更时每 2 秒一次），读取是**全量解码**；无索引，取一页只能内存 filter |

结论：mac 不是"没有本地缓存"（早前判断错了），而是**用一个整包 JSON 当数据库**。会话数增长时，
读、写、合并三条路径都线性变慢 —— 这就是"历史越多越卡"的来源。

## 目标机制（两端同一条流程）

```
L0 内存 → L1 本地库（SQLite，同一 schema）→ L2 REST 对账（后台，不改视口）→ L3 socket 增量
```

1. **打开会话**：读 L1 最近一页 → 立刻上屏 + 锚定（有已读锚最后一条已读，否则锚最新）。
2. **后台对账**：`GET /api/v1/messages?limit=200` → 按 `seq` upsert（只更新可变字段、补新增行），
   **不重排、不移动滚动位置**；用户贴底时才跟随，否则只在底部显示"有新消息"。
3. **增量**：socket 帧走同一个 upsert 入口。
4. **裁剪**：每会话保留 400 条，SQLite 里是一条 `DELETE`，不再是重写整个文件。

真正需要等网络的只有三种：本地无缓存（首装/换机）、用户主动下拉刷新、跳到指定 seq。

## 表结构（两端必须一致）

```sql
messages(node TEXT, profile TEXT, seq INTEGER, direction TEXT, text TEXT, kind TEXT,
         media_url TEXT, reply_to TEXT, attachments_json TEXT, meta_json TEXT,
         created_at_ms INTEGER, client_at_ms INTEGER, delivered_at INTEGER,
         agent_read_at INTEGER, deleted INTEGER,
         PRIMARY KEY (node, profile, seq))
CREATE INDEX ix_profile_seq ON messages(profile, seq);
kv(key TEXT PRIMARY KEY, value INTEGER)   -- cursor / readSeq 两个游标分开存
```

mac 额外有三列 `msg_id` / `at` / `resolved_choice`（回复锚点、日期原串、卡片已答人），
`deleted` 只在 mac 侧单独成列（Android 从 meta 里读）。这些都是**申报过的**偏差，
`tools/check_history_contract.py` 会把未申报的新增列判红。

## 合并规则（两端一致）

- 同 `seq`：覆盖可变字段（`delivered_at` / `agent_read_at` / `meta_json` / `text` / `deleted`），**不新增行**；
- 新 `seq`：插入；
- 排序只按 `seq` 升序，任何一次对账都不得改变当前排序或滚动位置；
- `maxSeq`（最新）与 `readSeq`（已读）分开，不能互相推断。

## 门禁

- `macos/Tests/HermesLinkTests/MessageStoreTest.swift`：upsert 幂等 + 可变字段更新、分页（含 before）、裁剪、kv 持久化（4 例，m1 上 `swift test --filter MessageStoreTest`）。
- Android：Room 侧同语义（`data/Daos.kt` 的 upsert 与 `listByConversation`）。
- 待补：`tools/check_history_contract.py` 比对两端字段集合；两端各一份 fixture 回放；"断网打开已读过会话必须出内容"。

## 进度

- [x] mac：`MessageStore.swift`（SQLite，schema 如上）+ 4 例测试通过
- [x] mac：接进 `AppState`（`HistoryStore` 门面），替换 `ThreadCache` 的整包 JSON；
      启动按会话取页、保存按行 upsert + 裁剪；`threads.json` 一次性迁移后不再读写
      - 实测：headless `--perf` 跑一次后 `messages.sqlite` 生成，**731 行 / 10 会话**
        （`node-1/default` 313 行、`m4/default` 154 行…），WAL 1.07 MB
      - mac 全量单测 84/84 通过
- [x] Android：`initialJump` 从 `seedHistory` 解耦（0.7.19 / 308 已发布）
- [x] mac：`open()` 不再 await 网络 —— 有缓存直接渲染、没有就先用空列表，对账一律后台
- [x] 契约门禁 `tools/check_history_contract.py`（8/8）
- [x] 断网首屏：`HistoryStoreTest` 只调 `loadAll(store:)`、不构造任何 API 也能拿回消息
      （顺带发现：空库首次 loadAll 会触发 threads.json 迁移，测试里必须显式关掉）
- mac 全量单测 87/87
