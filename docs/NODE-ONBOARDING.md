# 把一个 Hermes 接入 HermesLink（NODE-1）

**这份文件支撑什么决策**：Telegram 挂了（VPN 断）时，owner 还能不能直接联系到每个 Hermes。
答案取决于每个 Hermes 是不是 HermesLink 的 node——目前**只有 `node-1` 是**。

## 为什么这条路不受 VPN 影响

- 插件是**出站**的：每个 node 主动向网关的**直连地址**拨一条 WSS，`wss://<公网IP>:50191`
  （自签证书，先用 `HERMESLINK_CA_FILE` 信任它）。**不**走 CF 隧道域名 `gateway.example.com`——
  隧道绕海外 Cloudflare 边缘，国内节点慢几倍（owner 硬口径 2026-11-23，判据 `plugin_no_drift`）。
  不需要入站端口、不改 NAT、不依赖 Telegram、不依赖 VPN。
- 网关和 App 之间也走同一条公开链路；手机在 4G、Mac 在任意网络都能连。
- Telegram 是**单一依赖**：它一断，所有节点一起失联。HermesLink 是第二条独立通路，两个都在时互为备份。

## 现状（2026-10-27 实测）

| 主机 | 角色 | 是 HermesLink node？ |
|---|---|---|
| node-1（本机） | Hermes + 网关宿主 | ✅ `node_id=node-1`，7 个 profile |
| Gavin 的 M4Max（hub） | Hermes | ❌ 只有 Telegram |
| L16P（node-106） | Hermes | ❌ 只有 Telegram |
| Surface-Pro-3（node-124） | Hermes | ❌ 只有 Telegram |
| node-111 | 待接入 | — |

## 每台机器要做的三件事（约 10 分钟）

1. 把 `plugin/hermeslink` 拷到那台机器的 `~/.hermes/plugins/hermeslink/`（目录整体拷，含 `plugin.yaml`）。
2. 在那台机器的 `~/.hermes/config.yaml` 里加一段平台配置：

```yaml
platforms:
  hermeslink:
    enabled: true
    extra:
      server: wss://<公网IP>:50191   # 直连端点，自签证书；禁止 CF 隧道域名 gateway.example.com
      token: <网关的 HERMESLINK_NODE_TOKEN>
      node: <该机器的稳定 id，例如 m4max / devbox / surface>
      home_profile: default
```

同一条 `HERMESLINK_SERVER=wss://<公网IP>:50191` 也可以写进那台机器的 `~/.hermes/.env`
（Hermes 的 scoped secret；`onboard-node.sh --apply` 就是写这里）。两处都读，
`config.yaml` 的 `extra.server` 优先。

3. 重启那台机器的 Hermes，然后验三件事：
   - 网关侧 `/api/v1/nodes` 里出现该 `node_id` 且 `online: true`；
   - 从 App 给该 node 的 profile 发一条消息，agent 有回复；
   - 断网重连一次（`systemctl restart hermes-gateway` 或拔网线 10s），node 自动重连。

跑 `tools/onboard-node.sh --dry-run` 可以先看它会改什么，`--apply` 才写。

## 已知缺口（NODE-1 里要一并处理）

- **所有 node 共用一个 token**：任何一个 node 都能冒充另一个。NODE-1 应该加 `nodes` 表
  + 每个 node 一枚 token（mint/rotate/revoke），网关 `hello` 时按 token 认 node，而不是信 frame 里的 `node` 字段。
- **在线状态只靠 last_seen**：现在 `online` 是"最近有活动"，不是"WS 在线"。N-1 里把连接表暴露成
  `/api/v1/nodes` 的 `online`（网关内存里就有）。
- **没有统一的看护**：每个 node 的插件崩了没人知道；建议每台机器 systemd `Restart=on-failure` +
  网关侧 node 离线超过 N 分钟推一条系统消息给 owner。

## 当前接入状态（2026-10-27 13:20）

> ⚠️ 下表是**接入当时**的历史读数。owner 2026-11-23 定下「节点一律 IP 直连、禁止 CF 隧道域名」后，
> 每台节点的生效地址都应为 `wss://<公网IP>:50191`（判据 `plugin_no_drift`）。历史上 m4 曾走隧道。

| node | 状态 | 备注 |
|---|---|---|
| node-1 | 在线 | default, ada（原有） |
| m1 | 在线 | 直连 203.0.113.10:50191 + HERMESLINK_CA_FILE；自检跑完一整轮 agent turn |
| devbox | 在线 | 同一套配置；ack 后回 "Gateway online"，自检进入 Reasoning |
| node-3（frp :6011） | 在线 | 自检回复 `pong ▉`，往返验证通过 |
| m4 | 在线（2026-10-27 20:07 起） | 历史上该机无直连出口，曾走 `HERMESLINK_PROXY` + 公网域名 `wss://gateway.example.com`；按 owner 口径须改为直连 |

## 验收（owner 视角的一句话）

> 拔掉 VPN、关掉 Telegram，App 里仍能看到每个 Hermes 的联系人，发一条消息在 10s 内有回复。

## 实测补充（2026-10-27 接 m1 时踩到的三件）

1. **`gateway.example.com` 在这台机器上解析不到**（`curl https://gateway.example.com/healthz` → 000），
   而直连 `https://203.0.113.10:50191/healthz` → 200。所以 node 的 `HERMESLINK_SERVER` 用**直连**地址，
   域名留给 App（手机侧 DNS 正常）。
2. **直连端点是自签证书**（App 用 `cert_pin`，插件用系统信任库）→ 会报
   `SSL: CERTIFICATE_VERIFY_FAILED`。插件新增 `HERMESLINK_CA_FILE`：把
   `~/.hermes/hermeslink-tls/cert.pem` 拷到 node 机器，指过去即可（证书 SAN 已含 203.0.113.10）。
3. **两个必需的环境变量**：`HERMESLINK_ALLOW_ALL_USERS=1`（否则 agent 回
   "I don't recognize you yet"）与 `HERMESLINK_HOME_CHANNEL=default`（否则回
   "No home channel is set"）。两者都不是可选装饰，缺一个就等于没接通。

## 生效网关地址来自哪里（读代码得出，不靠印象）

节点**没有**把网关地址写死在代码里。`plugin/hermeslink/adapter.py` 的 `HermesLinkAdapter.__init__`：

    self.server = str(extra.get("server") or _secret("HERMESLINK_SERVER")).strip().rstrip("/")

两处来源，`extra` 优先：

1. 那台机器 `~/.hermes/config.yaml` 的 `platforms.hermeslink.extra.server`（`extra`）；
2. 那台机器 `~/.hermes/.env` 的 `HERMESLINK_SERVER`（Hermes 的 scoped secret —— **不进
   `/proc/<pid>/environ`**，所以 `env | grep HERMESLINK` 看不到它；这正是"按常见路径找不到"的原因）。

`onboard-node.sh --apply` 写的是第 2 处。**禁止**把上面任一处设成 `wss://gateway.example.com`。

## 判据 `plugin_no_drift`（谁改回隧道会被机器抓）

- 判据本体：`tools/check_plugin_no_drift.py`（读节点生效地址的两处来源 + 仓库里 onboarding 的
  `SERVER=` 默认值，出现 `gateway.example.com` 即红）；门禁壳：`ops/checks/plugin_no_drift.sh`
  （治理仓 ops/checks/，由协调者从产品仓同路径复制）。
- 自带夹具（能红能绿）：`tools/check_plugin_no_drift.py --selftest` → A 隧道红 / B 直连绿 /
  C 混入一条红 / D 两种配置形态解析。
- 附件下载同样走直连：`plugin/tests/media_direct_preference_test.py`（`_ensure_local_media`
  直连优先，隧道 uri 仅作最后兜底）。
- 复跑：`ops/hlops run --kind check --gates plugin_no_drift --wait`。
