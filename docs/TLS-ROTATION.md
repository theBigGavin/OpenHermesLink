# 证书轮换 runbook（gw 直连面）

**这份文件支撑什么决策**：换 gw 的直连证书时，怎么做不会把 client 和 node 打成两半。
2026-11-01 两次断线都是"服务端已换、网关发布值没换"造成的，别再靠记忆。

## 三个角色，三种信任

| 角色 | 怎么信 gw | 谁受影响 |
|---|---|---|
| **client**（安卓/iOS/Mac/pad/Win/Linux） | 直连面**钉 leaf 指纹**；pin 来自 `PinnedTls.DEFAULT_PIN`（编译期）或配对被服务端覆盖的 `directPin` | 换 leaf 就要换 pin |
| **node**（m1/m4/devbox/node-3/node-1） | `HERMESLINK_CA_FILE` 指向一本 CA（可多本拼接） | 换签发者就要换 CA 文件 |
| **隧道**（gateway.example.com） | Let's Encrypt，走系统信任库 | 不受自签证书影响 |

## 硬规则

1. **`cert_pin` 只在网关启动时算一次。** 换 `cert.pem` 后不重启网关，网关会继续发布旧 pin，
   而 nginx 已经在服务新证书 —— client 一刷新 pin 就被自己钉死。
2. **顺序不可反，三步 60 秒内做完**：
   ```
   装新 cert.pem  →  重启 hermeslink-gw（先让发布值变新）  →  nginx -s reload（再让服务值变新）
   ```
   反过来做（先 reload nginx）= 必然出现一段"服务新、发布旧"的窗口。
3. **node 的 CA 文件要能同时验新旧**：先追加新 CA（保留旧），再换服务端证书；否则重连即断。
4. **证书动作只有一个执行者**。两个 agent 同时改 cert.pem / nginx，结果就是 pin 漂移。
5. **发布的不是一张叶子，是部署服务的全部叶子。** 网关的 `cert_pins` 必须覆盖 `50191` 按 SNI
   服务的每一张证书：IP 端点（`HERMESLINK_TLS_CERT`）、域名腿（`HERMESLINK_TLS_CERT_ALT`）、
   以及 `HERMESLINK_TLS_CERTS`（逗号列表）里列的每一张（如 `*.d` 的 `d-wild.pem`）。漏一张 =
   连那个命名空间的客户端全报「证书不受信任」（2026-11-25：所有小程序页面全黑，就是因为
   `d-wild` 从没发布）。换证书/加站点后复跑 `ops/checks/miniapp_hosts_trusted.sh` +
   `gw/tests/cert_pins_test.py`。

## client 卡 pin 的自救（用户侧三步）

1. 设置里**删掉 IP 直连**（只留隧道）→ 重连成功；
2. 连上后客户端会重新拉 `/api/v1/endpoints`，把 `directPin` 刷成当前值；
3. 再把直连地址加回来，连接保持。

## node 入口

| node | 入口 |
|---|---|
| m1 | `ssh gavin@100.77.231.82`（Tailscale） |
| m4 | `ssh m4`（frpc stcp `127.0.0.1:6010`） |
| devbox | `ssh gavin@100.94.130.34`（Tailscale） |
| node-3 | `ssh -p 6011 gavin@127.0.0.1`（frpc stcp，gavin-Surface-Pro-3） |

## 回滚

`~/.hermes/hermeslink-tls/bak-<时间>/` 保留每次轮换前的 cert/key；回滚 = 拷回 + 按第 2 条的三步顺序执行。
