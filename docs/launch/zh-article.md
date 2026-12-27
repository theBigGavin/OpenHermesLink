# 给自己的 Agent 一个手机 App：OpenHermesLink 与 channel-first 的自托管安全模型

你在自己机器上跑着一堆 AI Agent 节点，想在手机上跟它们聊天——但市面上的选择
要么是 SaaS（你的每条消息都过别人的服务器），要么是一个「把它挂到公网上」的
Web UI。OpenHermesLink 想给出第三条路：**自托管、channel-first、零入站端口**。

仓库：<https://github.com/theBigGavin/OpenHermesLink>（Apache-2.0）

## 问题：暴露面就是事故现场

自托管 Agent 网关有个几乎人人都踩的默认路径：起一个 Web 服务，开个端口，
最好再来个公网 IP。2026-03 的那波事件把这条路的代价摊开了——据公开报道，
数万个自托管 Agent 网关实例直接暴露在公网上，随后又曝出插件供应链问题
（社区统计的 GHSA  advisory 多达上百类）。插件投毒你未必躲得掉，但
「网关根本不听公网」这件事，是每个人今天就能做的减法。

另一个问题是碎片化：终端里跑着 Agent，手机上有另一个 App，Web 上又是
一套界面，三份 UI、三套状态、三份各自的 bug。

## 方案：网关居中，节点主动外连

OpenHermesLink 由四块组成：

- **网关（Python + aiohttp + Postgres）**：一份权威消息存储、一条出站格式化
  通路、一个可审计的位置。默认只绑 `127.0.0.1`。
- **Hermes 平台插件（`plugin/hermeslink/`）**：装在你已有的 Agent 节点上，
  与网关之间维持**一条多路复用的 WebSocket**。每个 profile 就是一场长会话。
- **Android 客户端（Kotlin + Compose）** 与 **macOS 客户端（SwiftUI）**：
  同一份协议，原生手感。流式回复、工具审批卡片、附件断点续传、离线快照、
  SQLite 本地历史、PIN 锁、小程序、远程桌面。
- **协议单一真源（`protocol/protocol.json`）**：生成 Kotlin / Swift / Python
  三端类型，46 种帧型、三端 fixture 往返在 CI 里互验。

日常链路长这样：

```
Android / macOS ──▶ 网关（本机 127.0.0.1）◀── Agent 节点（主动外连）
                         │
                         └── Postgres（唯一消息存储）
```

## channel-first：把连接方向反过来

这是整个项目最重要的一条设计决定：**不是客户端拨进节点，而是节点拨出到网关。**

- 节点**没有任何入站端口**——不改防火墙、不打 NAT 洞、不暴露公网 HTTP 面。
  笔记本合上盖子、换 Wi-Fi、断网重连，都是节点自己重拨，拓扑上不依赖它
  「被找到」。
- 网关默认只听本机回环。要不要发布到公网是**你显式做的一步**（`deploy/`
  里写清了 TLS 与证书的做法），而不是默认掉进去的坑。
- Token 永不入库（git-ignored），Android 上存 Keystore，另有 PIN 锁；
  媒体分享链接签名 + 短时效。
- 所有 node → app 的文本在**网关出站一处**过同一个 formatter，三端渲染
  同样字节，规则可审计、可回滚。

## 和 OpenClaw 对照一下

OpenClaw 的公网暴露事件（2026-03，据公开报道）暴露的不是某个代码 bug，
而是一种默认拓扑：**网关在公网听、插件从公网进**。修 bug 是补一轮，拓扑
不变就还会漏下一轮。

OpenHermesLink 走的是相反的拓扑：网关不主动听任何入站连接，节点侧唯一
的网络动作是向外的一条 WSS。对照起来：

| | 公网监听式（OpenClaw 事件的形态） | channel-first（OpenHermesLink） |
|---|---|---|
| 连接方向 | 客户端/公网 → 节点 | 节点 → 网关，单条外连 |
| 节点入站端口 | 至少一个 | 零 |
| 网关默认绑定 | 常为 0.0.0.0 | 127.0.0.1 |
| 插件攻击面 | 公网可达的插件加载面 | 插件跑在节点本地，不新增公网面 |
| 出事后缩小暴露面 | 关端口=失去功能 | 断网关重连即可，节点本来就无面 |

不是说 channel-first 免疫一切——Token 泄露、供应链投毒照样要你认真管
（见 `SECURITY.md`）。它消除的是最大也最蠢的那一类：**被扫到、被匿名打进来**。

## 怎么上手

前提：你跑一个 Hermes Agent 节点（或愿意读 ~一个文件的平台适配器
`plugin/hermeslink/adapter.py`，看看节点需要提供什么）。

1. `deploy/` 里 `docker compose up` 起网关（自带 Postgres）。
2. 节点装 `plugin/hermeslink`，设 `HERMESLINK_SERVER`（如
   `wss://gw.example.com/`）与 `HERMESLINK_TOKEN`。
3. 装 Android APK 或从 `macos/` 构建 SwiftPM 应用，配对后 profile 直接
   变成聊天列表。

项目现在是 0.7.x，`docs/STATUS.md` 里「已实现 / 未实现」两张表写得很诚实，
欢迎先读它再下判断。协议细节在 `docs/PROTOCOL.md`，也欢迎来 issue 区吵
帧型设计。
