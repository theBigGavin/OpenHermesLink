# 历史：v0.5–v0.7 期架构设计与调研（2026-10-20）

> **状态：历史记录，不再更新。** 这里的结论绝大多数已经落地（网关、插件、Android、macOS 四块都在跑），
> 少数被推翻的地方在原处保留并标注。想知道现在有什么、还差什么，看 `docs/STATUS.md`；
> 想知道下一步做什么，看 `docs/ITERATION-PLAN.md`。
> 保留本文件的唯一理由：决策溯源——「当时为什么这么选」在这里有实证记录（含实测读数）。

---

# HermesLink — 自托管多 Agent 聊天客户端（规划 v0.7）

> 2026-10-20 ｜ node-1（后端节点）｜ 状态：**入口已打通 ✅**，待域名/证书/Phase 1
> 一句话：**原生 Android App + DNAT 直连 + 服务器无状态路由 + OpenAI 兼容协议对接 Hermes。**

---

## ⚠️ 0.先读这一节：本次设计里我自己踩过的 6 个坑

这轮讨论我至少 6 次凭印象下结论、被实测或源码推翻。**记录在此，防止后续接手（包括我自己）重犯。**

| # | 我的错误结论 | 实际情况 | 教训 |
|---|---|---|---|
| 1 | 「本机 80/443 被占+ufw 未放行 ⇒ 不能做入口」 | 漏了**上游还有网管的 DNAT 层**。只查本机 ufw/ss 就下结论 | **查可达性必须问上游**，本机视角≠公网视角 |
| 2 | 「`121.9.219.166:50191` refused ⇒ DNAT 没通」 | **地址用错**：`.166` 是 SSH 入口，`.163` 才是应用入口 | 网管给多个 IP 时**先问清每个的角色** |
| 3 | 「本机打自己公网 IP 能测外网可达性」 | 本机**不支持 NAT hairpin**，打自己公网 IP 也是 refused | hairpin 不支持时**该测试方法完全无效** |
| 4 | 「Matrix 走channel 更优雅」 | `matrix.org` 境内实测 `http=000` + DNS 投毒到 Facebook 段 | **协议优雅 ≠ 可用**，先测可达性再谈设计 |
| 5 | 「保活就 200-300 行标准做法」 | ntfy 作者自承 **"a hot mess"**，实际五重保活链+589 行 | Android 后台**没有标准做法**，别凭印象估 |
| 6 | 「fork ntfy-android 可白捡1070 行保活」 | `service/` 收到消息即调`NotificationDispatcher` →依赖 ntfy 的 `Subscription`/`db`，**深度耦合，不能干净抽出** | 「只继承某个模块」是假设，**必须追import 链验证** |

**另外两处已确认的表述错误**：
- 我曾说「Android 10 分区存储限制明文流量」→ **错**，官方文档 cleartext 零命中，两者无关
- 我曾把 `api_server` 说成 app 的接口 → **错**，它是「服务器→Hermes」那一段；app 从不直接碰 Hermes

**贯穿全程的问题**：我反复用「看起来合理」代替「查证」。每个结论都该问：*这条的证据是什么？是我读过的源码/跑过的命令，还是我以为的？*

---

## 0.0 网络入口现状（2026-10-20 实测，最新事实）

### 拓扑真相（此前搞错的地方）

```
本机真实内网 IP:  10.0.0.1   (ens160)
默认网关:          172.16.8.1
103.129.53.85  = 出口 NAT 地址（ifconfig.me 看到的），不是本机网卡地址！
Tailscale:         127.0.0.1/32
```

⚠️ **DNAT 规则的「内部 IP」必须填 `10.0.0.1`**，填 `103.129.53.85` 会失败。

### 网管侧（上游，DNAT 端口映射）

⚠️ **两个公网 IP 角色不同，此前误用**：

| 公网 IP | 角色 | 端口 | 映射目标 |
|---|---|---|---|
| `203.0.113.10` | **应用入口** | 80/443 | nginx（另一服务） |
| | | **50191** | **本机 `10.0.0.1:50191`** ✅ **已验证通** |
| `121.9.219.166` | **SSH 入口** | 50171 | 本机 `:22` ✅ |

**2026-10-20 最终验证（端到端）**：
```
$ nc -zv 203.0.113.10 50191        → succeeded（网管/外部测）
$ curl -o /dev/null -w "%{http_code} %{time_total}" http://203.0.113.10:50191/
  http=200 ip=203.0.113.10 t=0.001932s          ← 1.9ms，DNAT 在内网完成
$ curl http://203.0.113.10:50191/ | head -3
  <!DOCTYPE HTML><html lang="en">...            ← Python http.server 目录页特征
```
响应内容为本机 `python3 -m http.server` 的默认页 ⇒ **确认请求真实落到本机服务**，
非中间设备伪造。**链路：客户端 → 163:50191 → DNAT → 10.0.0.1:50191 → 本机服务 ✅**

⚠️ 我先前一直测 `121.9.219.166:50191`（SSH 入口 IP）得 refused，**是把 SSH 入口当成应用入口**，
地址用错 —— 不是 DNAT 有问题。

### 本机侧（已就绪，无需再动）

```
服务监听:  0.0.0.0:50191  LISTEN                ✅
内网自测:  http://10.0.0.1:50191 → http=200  ✅
ufw:       50191/tcp ALLOW（本次新增）            ✅
docker:    FORWARD policy DROP，但本服务走 INPUT  ✅ 不受影响
```

### 诊断方法学（下次别再踩）

1. **本机 NAT hairpin 不支持** —— 打自己公网 IP（如 `103.129.53.85:6084`）也是 refused，
   尽管该端口在监听且 ufw 放行 ⇒ **不能用"本机打自己公网 IP"判断外网可达性**
2. **本机测公网入口是"内→外"路径**，与"外→内"不同 ⇒ 判定 DNAT 是否通**必须让网管从外部测**
   （`nc -zv 121.9.219.166 50191`）
3. **refused vs 超时是诊断信号**：
   - `refused`（RST）= 包到了上游但被明确拒 → 上游规则没配对 或 目标无服务
   - `timeout`（SYN 被丢）= 包被静默丢弃 → 上游 DROP 或路由不通
4. 本次 refused 说明**包到达了上游**，DNAT 机制本身可用（50171 证明），是**规则参数问题**

### 请网管核对 DNAT 规则（✅ 已打通，此表保留备查）

| 项 | 实际生效 | 说明 |
|---|---|---|
| 协议 | TCP | |
| 外部端口 | 50191 | |
| **内部 IP** | **10.0.0.1** | 不是 `103.129.53.85`（出口 NAT 地址） |
| 内部端口 | 50191 | |
| 公网入口 IP | **203.0.113.10** | 不是 `.166`（那是 SSH 入口） |

### 入口方案取舍

| 方案 | 状态 | 数据是否过第三方 | 推送可用 |
|---|---|---|---|
| **A. DNAT + 自有域名 + 证书** | ✅ **链路已通**，⏳ 待域名+证书 | ✅ 不过 | ✅（需 HTTPS） |
| B. CF Tunnel（现有） | ✅ 已实测可用 | ❌ 过 Cloudflare 网络 | ✅ |
| C. 裸 IP:50191 | ✅ **已通**（http=200） | ✅ 不过 | ❌ **PWA/推送不可用**（无受信任证书） |

**A 打通后 B 降级为故障备份**。⚠️ 推送仍需受信任 HTTPS 证书：
iOS 对裸 IP 自签证书不信任，Service Worker 在非受信源下直接不注册 ⇒
**Let's Encrypt DNS-01 是必需项**（不需额外暴露 80/443，正好适配只有 50191 的现状）。

---

## 0.1 架构决策（v0.7 已拍板）

| 决策项 | 结论 | 依据 |
|---|---|---|
| 接入方式 | **channel 模式：自研 `hermeslink` 平台插件**（各节点外连服务器） | 用户纠正；**不需要开 api_server** |
| 公网入口 | **DNAT 直连为主，CF Tunnel 兜底** | 数据不过第三方是硬需求 |
| UI 基座 | **全自研** | 现有客户端 UI 均不满足（SSH/nVNC/仪表盘） |
| 后端 | **自研网关，有状态** | 审计/日志/回放/积压消息/永久保留 ⇒ 必须持久化 |
| 存储 | **Postgres（新建，与碳策隔离）** | 本机现有 8 个 Postgres 容器全属碳策（uat311~315/uat391/391b + carbonhub-pg），不可占用 |
| 审计粒度 | **工具名 + 参数 + 返回摘要**（不存完整返回体） | 用户拍板；完整返回会永久留存凭据/路径 |
| 消息双写 | **服务器一份（权威源） + Hermes 一份** | 用户拍板；服务器为权威，Hermes 那份为其自身运转所需 |
| 会话模型 | **`(节点, profile)` = 一个固定聊天窗口，永久累积** | 用户纠正：对齐 IM 语义，无"新建会话"动作 |
| P2P 媒体 | **可选优化，不进主链路** | 用户拍板：主链路服务器中转已够 |
| SSH 凭据 | **私钥只存客户端**，服务器只做字节管道 | 用户纠正，原设计是架构错误 |
| App 安全 | **token 登录 + 可选 PIN 锁**（防捡到手机） | 用户拍板 |
| 分享页 | **选择性截取，48h TTL，无 token，不自动脱敏** | 用户拍板 |
| 小应用 | **统一 `*.example.com` 暴露**，App 内 WebView 加载 | 用户纠正：统一父域解决跨域；配 miniapp skill 规范 |
| 小应用注册 | **各节点自行向服务器注册/更新/删除**（见 miniapp skill） | 用户纠正；服务器不主动拉取 |
| 工具库 | **嵌入自有站点，无地址栏**，全屏 + 可收缩工具栏 | 用户纠正：douy./use. 等站点内嵌 |

### 0.1a 接入方式 = channel 模式（v0.7 用户纠正，我曾在此踩坑）

**此前错误**：我规划"各节点开 `api_server`，服务器 HTTP 调节点"。
用户指出走 channel 即可 ⇒ **作废**。

```
┌──────────┐   WS（唯一一条，多路复用）   ┌──────────────┐   WS（各节点外连）  ┌──────────┐
│  Android │◀══════════════════════════▶│    服务器     │◀═══════════════════│ 节点 Hermes│
│    App   │                             │  (Postgres)  │  hermeslink 平台插件│  gateway  │
└──────────┘                             └──────────────┘                    └──────────┘
```

**channel 模型的优势（这是为何不用 api_server）**：
| 维度 | channel（正解） | api_server（作废） |
|---|---|---|
| 节点端口 | **零**，节点主动外连 | 需开 8642 且可达 |
| NAT/防火墙 | 天然穿透（节点出站即可） | 要求入站可达 |
| 断线重连 | 插件自带（buzz 已验证 WS + poll 回退） | 需自己做健康检查 |
| 多 profile | 平台侧天然多 chat | 靠 URL 路径 hack |
| 协议演进 | 插件封装，Hermes 版本差异**在插件内吸收** | 版本差异直接暴露给服务器 |
| 消息入口 | 与 Telegram 完全同构（含流式、审批、媒体） | 需逐项重实现 |

**实现路径（已实证，非推测）**：
- Hermes 有 **20 个内置平台插件**（telegram/slack/discord/ntfy/matrix/buzz…）
- 自定义平台落在 **`~/.hermes/plugins/<name>/`**（官方覆盖目录，`plugins_discovery.py:223` 注释确认）
- 平台经 `gateway/platform_registry.py` 自动发现
- **可参照样本**：`plugins/platforms/buzz/` —— 外连 relay 型 channel（111KB adapter.py，
  `BUZZ_TRANSPORT: auto (WebSocket w/ poll fallback)`），与本项目形态最接近

⇒ **Phase 1 交付物从"改 config 开 api_server"变成"写 `~/.hermes/plugins/hermeslink/`"**。

### 0.1b 节点连接模型（v0.6 用户纠正，我原设计有误）

**App 只连服务器一条 WebSocket，与节点数无关**：
```
App ══WS（唯一一条，多路复用）══▶ 服务器 ══▶ 各节点 hermeslink 平台插件（长连）
                                    （节点主动外连，服务器侧复用已有连接）
```
WebSocket 本身无 tag，靠**应用层信封**区分目标：
`{type, msg_id, target:{node,profile}, payload}`
⇒ 我此前"App 按节点数维持多条 WS"的说法作废。

### 0.2 此前三处错误（保留记录，勿重犯）

**❌ 错误1：以为本机能做公网入口**
```
$ curl http://103.129.53.85/     → http=000 exit=7（连接被拒）
$ ufw status | grep 80/443        → 放行清单中无 80/443
$ ss -ltnp | grep ":443"          → docker-proxy (uat391-nginx-1) 占用
```
⇒ 本机 80/443 被容器占且 ufw 未放行。**入口必须靠 DNAT 或 CF Tunnel。**

**❌ 错误2：以为必须走 Matrix**
matrix.org 境内实测不可达：
```
$ curl https://matrix.org/_matrix/client/versions  → http=000 t=5.2s
$ getent hosts matrix.org → 2a03:2880:f112:83:face:b00c:0:25de  ← Facebook 段伪值（DNS 污染）
对照组：element.io http=200 / synapse.dev http=200 / api.cloudflare.com http=400 ✅
```
⇒ 自建 Synapse 本可行，但引入 homeserver 运维成本；用户选择自研后端，弃用。

**❌ 错误3：以为 Hermes 侧要写 Matrix adapter**
实测：Matrix 是 **Hermes 官方 plugin**，非内置：
```
plugins/platforms/matrix/adapter.py  ← 存在
plugins/platforms/matrix/{adapter_crypto,voice_mention,plugin.yaml}
plugin.yaml: kind: platform, requires_env: MATRIX_HOMESERVER
```
但走自研后端后，**改走更轻的接入方式**（见 §2）。

### 0.2 本机公网端口暴露能力（实测全表）

```
公网 IP: 103.129.53.85
ufw: default deny (incoming)

✅ 已放行: 22, 2201-2204 (sandbox SSH), 6084 (noVNC), 1025/1027 (docker 网段限定)
❌ 未放行: 80, 443 (被 uat391 容器占), 8080, 9080-9088, 9443-9448, 3000
🔒 仅内网: 10.77.0.x (SearXNG 11234 / mihomo 7890), 127.0.0.1 (Tailscale)
```

**所有公网暴露必须经 CF Tunnel**（已实测 200 的既有域名体系）。

---

## 0.3 保留的调研结论（仍然有效）

- **iOS 推送**：iOS 16.4+ Web Push **免 Apple Developer 账号**（WebKit 官方明示），需 Add to Home Screen + `userVisibleOnly=true`；iOS 后台 30s 挂起 ⇒ **必须 push 唤醒，不能靠长连接**
- **Android 推送**：本机实测 `firebase.google.com` 443 **超时多次** ⇒ FCM 不可靠，走自托管 ntfy + UnifiedPush（且 **ntfy 也是 Hermes 官方 plugin**：`plugins/platforms/ntfy`）
- **Tailscale 境内慢**：官方 issue #12532 自陈「We **cannot**」在中国加 DERP；本机 IP 直连网络层通（`100.94.130.34` 返回 Permission denied 而非超时）
- **SSH 账号未配**：devbox 拒 publickey、surface 无 `hermes` 用户 ⇒ 前置任务

---

### 1.5 SSH 凭据模型（架构性修正）

**错误设计（已弃）**：客户端 → 中心服务器 WS→PTY broker → 节点。
问题：凭据落在中心服务器、服务器可见全部输入、等于对外暴露远程 shell 服务。

**正确设计**：

```
客户端（持有私钥，仅存本地 keychain/keystore）
    │
    │ ① WebSocket 只做字节管道（TLS，服务器不持有密钥）
    ▼
中心服务器 broker（无状态字节转发，可随时重启）
    │ ② 反向通道（已有 Tailscale / frp）
    ▼
节点 sshd ← ③ 公钥认证在此终结
```

**铁律**：
1. **私钥永不离开客户端**，只存 iOS Keychain / Android Keystore / Web Crypto（IndexedDB）
2. **中心服务器只做字节管道**，不持有任何私钥、不做认证终结
3. 认证在**节点 sshd** 终结 —— 服务器被攻破也拿不到 SSH 能力
4. broker 可无状态重启，不丢会话状态（连接状态在客户端）
5. 凭据导入/导出是**客户端本地操作**，不经服务器

---

## 2.1 为什么不用 Matrix（已实证否决）
- `matrix.org` 境内不可达：`curl` → `http=000`，DNS 落到 Facebook 段伪值
- Hermes Matrix 是 plugin（`plugins/platforms/matrix/`）但走它需自建 Synapse（运维负担）
- 自研后端下 OpenAI 兼容协议**更轻**：无 homeserver、无 federation、无 E2EE 密钥分发难题

### 2.2 为什么不用 hermes peer（A2A）
用户明确要求不耦合 A2A。`hermes peer` 是 agent 间 DM（跨机投递），本方案**不涉及**。
接入走**自研 `hermeslink` 平台插件**（channel 模型），与 Telegram 插件同构，**与 A2A 和 api_server 都无关**。

---

## 2. 架构（v0.5 定稿）

```
┌──────────────────────────────────────────────────────────┐
│  原生 Android App（Kotlin，非 PWA）                        │
│├─ 会话树：节点 × profile                                   │
│  ├─ 消息区：Markdown + 代码高亮（自研）│
│  ├─ 媒体：图片/视频/语音/文件                              │
│  │  SSH 终端（客户端 SSH 库，私钥存 Keystore）             │
│  ├─ noVNC 远程桌面                                        │
│  ├─ 仪表盘│
│  └─ 前台服务保活（参考 ntfy-android 五重链，见 §5.3）        │
└──────────────┬───────────────────────────────────────────┘
               │ WebSocket(ws://) + HTTP   ← 裸IP 阶段可用明文
               ▼
┌──────────────────────────────────────────────────────────┐
│  node-1（服务器 = 无状态路由层）                        │
│  ├─ ① 鉴权（你的 token）                                   │
│  ├─ ② 路由：选节点 → 选 profile                            │
│  ├─ ③ session id 映射：你的 id ⇄ Hermes 安全 id（uuid）     │
│  ├─ ④ 推送下发（cron 结果/审批/告警）→ App                 │
│  ├─ ⑤ SSH 字节管道（无状态，不持密钥）                       │
│  └─ ⑥ noVNC 反代 → 各节点 6084│
└──────────────┬───────────────────────────────────────────┘
               │ Tailscale 100.x
               ▼
   各节点 Hermes gateway 的 hermeslink 平台插件（主动外连）
   （零端口，无需改防火墙；surface-pro-3 / devbox / macbook-pro / 本机 均需装插件）
```

### 2.1 会话模型（源码实证，重要）

Hermes 支持 `X-Hermes-Session-Id` header **显式维持会话**：

```
$ grep -n "X-Hermes-Session-Id" gateway/platforms/api_server_openai_routes.py
686:  provided_session_id = request.headers.get("X-Hermes-Session-Id", "").strip()
     session_id = await _resolve_live_session_id(self, provided_session_id)
     history = await db.get_messages_as_conversation(session_id)   # 从 SQLite 加载历史
```

**两种模式行为完全不同**：

| 模式 | 触发 | 行为 | 本项目 |
|---|---|---|---|
| **默认** | 不给 header | 用「系统提示+首条用户消息」派生 id | ❌ **不用**：重复问同一问题会撞进同一 session，上下文污染 |
| **显式** | 给 header | 按 id 加载历史续上下文（已处理 compression 轮转） | ✅ **用这个** |

前提（源码硬性检查）：必须配 `API_SERVER_KEY`，否则 403；id 做路径安全校验（`_is_path_unsafe`）。

**⇒ 服务器做 id 映射，App 不感知 Hermes 规则**。

### 2.1b 会话模型 = IM 联系人模型（v0.6 用户纠正）

**用户纠正**：IM 里你和同一个联系人只有一个聊天窗口，不会"新建会话"。
本项目同构，**会话键 = `(节点, profile)`，永久累积，没有"新建会话"这个动作**：

```
联系人列表（= App 首页）          每个联系人只有一个窗口
┌────────────────────────┐       ┌──────────────────────────┐
│ devbox / default     ●3  │  ←→  │ devbox / default 窗口       │
│ surface / main    ●0  │       │ 消息永久向下累积            │
│ 本机 / default    ●12 │       │ 无"新建"按钮               │
└────────────────────────┘       └──────────────────────────┘
        未读数                      草稿/历史/审计都在这一个窗口里
```

⇒ **服务器为每个 `(节点, profile)` 固定分配一个稳定 uuid 作为 `X-Hermes-Session-Id`**，
App 不生成、不变更 ⇒ 天然满足"固定窗口"语义。

⚠️ **由此推翻的旧设计**：曾规划"session 列表 + 每个 session 一个 uuid + 可新建多个"，
与 IM 语义不符，**作废**。§2.1 的显式 header 机制仍需要（否则 Hermes 侧走派生模式撞上下文），
但**映射是一对一且永久固定**，不是动态分配。

### 2.2 为什么是 channel 而不是 api_server / webhook（v0.7 定论）

**Hermes 源码事实**（`gateway/platforms/api_server.py:1619`）：
```
"Platform adapter does not support HTTP events", 503, code="platform_http_events_unsupported"
```

| | 是什么 | 本项目结论 |
|---|---|---|
| **api_server** | 纯 HTTP 应答，Hermes **不收**消息 | ❌ **不用**（用户纠正）：要节点开端口、要入站可达、版本差异外露 |
| **channel**（Telegram 式） | 双向长连接，Hermes 主动收 | ✅ **采用**：与 Telegram/Slack/Discord 完全同构，20 个内置插件先例 |
| **webhook** | Hermes 主动 POST 到外部 | ❌ 不用：单向，且暴露 Hermes 侧地址 |

**channel 即正解的完整理由**：
1. **节点零端口**：主动外连 ⇒ 不改防火墙、不依赖 DNAT、不依赖 Tailscale 入站
2. **消息入口天然同构**：流式输出、工具审批、媒体、斜杠命令、语音 —— Telegram 插件已有的能力全部继承
3. **多 profile 天然支持**：平台侧一个 profile 一个 chat，无需 URL 路径 hack
4. **版本差异在插件内吸收**（用户要求）：插件负责适配各节点 Hermes 版本
5. **可离线复用**：节点离线时消息在服务器积压，恢复后插件拉回（用户要求④）

⚠️ **本节是纠错留档**：我在此问题前**反复踩坑**——先说 api_server 是 app 接口、
后说"不需要 channel"，两次都被用户纠正。根因：我把「服务器→Hermes」单向 HTTP
当成了完整链路，忽略了 Hermes 本身就是个 channel-first 系统。

**关键认识**：`(节点, profile)` 是一个**长期存在的 channel**（与 Telegram 同构），
不是"每次问答新建 session"。

---

### 2.2b 审计日志口径（v0.7 用户拍板）

**只存三要素，不存完整返回体**：

| 存 | 不存 |
|---|---|
| 工具名 | 完整返回内容 |
| 调用参数 | 大段 stdout / 文件内容 |
| 返回**摘要**（长度、前 N 字符、退出状态、是否截断） | 凭据、token 明文 |

⚠️ **原口径"返回内容全记"已作废** —— 工具返回常含密钥、内网 IP、绝对路径，
而审计库是**永久保留**。改为摘要后仍可排障（知道调了什么、返回多长、成功与否），
但不可复原全文。

### 2.2c App 认证（v0.7 用户拍板）

```
首次登录：服务器生成随机 token → 复制进 App → 存 Android Keystore
        → 之后每请求 Authorization: Bearer ***
可选：登录后加 PIN 锁（防手机被捡/他人解锁时看到聊天记录）
```
⚠️ 裸 IP 阶段无 HTTPS ⇒ **token 明文过网**，属已知风险（见 R1）。
不做注册/登录体系 —— 单用户单设备，过度设计。

---

## 3. 风险（按严重度）

### 🔴 R0. App 被杀后能否秒收推送 —— 无解（操作系统层限制，2026-10-20 查证）

**残酷事实**：不用 FCM/APNs，App 被杀后无法可靠秒收推送。这不是选型问题。

```
官方推荐: FCM → 境内实测 firebase.google.com 443 超时多次 ❌
FCM 不可用 → 官方推荐的路径在本场景失效
```

**ntfy 自托管的真相**（实测其文档 + Hermes plugin）：

| ntfy Android 版本 | 后台推送 | 需要 Google？ |
|---|---|---|
| **F-Droid 版** | ✅ 应用内长连接 | **不需要** |
| Google Play 版 | ❌ 依赖 FCM | 需要（境内不可达） |

官方原文（docs.ntfy.sh/publish）：
> "If `Firebase: no` is used and **instant delivery isn't enabled** in the Android app
> (**Google Play variant only**), message delivery will be **significantly delayed (up to 15 minutes)**."

**⇒ Android 推送方案定为三档**：
1. **App 前台**：你的 WebSocket 长连接，**体验完整**（覆盖 90% 场景）
2. **App 后台**：自托管 ntfy 服务器兜底 → 通知进 ntfy App → 深链跳你的 App
3. **App被杀**：靠上述第 2 档，用户至少知道"有消息"

**Hermes 侧零开发**：`plugins/platforms/ntfy/plugin.yaml` 是官方 plugin，
`requires_env: NTFY_TOPIC`，自托管服务器 URL 由 `NTFY_SERVER_URL` 指定。
⚠️ 其 plugin.yaml 明确警告："ntfy has no native user-identity primitive;
Use a **private topic + read token** for any real trust boundary."

### 🔴 R1. iOS 推送（iOS 侧裸 IP 走不通）
- **iOS 16.4+ Web Push**：WebKit 官方明示**无需 Apple Developer Program**，需 Add to Home Screen + `userVisibleOnly=true`
- **iOS 后台 30s 挂起** ⇒ **必须 push 唤醒，长连接保不住**
- **直连 APNs**：需 $99/年 Apple 账号（个人可注册），.p8 密钥只能从该账号生成
- **Android FCM**：本机实测 `firebase.google.com` 443 超时多次 ⇒ 走自托管 ntfy + UnifiedPush（**ntfy 是 Hermes 官方 plugin**：`plugins/platforms/ntfy`）
- **建议**：iOS 走 Web Push（零账号），Android 走 ntfy，Web 走 VAPID。**全程零第三方数据外泄**

### 🟡 R2. CF Tunnel 到手机的实际连通质量（新增风险）
- 已实测服务端侧：`ss.example.com` / `360wiki` / `carbonhub` 三个域名全 `http=200`，~1s，走 `104.21.54.120`
- **未验证**：手机移动网络 → CF 边缘的实际延迟与丢包；CF 免费版对长连接（WebSocket）的策略
- **缓解**：SSE 流式 + 断线重连 + 离线消息补拉（三者都必做，不能只靠长连接）

### 🟡 R3. 各节点 SSH 账号未配（实测阻塞）
```
devbox    100.94.130.34  → Permission denied (publickey,password)   ← 网络通，无授权
surface 100.100.47.44  → failed to look up local user "hermes"     ← 无该用户
```
⇒ **前置任务**：每节点配 SSH key + 统一账号。配置工作，非代码问题。

### 🟡 R4. Tailscale 境内性能
官方 issue #12532 自陈「We **cannot**」在中国加 DERP 节点。本机 IP 直连网络层通（`100.94.130.34` 返回 Permission denied 而非超时），但移动网络下需实测。

---

## 4. 技术选型

| 层 | 选型 | 理由 |
|---|---|---|
| **App 端** | **原生 Kotlin**（非 PWA） | 用户明确要求原生；调研判定 Capacitor 不可行（其Android 推送底层即 FCM，官方标注 `server.cleartext` "not intended for use in production"） |
| **HTTP/WS 库** | **OkHttp**（v8.5.3, 2026-10-07） | 调研推荐；成熟、支持 WS、流式 |
| App↔服务器协议 | **自研信封协议**（WS + JSON，`{type,msg_id,target,seq,payload}`） | 双方都要写，反倒自定义更省事；不锁私有格式 |
| 服务器↔节点协议 | **HermesLink 内部协议 v1**（插件↔网关，版本握手） | 节点版本差异由插件吸收 |
| UI | **全自研** | 现有客户端 UI 均不满足（SSH/nVNC/会话树/仪表盘） |
| 后端网关 | **自研，有状态**（鉴权/路由/session 映射/推送下发 + 消息库/审计/回放/分享页） | Postgres（新建）；**服务器为消息权威源** |
| 会话模型 | **`(节点, profile)` 固定窗口，永久累积** | 对齐 IM 语义；无"新建会话" |
| 明文放行 | `networkSecurityConfig`（**阶段一全局放行，域名就绪后改精确放行**） | 裸 IP 阶段必需；⚠️ `<domain>` 不接受 IP，只能全局 |
| SSH 终端 | 客户端 SSH 库（私钥存 **Android Keystore**）+ WS 字节管道 | 私钥不出客户端 |
| SSH broker | **无状态字节转发**（`asyncssh`/libssh forward，无 PTY、无凭据） | 服务器不持有密钥 |
| 远程桌面 | **noVNC**（本机 6084 已跑） | 需各节点装 VNC server |
| 保活 | 前台服务 + 五重链（参考 §5.3，**去掉依赖 FCM 的第 ④ 层**） | Android 后台无标准做法，只能踩坑拼 |
| 推送 (Android) | **自托管 ntfy**（F-Droid 版客户端，不依赖 Google） | 免 Google；ntfy 亦是 Hermes 官方 plugin |
| 推送 (iOS) | **待定**：APNs（$99/年）| 裸 IP 在 iOS 侧走不通，见 R1 |
| 证书 | **Let's Encrypt DNS-01**（域名就绪后） | 不需开放 80/443，适配只有 50191 的现状 |
| 内网 | **Tailscale**（已有，5 节点在线） | 复用现有 |

⚠️ **Vue3+Vuetify4 标准在本项目不适用** —— 那是你 Web 项目的既定标准，
但原生 App 用 Kotlin 写。（若将来做 Web 端，再启用该标准。）

**服务器是有状态的**（v0.6 修正）：消息全量 + 未读位 + 审计日志 + 会话回放 + 分享页。
会话键 = `(节点, profile)`，**永久累积、无新建**。
Hermes 侧 SQLite `state.db` 保留自己那份，**服务器为权威源**。

---

## 5. 现成方案对比（实测调研，2026-10-20）

### 5.1 Matrix 生态：授权与技术上双重不通

| 项目 | 许可证 | 技术栈 | UI 可用性 |
|---|---|---|---|
| **FluffyChat**（现官方 `krille-chan/fluffychat`） | **AGPL-3.0-or-later** | **Flutter/Dart**（247 .dart，0 个 .ts/.vue） | ❌ 不可能 |
| `matrix-react-sdk` | — | — | ❌ **已归档**并入 element-web，README 自述 "not usable in isolation" |
| element-web | AGPL-3.0 / GPL-3.0 / 商业授权 三选一 | React+TS monorepo | ⚠️ 全绑 hooks |
| **matrix-js-sdk** v44.0.0 | **Apache-2.0** | 纯 TS 76,094 行，**零 UI 依赖** | ✅ Vue3 可直接装 |

⚠️ **`matrix-org/fluffy-chat` 仓库已不存在**（GitHub 404 / API Not Found / `git ls-remote` not found）。
现行官方是 `krille-chan/fluffychat`，且**已从 Svelte 改为 Flutter** —— 对 Vue3 价值为 0。
（"Svelte 绑定问题"这个旧命题已失效。）

**AGPL-3.0 是闭源硬约束** —— 误用即须开源整个项目。

**框架无关的 Matrix UI 库：不存在**（npm 三轮搜索无第三方结果）。

**若走 Matrix 全自研，工作量约 95–157 人日**，最大三块：
- 富文本/Markdown 渲染 **10–18 日**（XSS 净化占主要成本）
- **E2EE 交互层 10–16 日**（SDK 只给密码学；SAS 校验/密钥轮换 UI 全自研，**最易低估**）
- 联调与加密边界修复 **15–25 日**

### 5.2 通用 LLM 聊天前端：均不满足差异化需求

| 项目 | License | 致命短板 | 对本项目 |
|---|---|---|---|
| **LibreChat** | MIT（可闭源） | 默认 5 容器（mongo+meili+pg+rag+admin） | ❌ 太重，自带 LLM 编排 = 耦合 |
| **LobeChat** | Apache+Community（**禁分发衍生**） | 强依赖 PG+S3+Redis+SearXNG | ❌ 禁分发 |
| **Open WebUI** | 自定义（**禁品牌重塑**） | 自带 LLM 后端 | ⚠️ 耦合 |
| **Chatbox** | **GPLv3** | 禁闭源改造 | ❌ |
| **NextChat / HuggingChat-UI** | MIT / Apache-2.0 | 仅 OpenAI 兼容，**无 SSH/nVNC/会话树** | ❌ UI 不满足 |

**结论：全部不采用**。核心理由（v0.4 修正）：它们是**聊天 UI**，
而 HermesLink 是**运维控制台** —— 「多 Agent 会话树 / Hermes 斜杠命令 / App 内 SSH 终端 /
noVNC 远程桌面 / 节点仪表盘」在这些项目里**根本不存在对应概念**，
不是"改一改"能补上的差距。

### 5.3 ntfy-android fork 可行性（源码核查结论，2026-10-20）

**仓库实测**：`binwiederhier/ntfy-android`，**Apache-2.0**（可闭源商用），
1.2k star / 1758 commits / Kotlin / 64 个 .kt / 16,053 行。

**代码分布**：
```
ui/       8513 行  (53%)  ← 你要替换的部分
db/       1485 行          ← 深度绑定 ntfy 语义
msg/      1883 行          ← 协议层
service/  1070 行          ← 保活链
util/     1262 行
up/743 work/206 backup/515
```

**⚠️ 结论：fork 的净收益比想象小，不能"白捡保活模块"**

我曾断言「只继承 `service/` 1070 行，其余重写」——**追import 链后推翻**：

```
SubscriberService → NotificationDispatcher(119行) → NotificationService.display(551行)
                  → Distributor(UnifiedPush) / DownloadManager
service/ 的 import 依赖: db(14) + util(12) + msg(6) + ui(2) + app(2)
```

`service/` 收到消息**立即交给 Dispatcher**，而 Dispatcher 依赖 ntffy 语义的
`Subscription`（`baseUrl`+`topic` 唯一索引 / `minPriority` / `autoDelete` /
`lastNotificationId` 用于 `since=` 续传 / `upAppId`）和 `Repository`（8 张表）。
**⇒ 保活与 ntfy 消息模型深度耦合，不能干净抽出。**

**协议层同样强绑定**（`ApiService` 用的全是 ntfy 私有端点）：
```
topicUrl(baseUrl, topic)        /{topic}/stream
topicUrlJsonPoll(baseUrl, ...)  /{topic}/json?poll=1&since=X
topicUrlJson(baseUrl, topics)   /json?a=1  （批量多 topic）
```
JSON-lines 格式（每行一条消息，`parser.parse(line, ...)` 逐行解析），**非标准 SSE**。

**最终建议**：

| 策略 | 判断 |
|---|---|
| fork 作为**代码底座** | ❌ 不推荐。得到「需改造的 1070 行 + 要扔的 8513 行 UI」，改造风险高于自写 |
| fork 作为**参考实现** | ✅ **推荐**。读它的五重保活链（见下），自己实现 |

**ntfy 的五重保活链（值得学，作者自承 "This is all a hot mess"）**：
```
① START_STICKY                    系统杀后自动重启
② onDestroy → 广播 AutoRestartReceiver  死前安排重启
③ AutoRestartReceiver → WorkManager      注释明说"services started from
                                          receivers are low priority"
④ MainActivity 定期调度 AutoRestartWorker定时兜底
⑤ BootStartReceiver              开机自启
+ WakeLock(PARTIAL) / AlarmManager 延时重启
```
⚠️ 其中第 ④ 层依赖 FCM keepalive（`"FCM receives keepalive message from the main
ntfy.sh server"`）——**境内用不了**，只剩 ①②③⑤+WakeLock+Alarm。

### 5.4 唯一确定的正向资产

**matrix-js-sdk（Apache-2.0）** 是本次调研唯一可复用项：E2EE（`src/rust-crypto/`
7,498 行 Rust 实现 + WASM）、`/sync`（2,104 行）、离线 IndexedDB（2,620 行）、
断线重试 `p-retry`、媒体 `uploadContent()` / `mxcUrlToHttp()`。

**但即便复用它，也只省 30–45 人日** —— 且**建议不复用**：
既然已决定走 OpenAI 兼容协议，引入 Matrix SDK 反而增加依赖。
E2EE 本项目不强制（入口走 DNAT 到自有服务器 + Bearer 鉴权即可）。

---

## 6. 分阶段实施（v0.7）

> **⚠️ 本节的勾选框是 2026-10-20 开工前的原始清单，已不代表现状**（2026-10-26 标注）：插件、网关、
> 证书、Android 客户端、媒体、SSH 终端、审批卡片、多端已读、折叠屏/Pad 双栏都已上线或已验收，而这里
> 仍全部空着。**现状以 `AGENTS.md` §7 为准**；未完成项是 noVNC、设备级凭证与设备列表（v0.3 第 2 项）、
> macOS 端、SSH broker、ntfy。逐条回填需要一件件复核，不在本轮顺手打勾——宁可标「过期」，不写没核过的 ✅。

### Phase 0 — 前置（1-2 天）
- [x] ✅ **DNAT `203.0.113.10:50191` → `10.0.0.1:50191` 已打通**（端到端验证 http=200 / 1.9ms）
- [ ] **手机 4G/5G 实测** `http://203.0.113.10:50191/`（验证真实移动网络路径，本机测不了）
- [ ] 各节点配 SSH key + 统一账号（解 R3）
- [ ] 确认各节点 CF tunnel 现状（用户称「每台都有」，**本机实测仅 1 条** `cloudflared-maoge`）
- [ ] 问网管：域名对外服务是否需 ICP 备案
- [ ] **定域名 + DNS 可控**（签 DNS-01 证书的前提）

### Phase 1 — 协议层打通（3-5 天）
- [ ] **写 `~/.hermes/plugins/hermeslink/` 平台插件**（参照 `plugins/platforms/buzz/` 外连型 channel）
- [ ] 插件→服务器长连 + 版本握手 + 断线重连
- [ ] 本机装插件并跑通端到端（消息入 → Hermes 应答 → 回服务器）
- [ ] 薄网关（无状态）：鉴权 + 路由 + **session-id 映射**（你的 id ⇄ uuid）+ 推送下发
- [ ] 域名就绪后：Let's Encrypt DNS-01 签证书（不需 80/443）

### Phase 2 — 原生 App 骨架（2-3 周）
- [ ] Kotlin 项目 + Gradle + OkHttp
- [ ] `networkSecurityConfig`（明文放行，`android:usesCleartextTraffic` 已废弃）
- [ ] 前台服务骨架（常驻通知 + WebSocket 保活）
- [ ] 会话列表：节点 × profile 二维树
- [ ] 消息区：Markdown 渲染 + 代码高亮（自研）
- [ ] SSE 流式接入 + 断线重连 + 离线补拉
- [ ] 文件/图片/视频/语音传输
- [ ] 私钥管理（Android Keystore）

### Phase 3 — 差异化功能（1-2 周）
- [ ] SSH 终端（客户端 SSH 库 + WS 字节管道）
- [ ] 服务器侧 SSH broker（无状态字节转发，不持凭据）
- [ ] noVNC 内嵌（直连各节点 6084）
- [ ] 仪表盘（节点健康/消息流/cron 状态）
- [ ] 对话导出（md/json/pdf）
- [ ] Hermes 斜杠命令

### Phase 4 — 推送与多端（3-5 天）
- [ ] 本机部署**自托管 ntfy**（静态二进制或Docker，单端口，几+MB 内存）
- [ ] 配置 Hermes `ntfy` plugin（`NTFY_TOPIC` + `NTFY_SERVER_URL` + **私有 topic + read token**）
- [ ] Android 前台服务保活（参考 §5.3 五重链，**去掉依赖 FCM 的第 ④ 层**）
- [ ] 前台服务权限：`FOREGROUND_SERVICE` + `POST_NOTIFICATIONS` + 电池白名单
- [ ] ntfy 通知 → 深链跳你的 App
- [ ] iOS 单独排期（需HTTPS，见 R1）

---

## 7. 待拍板（v0.5）

**已拍板**：
① 公网入口 = DNAT 直连（已通） ② App = **原生 Android（非 PWA）**
③ UI/后端自研 ④ **接入 = 自研 hermeslink 平台插件（channel 模型，不用 api_server）**
⑤ SSH 私钥留客户端 ⑥ 不耦合 A2A ⑦ 会话 = 显式 `X-Hermes-Session-Id`（服务器做 id 映射）
⑧ ntfy-android 作参考实现，不作代码底座

**阻塞项（不解决则 Phase 1 无法开工）**：

| # | 阻塞 | 状态 | 谁来解 |
|---|---|---|---|
| 1 | **hermeslink 平台插件未开发** | Phase 1 第一件事；开发完逐节点装 + 重启 gateway | 开发+逐节点 |
| 2 | **本机 gateway 重启会打断当前对话** | 本 gateway 即当前进程 pid 2515117 | 需约时间窗口 |
| 3 | **各节点 SSH 账号未配**（devbox 拒key、surface 无 `hermes` 用户） | 未做 | 逐节点配 key + 账号 |
| 4 | **域名未定** → 无法签证书 → Android cleartext 只能全局放行 | 未定 | 用户决定 |

**待决（不阻塞开工）**：
1. **iOS推送**：Web Push（零账号，但裸 IP 不可用，需域名）vs APNs（$99/年）
2. **ICP 备案**：域名对外服务是否需要？周期影响上线路径
3. **各节点 CF tunnel 现状**：用户称每台都有，本机实测仅 1 条，**未核实**
4. **技术栈确认**：原生 Kotlin + OkHttp（调研推荐）vs Capacitor（**已判定不可行**：其Android 推送底层即 FCM，且官方标注 `server.cleartext` "not intended for use in production"）

---

## 8. 明确的非目标（本项目不做）

- ❌ 不做 Matrix/Synapse（境内不可达 + AGPL 约束 + 概念不匹配）
- ❌ 不 fork ntfy-android 作底座（耦合过深，见 §5.3）
- ❌ 不追求「App 被杀后秒收推送」（无FCM/APNs 时操作系统层无解，见 R0）
- ❌ 不做 Tailscale Funnel / ngrok 国际版（调研列为抖动风险）
- ❌ 不让服务器持有任何 SSH 凭据（仅字节管道）

---

## 附：已核实的本机事实

```
$ hermes --version           → v0.22.0 (2026.9.24), git install
$ ls ~/.hermes/profiles/     → ada anran iris linjing make panming qianli wenwen zhuangzi (9)
$ gateway_state.json         → served_profiles: [default + 9], multiplex 模式
$ hermes peer list           → No peers registered（未启用，本方案不依赖）
$ grep matrix config_defaults → :1651 有 matrix 平台配置块
$ pyproject.toml:281         → matrix extra: mautrix[encryption]==0.21.1（E2EE）
$ mautrix in venv            → 未安装（lazy-install extra）
$ curl ifconfig.me           → 103.129.53.85（本机公网 IP）
$ ss -ltn | grep 220         → 2201-2204 sshproxy（sandbox）已在跑
$ ss -ltn | grep 6084        → noVNC 已在跑
$ systemctl | grep cloudflare→ cloudflared-maoge（1 条）+ carbonhub-v37-origin
$ Tailscale                  → 127.0.0.1，5 节点在线
$ ssh <tailscale-ip>          → Permission denied（网络通，无授权）
$ ssh 100.100.47.44          → no local user "hermes"

# 2026-10-20 新增（入口诊断）
$ ip -4 addr show | grep inet → 10.0.0.1/24 (ens160) ← 本机真实内网 IP
$ ip route get 121.9.219.166 → via 172.16.8.1 dev ens160 src 10.0.0.1
$ ip -6 route show default   → 空（无 IPv6 出口）
$ ss -ltn | grep 50191       → 0.0.0.0:50191 LISTEN（探测服务）
$ ufw status | grep 50191    → 50191/tcp ALLOW（本次新增）
$ nc 121.9.219.166 50171     → TCP OK（DNAT 对照组，通）
$ nc 121.9.219.166 50191     → Connection refused（2026-10-20 复测）
$ nc 203.0.113.10 80        → nginx 301→https（另一台机器，非本机入口）
$ curl matrix.org            → http=000 t=5.2s（境内不可达，DNS 投毒到 Facebook 段）
$ ps | grep cloudflared      → 1 条 cloudflared-maoge（:3000）+ carbonhub 那条
```