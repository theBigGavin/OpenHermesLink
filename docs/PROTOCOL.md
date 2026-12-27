# 线上契约（protocol/）

**这份文件回答**：加一个字段 / 加一个帧要改哪里，以及为什么"三端各写一遍"这个做法被废掉了。

## 一句话

`protocol/protocol.json` 是唯一真源。改它 → `python3 tools/gen_protocol.py` → Kotlin、Swift、Python
三端代码一起变 → `python3 tools/check_protocol_parity.py` 证明三端读同一批字节得到同一结果。

## 为什么

macOS 端 0.4→0.5 期间踩过的坑，本质上都是**同一份契约有三份理解**：

| 症状 | 真实原因 |
|---|---|
| 收不到新消息 | `hello` 的 raw string 里 `\(sinceSeq)` 不插值，`since_seq` 永远 0 |
| 气泡里显示 `null` | `optString` 把 JSON null 变成字符串 `"null"` |
| 凭据"消失" | 手写 `init(from:)` 漏了 `certPins`，旧文件解不出来整个 Credentials 失败 |
| 阅读回执 409 循环 | 客户端没带 `node`，网关判不出是哪个节点 |
| 某端只收到部分字段 | 加字段时只改了网关和一个客户端 |

这些问题**无法**靠 code review 防住 —— 它们都是"少写一行"的错误。所以：让那行代码不由人写。

## 怎么改

```bash
# 1. 改契约（唯一要手改的地方）
vim protocol/protocol.json

# 2. 重新生成三端
python3 tools/gen_protocol.py

# 3. 加一个 fixture 证明新字段能被解析（可选但强烈建议）
vim protocol/fixtures/<frame>.json

# 4. 跑三端
./.venv/bin/python tools/check_protocol_parity.py     # Python 往返 + 契约校验 + 漂移
(cd app && ./gradlew :shared:test --tests '*ProtocolFixtureTest*')
ssh -p 6013 gavin@127.0.0.1 'cd ~/hermeslink/macos && swift test'
```

`release.sh` 里已经接了第 4 步的 Python 部分：**生成物与契约不同步，打不出包**。

## 类型语法（protocol.json 的 DSL）

| 写法 | 含义 |
|---|---|
| `string` `int` `long` `bool` | 标量 |
| `string?` | 可空（Kotlin `String?`、Swift `String?`、Python `None`） |
| `Attachment` / `Attachment?` | 引用 `types` 里的对象 |
| `Attachment[]` | 数组；**缺失时按空数组** |
| `Attachment[]?` | 可空数组；缺失时是 null —— 与空数组语义不同，网关据此判断要不要回补 |
| `enum(app,node)` | 字面量枚举 |
| `literal(hello)` | 必须等于该值（帧的 `op`） |

`types` 是共享结构（`Message`、`Attachment`、`Release`…），`frames` 是 WebSocket 帧，
`http` 是 HTTP 端点。生成器会把三者都变成强类型。

## 生成到哪

| 端 | 文件 | 形态 |
|---|---|---|
| Kotlin（Android / 任何 JVM 客户端） | `shared/src/main/kotlin/cd/hermes/hermeslink/protocol/Protocol.kt` | `object Proto` 内的 data class + `parse(Map)`/`toWire()` |
| Swift（macOS / 未来 iOS） | `macos/Sources/HermesLink/ProtocolGenerated.swift` | `enum Proto` 内的 `Codable` struct |
| Python（网关 / 插件） | `gw/hermeslink_gateway/protocol_generated.py` | dataclass + `from_dict`/`to_dict` |

三端类型都嵌在 `Proto` 命名空间里，不与客户端已有的 `Message`/`Attachment` 撞名。

**Kotlin 侧刻意不引 JSON 库**：`shared/` 不能依赖 Android 或 org.json（它要在纯 JVM 里编译），
所以生成的解析器只吃 `Map<String, Any?>`，由宿主把 JSON 解成 Map。宿主用哪个库都行。

## 门禁怎么红

`tools/check_protocol_parity.py` 三件事，任一红即失败：

1. **漂移**：生成文件与 `protocol.json` 不一致（有人手改生成代码，或改完忘了生成）。
2. **契约**：fixture 里出现 schema 未声明的字段、缺必填字段、类型/枚举不符。
   *未知字段会报错* —— Kotlin/Swift 会静默忽略未知字段，只有这里能发现"网关加了字段、契约没加"。
3. **往返**：用生成的解析器读 fixture 再写回，必须逐字段相同。

同一批 fixture 也在 Kotlin（`ProtocolFixtureTest`）和 Swift（`ProtocolFixtureTests`）里跑一遍，
三份实现对齐到同一组字节。

## 覆盖范围

契约现在覆盖 **46 个帧 + 5 个 HTTP 端点**，每个都有 fixture，三端各跑一遍往返：

- 握手/心跳：`hello`（节点方向）、`hello.app`（客户端方向，同 op 两个变体）、`hello.ack`、
  `subscribe`、`ping`、`pong`、`auth.challenge`、`auth`、`auth.ok`、`device.revoked`

  > **两个方向的 `profiles` 形状不同，别混用**：节点 → 网关是**字符串数组** `["default"]`，
  > 客户端 → 网关是**对象数组** `[{"node":"…","profile":"…"}]`（客户端传字符串会被 fatal 拒绝）。
  > 给节点侧传对象不会被拒，网关会用 `str(p)` 落成一个名字叫 `{'node': …}` 的 profile
  > （2026-11-02 实测：演示环境因此多出三条幽灵会话）。
- 消息：`deliver`、`message`、`stream`、`ack`、`read`、`receipt`、`typing`、`pull`、`replay`、
  `message.deleted`
- 交互：`approval`/`approval.resolve`/`approval.resolved`、`card`/`card.resolve`/`card.resolved`、
  `card.choice`、`stop`/`stop.ack`、`audit`
- 运维：`presence`、`models`、`manifest`/`manifest.upsert`/`manifest.remove`、
  `handoff.*`、`relay.*`、`server.restarting`、`error`
- HTTP：`/api/v1/app-version`、`/endpoints`、`/send`、`/messages`、`/pairing/redeem`

客户端已经用生成类型的地方：`hello`/`subscribe`（两端出站帧）、`message` 入站解析（两端，
带逐键兜底）、`/api/v1/app-version`（两端）。其余 op 的处理函数仍按字典读键，但类型已就位，
迁移时不用再改契约。

## markdown 块树（M-429·阶段一）

markdown 的**解析口径收敛到服务端一份**（owner 2026-11-25 拍板方向 2）：网关把一条 agent 消息解析成
块树，随消息放在 **`meta.blocks`**（`meta` 是 `protocol.json` 里既有的 `any?` 字段），客户端只画不解析
（两端消费见 M-430）。形状、字段含义、表格列宽单位口径（CJK 字形算 2 单位）见
`protocol/markdown_blocks.json`，生成端 `gw/hermeslink_gateway/markdown_blocks.py`，判据
`gw/tests/markdown_blocks_test.py`（对齐两端共用的 `tools/markdown_fixtures/constructs.json`）与
`gw/tests/markdown_blocks_compat_test.py`（缺字段＝老客户端行为）。

为什么不进 `protocol.json`：那会重新生成 `shared/…/Protocol.kt` 与 `macos/…/ProtocolGenerated.swift` ——
而阶段一不碰两端（M-430 才消费）。放在既有的 `meta`（any?）里是**纯新增**：老客户端解析 meta 只读它
认识的键，未知的 `blocks` 被忽略，不影响渲染；缺 `meta.blocks` 就是老客户端行为（回退本地解析）。
与上面的附件上传同属"不进 protocol.json 的辅助契约"。

## 坑

## 附件分片上传 / 断点续传（A-377）

附件走的是**手写 HTTP**（`/api/v1/media*`），**不进 `protocol.json`**：它没有 WS 帧，且 `protocol.json`
目前只手握 5 个端点（app-version / endpoints / send / messages / pairing/redeem）。所以这节是这部分
唯一契约说明，改它要同时改 `gw/hermeslink_gateway/resume.py`、`app/…/MediaResume.kt` 与门禁
`gw/hermeslink_gateway/tests/attachment_resume_selftest.py`（三处 kind 词表必须一致）。

一条大附件在拥塞链路上分片上传、断点续传：

| 方法 | 路径 | 作用 |
|---|---|---|
| POST | `/api/v1/media`（旧） | 整包上传，**保持不变**（H4 兼容退化） |
| POST | `/api/v1/media/session` | 开/复用会话，体 `{sha256,total,name,content_type}`，回 `{upload_id,offset,total,…}` |
| GET | `/api/v1/media/session/{id}` | 查续传偏移（断线后用它接着发） |
| PUT | `/api/v1/media/session/{id}` | 发一块，头 `X-Offset: <start>`（或 `Content-Range`）；末块落库后回整包同款 `{ok,media_id,…}` |
| GET | `/m/{id}` | 下载；带 `Range: bytes=<start>-` 回 `206 + Content-Range`，不带回整包 `200`（`Accept-Ranges: bytes`） |

续传靠 **`sha256 + total` 定位同一个会话**：前一次断在 30%，下一次 `begin` 直接拿到 30% 的 offset，
只补 70%。会话落在**媒体目录的同级** `<media>-uploads/<upload_id>/`（`part` + `meta.json`；不进媒体
目录本身——那里会被保留/孤儿脚本 glob 成一个孤立文件），网关重启不丢。
落库前的整包 sha256 校验在 `resume.finish`，与旧路径共用 `_store_media` 去重/落库。

失败要**分类**（不许只回「失败」）：网关在错误体给 `reason`，客户端 `MediaResume.classify` 认同一批
kind —— `rate_limited` / `packet_loss` / `chain_superseded`（链被新连接顶替）/ `proxy_interrupted`
（网关到节点的代理中断）/ `timeout` / `offline` / `too_large` / `offset_conflict` / `unauthorized` /
`server_error` / `integrity` / `unknown`。每一个 media 失败响应都从**同一张词表** `resume.UPLOAD_REASONS`
取值、由**同一个出口** `Gateway._media_fail` 生成（M-464「唯一出口」）；分块被切断时响应额外带
`offset`（断点），客户端不必再多发一次查询就能接着发。在途上传进度在 `/api/v1/diagnostics.uploads_in_flight`
（`resume.UploadSessions.progress()`：upload_id / offset / total / age_s）。落库后的会话保留一个
`done.json`（不再留 part 体）到 TTL：末块 ACK 丢失时重发同块或查状态，拿回**同一个** `media_id`（幂等）。

M-464 判据：`gw/hermeslink_gateway/tests/attachment_upload_resumable_selftest.py`（壳
`ops/checks/attachment_upload_resumable.sh`）——在真 handler 上造「上传到一半链路被切断」，
断言可续传 / 幂等 / 可归因（修前红 fails=16，补齐后 fails=0）。

M-776（mac 端「上传一阵就没了」）：**已收齐但还没落库的会话不许被丢**。切断最常发生在最后一块
字节已进网关、`_store_media`/末块 ACK 还没完成之间；此前的 `begin` 把「offset==total」当成
`done` 直接跳过，改开一个从 0 的新会话 —— 已收字节被搁浅、附件永远落不了地（mac 端尤其：整包上传
一断就整条丢）。修后 `_find_incomplete` 按 `not completed`（无 media_id）匹配，把同一会话按
`offset==total` 交回，客户端发一个 0 字节收尾块即落库成唯一一个 media；`uploads_in_flight` 同口径
（未落库的会话可见，带 `done` 字段区分「已收齐待落库」与「还在传」）。mac 客户端改用
`GatewayAPI.uploadResumable`（分片 PUT + 断点续传 + 0 字节 finalize）取代整包 POST。


## App→节点派发：链被顶替时不许无声丢弃（M-463）

App 的写路径 `POST /api/v1/messages` 落库后，经**唯一派发出口** `Gateway._deliver_to_node`
（`handle_app_send` 与交接 `handoff/start` 都走它）把 `deliver` 帧写到节点当前链。若写入期间
一次重连把那条 socket **顶替**掉，旧码会随旧 socket 丢帧、客户端只拿到 `delivered=false` 再盲重试；
更坏的是幂等重试是同一 `msg_id`（落成 duplicate），旧分支把 duplicate 一律当"已到过节点"不再推，
于是重试被吞、消息静默丢、还回 `delivered=true`。

修后的口径：

- 写失败时判断旧链是否**已被顶替**（`Hub.is_current`），是则在**当前链重推一次**（`_deliver_to_node`
  重解析当前链），不让帧随旧 socket 死。
- duplicate 是否重推只认「**这个 seq 是否已交给当前链**」（`Hub.dispatched_on_current`，按 link
  generation 精确），不再笼统地"到过一次就不再推"。
- 唯一出口按 `reason` 归因并计入 `/api/v1/diagnostics.dispatch_failures`：
  `superseded`（链被新链顶替，我们自己的重连）/ `write_failed`（服务端写失败）/ `offline`（无活链，
  正常排队）。日志同口径打 `dispatch node=… seq=… failed: reason=…`。
- 节点链抖动按节点计 60 分钟计数，`/api/v1/diagnostics.node_churn_60m`（`Hub.churn_counts`）——
  "某个节点开始抖"在 owner 撞上之前可读。
- 派发失败后**不重发到已顶替的旧链**；节点侧的 backlog drain（`since_seq`）仍是最终兜底。

M-463 判据：`gw/hermeslink_gateway/tests/dispatch_no_loss_on_supersede_selftest.py`（壳
`ops/checks/dispatch_no_loss_on_supersede.sh`）——真 `handle_app_send` + 两条模拟链造「派发在飞时
被新链顶替」，断言不丢（最终送到新链 + 只到一次）/ 可归因 / per-node churn（修前红 fails=6，修后 fails=0）。

## 坑

- **`error` 帧不叫 `Error`**：那会遮住 `kotlin.Error`，生成器改名 `ErrorFrame`，三端一致。
- **Swift 关键字**：字段 `protocol` 生成时自动加反引号，JSON 键不受影响。
- **数字类型**：JSON `7` 在 Kotlin 可能是 `Int` 也可能是 `Long`。fixture 比较时统一 `toLong()`，
  否则 `7L != 7` 会被误判成"往返不一致"。
- **Kotlin 块注释可嵌套**：KDoc 里写 `fixtures/*.json` 会开一个嵌套注释 → `Unclosed comment`。
- **新端接入**：加一个生成目标（比如 C#），只需要在 `gen_protocol.py` 里加一个 `gen_csharp()`，
  契约不用动。这是选 IDL 而不是"再手写一份"的全部意义。
