# App 专用域名空间：*.d.example.com（已上线）

## 两条通道互不干扰

| 通道 | 走法 | 证书 |
|---|---|---|
| 浏览器 | `<name>.example.com` → Cloudflare → 节点隧道 | 公信证书（不变） |
| App 小应用 | `<name>.d.example.com:50191` → nginx（本机） → origin | 自签通配符，App 按指纹放行 |

文件：`~/.hermes/hermeslink-tls/d-wild.{pem,key}`（SAN `*.d.example.com`，825 天）。
SPKI 指纹 `zSbQdpd0YfPg7Z+aa2r0Teb/za5JcQ/k5AE9ajozd5s=`，证书 DER-SHA256 `50685lbXz7frApvfaiDf7XVwezeXSC5Qb6mSy504D2o=`。

## 远端节点怎么接（不开任何公网端口）

systemd 用户单元 `hermeslink-fwd-{node-3,m1,devbox,m4}.service`，各自一条 `ssh -N -L 127.0.0.1:2xxxx:...`
经现有 frp STCP 转发到节点本地端口；nginx 的 `map $host $hl_origin` 指到这些回环端口。

## 实测（公网 DNS，非 --resolve）

| 主机 | 代码 | 耗时 |
|---|---|---|
| ss.d | 200 | 0.26 s |
| 360wiki.d | 200 | 0.06 s |
| carbonhub.d | 200 | 0.03 s |
| infra.d | 200 | 0.08 s |
| maoge.d | 200 | 0.02 s |
| mrd.d | 200 | 0.40 s |
| web.d | 200 | 0.23 s |
| use.d | 200 | 0.50 s |
| douy.d | 200 | 0.25 s |
| image.d | 200 | 0.30 s |
| office.d / lab-apex.d / llmcc.d / times.d | 301/302（登录或跳转，属正常） | 0.28–1.66 s |

App 内实测：`use`（m4，经 ssh 转发）完整渲染并拉到 `/data.json`；同一批主机的对比是经 Cloudflare 每请求 1–5 s。

## 注意

- `203.0.113.10:443` 属于别人的站点（`*.lqai.cn`），所以 d. 域名必须带 `:50191`。
- 自签证书只被 App 放行（`MiniAppPins`，SAF 里比对 DER-SHA256）；浏览器不认这些 d. 名字也不用认。

## 一个端口只能有一张证书（2026-10-29 修）

`50191` 上原本有两个 server 块：默认块（`server_name _`）用 `cert.pem`，`*.d.example.com`
块用 `d-wild.pem`。客户端只保存**一个**指纹，于是：

- 走主机名（`ss.d.example.com:50191`）的客户端拿到 `d-wild`；
- 走 IP（`203.0.113.10:50191`）的客户端落到默认块，拿到 `cert.pem`。

两边指纹不同，必有其一失败。表现是 Mac 端自更新报 "certificate for this server is invalid"，
而同一台机器走隧道一切正常。

现在两处都用 `d-wild.pem`，网关 `HERMESLINK_TLS_CERT` 也指向它，三处一致：

```
openssl s_client -connect 203.0.113.10:50191            → 50685lbX…
openssl s_client -connect 203.0.113.10:50191 -servername ss.d.example.com → 50685lbX…
GET /api/v1/endpoints → cert_pin                          → 50685lbX…
```

客户端的指纹来自配对时的快照，所以在 `CredentialsStore.refresh` 里每次启动重新拉一次
`/api/v1/endpoints`（走隧道问，不依赖指纹）。指纹换过而客户端不刷新 = 直连永远失败。

## 客户端只有一个指纹槽位 → 网关下发两张（2026-10-29）

`50191` 上有两张叶子：IP 端点用 `cert.pem`（`CA:FALSE`，自签），`*.d.example.com` 用
`d-wild.pem`（`CA:TRUE`，当初为了让 `curl --cacert` 能拿它当锚点才这么签的）。

客户端保存的是**一个** pin。所以网关现在下发两个：

```json
{"cert_pin": "<主>", "cert_pins": ["<IP 那张>", "<d 域名那张>"], "direct": [...]}
```

- `cert_pin` 保持单值，老客户端（手机上的 okhttp 实现）行为不变；
- 新客户端按集合接受——两张都是我们自己的证书，连哪个地址就看见哪张。

改这一条的起因：曾把默认 server 块换成 `d-wild`，结果手机钉的是 `cert.pem`，直连握手失败、
且重试循环不会退回隧道，表现为"发消息一直重试中"。已回滚默认块。

## 未解决：.app 里连不上直连端点（macOS ATS）

同一个二进制：

- 裸跑（`swift run` / `.build/release/HermesLink`）：直连 `203.0.113.10:50191` 正常，~20ms；
- 打进 `.app`（ad-hoc 签名）后：直连报 `NSURLErrorDomain -1200`，
  底层 `-9802`（errSSLNoRootCert），即使 `NSAppTransportSecurity.NSAllowsArbitraryLoads=true`
  且 URLSession 的挑战回调已按指纹放行。

自更新已经为此加了退路（清单里同时给 `url`（直连）和 `url_public`（隧道），
客户端先直连、失败再走隧道），实测直连失败后隧道成功完成换包。
但**日常 API 流量在 .app 里仍然走隧道**（~1s 而不是 ~20ms）。要根治需要一张公信 CA 签的证书
（比如给直连端点一个真实域名 + Let's Encrypt），不能靠自签 + 指纹。

## 端口上三张证书，按 SNI 分流（2026-10-29 事故后的定稿）

`50191` 现在有三个 server 块，各自一张证书。这不是"没统一"，而是因为
**客户端钉的指纹和它的连接能力绑定死了**：一个客户端如果连不上，就没法刷新指纹。

| 客户端 | 连的地址 | 证书 | 谁认 |
|---|---|---|---|
| 安卓（okhttp + 指纹） | `https://203.0.113.10:50191` | `cert.pem`（自签，CA:FALSE） | 指纹 `zA0+AVE/…` |
| Mac / iOS（.app，ATS） | `https://gw.example.com:50191` | `le.pem`（Let's Encrypt） | 系统根，无需指纹 |
| 小应用（WebView） | `https://<slug>.d.example.com:50191` | `d-wild.pem`（自签，CA:TRUE） | 指纹 `50685lbX…` |

当天的事故：把默认块也换成 `le.pem` 之后，IP 端点发的证书与域名不匹配（Let's Encrypt
不能给 IP 签证书），安卓握手失败 → 连不上 → **也就刷不到新指纹**，死锁在"一直重试"。
教训：换证书前先确认"每个客户端都有一条不依赖该证书的可用路径"。

同一端口多张证书靠 SNI 分流，IP 直连走默认块（`server_name _`），不会串。

## 每张被服务的叶子都要发布 pin（2026-11-25 定稿）

上面那张 SNI 表是**契约**：`50191` 上被服务的每一张叶子，都必须出现在网关的 `cert_pins` 里，
否则连到那个地址的客户端一定报「证书不受信任」。

事故：nginx 给 `*.d` 站点发 `d-wild.pem`，而网关配置只认 `cert.pem + le.pem` 两张 —— 于是
`d-wild` 的指纹从没发布过，**所有小程序**（15 个 host）页面全黑。四条已登记判据（映射/转发/端口/
端到端）当时全绿，因为它们都不看证书。

网关现在支持任意张数（`gw/hermeslink_gateway/config.py`）：

| env | 含义 |
|---|---|
| `HERMESLINK_TLS_CERT` | 主叶子；同时是给老客户端的单值 `cert_pin` |
| `HERMESLINK_TLS_CERT_ALT` | 历史第二槽（保留给既有部署） |
| `HERMESLINK_TLS_CERTS` | **逗号分隔的叶子路径列表**（N>2 的正解；加站点/加证书就加这里） |
| `HERMESLINK_TLS_PINS` | 显式 base64 指纹（只给本进程读不到的自签叶子兜底；能手给路径就别手给指纹） |

判据：

- 现场：`ops/checks/miniapp_hosts_trusted.sh` —— 对每个小程序 host 做一次 `openssl s_client`，
  取叶子指纹，逐条断言在 `cert_pins` 里（2026-11-25 15/15 绿）。
- hermetic：`gw/tests/cert_pins_test.py`（`ops/checks/cert_pins_test.sh` 转发）—— 临时自签几张
  叶子构造 `Settings`，断言 N 张都被发布、反向断言未发布的叶子判「不受信」。

换证书 / 加站点都必须过上面两条判据；`HERMESLINK_TLS_CERTS` 漏一张 = 那一类地址的客户端全黑。

## 待办

客户端指纹策略应改成：**系统信任链能过就不要求指纹**，只有自签端点才比对指纹。
否则每次证书轮换都要冒"把老客户端锁死"的风险（需要发一版 APK）。
