# Profile 详情页（点聊天标题栏进入）

**支撑什么决策**：这条会话现在是什么状态、要不要交接、要换成哪个模型、它带过哪些附件。
**完成定义**：点标题栏进入独立页面，四段内容全部来自服务端真相；交接与换模型都复用已有端点；
附件按服务端记录分类分页。**明确不做**：清空会话、任何设置项（设置页的事不在这个页面重做）。

## 页面结构（从上到下四段）

1. **身份（只读）**：profile 作标题；node 作副行/chip（同名 `default` 在 5 台 node 上都有，
   只显示 profile 等于没说对象是谁）；右侧最近活动时间。
2. **状态（只读卡片）**：当前模型 + 提供商 + **上报时间**；当前 run 状态；发送队列与未读数。
3. **动作（一行一个，整行可点，右侧显示当前值）**：
   - 切换模型（右侧显示当前模型）→ 二级页列节点上报的模型 → 选中后**发一条 `/model <id>` 消息**
   - 立即交接（红色、与上面留间距）→ 二次确认 → 复用 `handoff.progress` 四步，不另写状态机
     - **主动交接，不是告警的附属品**：用户点了就该跑，**不要求**这一对先有上下文告警
       （告警是智能交接的触发条件）。网关 `POST /api/v1/handoff/start {manual:true}` 先把这一对
       置 pending 再走同一个 CAS，两台设备同时点仍只有一台抢到。
     - 唯一禁用条件：交接已经在跑（本机 `handoffStep` 有值，或服务端 `handoff_state == "running"`）。
       助手正在干活**不拦**——序列第一步本来就是 stop，文案改为「会先停掉助手当前这一轮」。
     - 页面一打开就用 `GET /api/v1/chats/…` 的 `handoff_state` 对齐（`Link.applyHandoffState`）：
       广播只发给当时订阅了这一对的设备，冷启动那台收不到，不能靠"我收到过没有"。
   - 取证（诊断）→ 收件人是网关声明的 `maintenance_node`
   - 低频危险动作收进右上角「更多」
4. **附件（服务端来源，不是本机缓存）**：四个 tab —— 图片 / 视频 / 文档 / **压缩包（单列）**，
   每个 tab 带计数，网格 + 懒加载（每页 60），点开走已有查看器。

## 数据契约

新增一个聚合端点，避免客户端打三个接口再拼（拼出来的数字必然不同步）：

```
GET /api/v1/chats/{node}/{profile}
{ "node": "...", "profile": "...",
  "online": true, "last_seen": "...",
  "model": {"id": "...", "provider": "...", "fetched_at": 1793...},
  "run": {"state": "running|idle", "since": "..."},
  "handoff_state": "pending|running|resolved|null",
  "counts": {"unread": 0, "outbox": 0,
             "attachments": {"image": 12, "video": 3, "document": 8, "archive": 2}} }
```

- `model` 取自节点上报的 `/api/v1/models`；**过期就带上 `fetched_at`**，前端显示「最后上报 N 分钟前」，
  不允许静默展示旧值。
- 附件计数来自 `messages.attachments` / media 记录，**不是** `cache/` 目录（每台设备不同，
  那个数字只会制造"两台 client 读到两个都对的数量"）。

## 附件分类判据（跨端同一份）

扩展名优先于 MIME（`application/octet-stream` 不能把 `.md` 判成文档外的类别）。四个桶：

| 桶 | 扩展名 |
|---|---|
| 图片 | jpg jpeg png gif webp heic |
| 视频 | mp4 mov m4v webm |
| 压缩包 | zip rar 7z tar gz tgz bz2 xz |
| 文档 | 其余非二进制白名单（md txt pdf docx xlsx pptx csv json …） |

两端（Android / macOS）各写一组同批样例断言，保证同一输入同一答案。

## 分页与空状态

- 时间倒序，每页 60；滚动到底再拉；缩略图用已有 media URL，命中本地缓存就直接用。
- 视频先拿时长/首帧元数据，没有元数据就不要先画黑块。
- 空状态三种，文案不同：**真的没有** / **还没加载完** / **离线（显示缓存快照 + 时间戳）**。

## Story 与门禁

| Story | 完成判据（可复跑） |
|---|---|
| S1 聚合端点 + 身份/状态两段 | `curl /api/v1/chats/m4/default` 字段齐全；模型过期时返回 `fetched_at` 且前端显示"最后上报 N 分钟前" |
| S2 动作区（交接 / 换模型 / 取证） | 交接走 `handoff/start` 且 `handoff.progress` 四步全到；换模型后节点回 `models` 帧里当前值变化；两动作都先弹确认 |
| S3 附件四桶 + 分页 | 同一会话在 Android 与 macOS 上四个计数一致；`.zip` 落在压缩包桶；翻到第 2 页不重复不丢 |
| S4 空状态与离线 | 断网进入页面显示"离线 + 快照时间"，不显示"无附件" |

## 复用而不是新建

- 交接：`POST /api/v1/handoff/start`（CAS 认领）+ `handoff.progress`
- 换模型：作为一条普通消息发 `/model <id>`（已有 slash 命令生命周期）
- 取证：已有诊断通道 + `maintenance_node`
- 附件：已有 `/api/v1/media*` 与查看器

**不为这个页面新增任何服务端语义**；只新增一个只读聚合端点。

## 实现现状（2026-11-01）

- **S1 网关**：`GET /api/v1/chats/{node}/{profile}` 已上线，返回
  `node/profile/online/last_seen/last_seq/read_seq/model{providers,fetched_at}/counts.attachments{四桶}`。
  门禁 `gw/tests/chat_detail_test.py` **14/14**（401 / 404 / 字段 / 四桶之和 == 库里附件条目数 / 12 条桶判据）。
- **S2 客户端（Android）**：独立路由 `profile/{node}/{profile}`，聊天标题栏点入；身份 / 状态 / 动作 / 附件四段；
  换模型二级页取节点上报目录，选中后发 `/model <id>`；交接走 `handoff/start` 认领（行内跟随 `handoff.progress`）；
  取证走维护 agent；换模型与交接都先弹二次确认。
  实测（模拟器 0.7.27-verify/330）：`node-1/default` 显示 77/0/24/0、`smart-auto`、目录 `17 min ago`；
  临时会话上 `/model probe-model-b` 到达节点（`DELIVER` 帧 + `messages.seq=36794`）、`POST /handoff/start 200`。

**与设计的偏差（有意，不是欠账）**

1. `model` 里没有「当前模型 id」：当前模型取自这条会话最近一张 `/model` 卡片
   （`payload.current_model` / `current_provider`）。没有卡片就显示「未知（发 /model 查看）」。
   `/model` 只作用于当前会话、`config.yaml` 不变，所以不能拿节点配置的默认模型冒充会话当前模型。
   **根治方向**：插件在 `models` 帧里补会话级 `current`（要重启 5 台节点）。
2. `run` / 未读 / 发送队列取实时帧（`Link.isTyping` / `unreadCounts` / outbox），不进 REST：
   运行状态在 REST 往返期间就会变，渲染出来必然是旧值。

**组件版本（2026-11-01 owner 提的补充）**

页面在「状态」和「动作」之间加一张只读卡：`Hermes` 核心版本 + `HermesLink 插件` 版本。
两个来源都必须是节点自报，不许猜：
- 插件的 `agent_version` 一直是插件版本（`<plugin.yaml>+<adapter.py 哈希前 8 位>`），核心版本以前**没人上报**
  —— 这次插件在 `hello` 里加了 `hermes_version`（`hermes --version` 解析，懒取缓存）与显式的 `plugin_version`；
- 网关把它落 `nodes.hermes_version/plugin_version`（`schema.sql` 里幂等 ADD COLUMN）；
- `plugin_expected` 是**已下发批次**的版本（下发流程 `tools/deploy_plugin_all.sh` / `sync-plugin.sh` 落
  `~/.hermes/hermeslink-plugin-expected`，网关只读，A-424）——不再实时哈希开发主仓，所以未下发的 lane 合并
  不会抬期望值。自报与期望都非空且不同 = 这台节点的插件落后，页面直接写「可升级——网关上是 X」；没下发记录时
  期望为空串，不亮提示。
- 自报取自**实际加载的插件代码**（`plugin/hermeslink/version.py`），并随每次心跳上报；`reload-plugins` 后
  adapter 立刻重报，不再滞后一版（A-424）。
- 核心版本带 `.dirty` 时提示「该节点有未提交的本地补丁」：升级前要人判断（网关宿主就是这种状态）。
- 老插件不上报时显示「未上报」，不编造、也不把空值当成"落后"。

**S3 / S4 也已落地（2026-11-01）**

- 附件列表端点 `GET /api/v1/chats/{node}/{profile}/attachments?bucket=&limit=&cursor=`：
  桶判据与计数共用 `_attach_bucket`（同一份判据只能有一份），游标是 `seq:index`（裸 seq 会在
  一条消息带多个附件时漏/重），畸形参数一律 400。门禁 `chat_detail_test.py` 翻完 image 77 条（16 页）、
  document 24 条（5 页），`(seq,index)` 零重复、页总数 == 计数。
- 客户端：四桶 tab 带计数、每页 60、「加载更多」；图片进 `ImageViewerDialog`，文本类进
  `TextPreviewDialog`，其余走 `openExternally`（与聊天气泡同一条路）。
- 空状态三种分开：加载中 / 真的没有 / 离线只显示快照计数；最近一次成功读数落本机快照
  （`ProfileSnapshot`），断网时标「离线快照 · N 分钟前」，不把"没连上"画成"没有附件"。
