# nginx 前置（50191）

`nginx` 独占公网 `50191`（TLS 终结），网关退到 `127.0.0.1:8890`（循环回环）。
一个 `(addr, port)` 只能有一个监听者，所以"共用端口"只能是 nginx 在前、网关在后。

生效步骤（已在本机执行）：

1. 装 nginx，配置放 `/etc/nginx/conf.d/hermeslink.conf`（本目录同名文件是副本）
2. `HERMESLINK_DIRECT_PORT=` 置空 → 网关不再自己监听 50191（备份 `~/.hermes/hermeslink-gw.env.bak-20261028-nginx`）
3. `systemctl --user restart hermeslink-gw` → `nginx -s stop && nginx`

证书必须沿用 `~/.hermes/hermeslink-tls/cert.pem`：App 钉的是它的指纹，重新生成会让所有客户端失联。

## 实测

| 项 | 读数 |
|---|---|
| `/healthz` 经 nginx | 200 / 8.7 ms |
| `/api/v1/contacts` | 200 / 49 ms / 9 个 |
| 2 MB 媒体上传 | 200 / 38 ms |
| App 冷启动连 `https://203.0.113.10:50191` | 正常，联系人（5 节点）加载出来 |

回滚：恢复 `HERMESLINK_DIRECT_PORT=50191` → `systemctl --user restart hermeslink-gw` → `nginx -s stop`。
