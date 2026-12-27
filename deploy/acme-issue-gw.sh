#!/usr/bin/env bash
# 为网关的直连端点签一张**公信**证书（Let's Encrypt，DNS-01，经 Cloudflare）。
#
#   ./deploy/acme-issue-gw.sh [域名]
#
# 为什么走 DNS-01：这台机的 80/443 都不属于我们（443 是别人的站点，80 被占用），
# HTTP-01 和 TLS-ALPN-01 都不可行；而 *.d.example.com 本来就是灰云（DNS only），
# 加一条 TXT 记录不影响任何现有流量。
#
# 需要：~/.hermes/acme.env 里有一行 CF_API_TOKEN=...（Zone.DNS:Edit，仅限 example.com）。
# 产物：~/.hermes/hermeslink-tls/le.pem / le.key —— 由 nginx 的两个 server 块共同使用。
set -euo pipefail

DOMAIN="${1:-gw.example.com}"
ENVF="$HOME/.hermes/acme.env"
TLS_DIR="$HOME/.hermes/hermeslink-tls"
ACME="$HOME/.acme.sh/acme.sh"

[ -f "$ACME" ] || { echo "缺少 acme.sh：先跑 curl https://get.acme.sh | sh"; exit 1; }
[ -f "$ENVF" ] || { echo "缺少 $ENVF（里面要有一行 CF_API_TOKEN=...）"; exit 1; }

set -a; . "$ENVF"; set +a
[ -n "${CF_API_TOKEN:-}" ] || { echo "$ENVF 里没有 CF_API_TOKEN"; exit 1; }
# acme.sh 的 dns_cf 读 CF_Token；我们存的是 CF_API_TOKEN，这里转一次，避免两套命名。
export CF_Token="$CF_API_TOKEN"

echo "== 签发 $DOMAIN（DNS-01 / Cloudflare）"
"$ACME" --issue --dns dns_cf -d "$DOMAIN" --server letsencrypt --keylength ec-256 --force \
  || { echo "签发失败：看上面 acme.sh 的报错（常见是 token 权限不对或 zone 不对）"; exit 2; }

echo "== 安装到 $TLS_DIR 并 reload nginx"
"$ACME" --install-cert -d "$DOMAIN" --ecc \
  --key-file       "$TLS_DIR/le.key" \
  --fullchain-file "$TLS_DIR/le.pem" \
  --reloadcmd      "sudo /usr/sbin/nginx -s reload"

chmod 600 "$TLS_DIR/le.key"
ls -l "$TLS_DIR/le.pem" "$TLS_DIR/le.key"

echo "== 自检（不带 -k 必须 200）"
curl -sS --max-time 10 "https://${DOMAIN}:50191/healthz" -o /dev/null -w "  healthz=%{http_code} t=%{time_total}s\n"
echo "  证书:"
openssl s_client -connect "${DOMAIN}:50191" -servername "$DOMAIN" </dev/null 2>/dev/null \
  | openssl x509 -noout -issuer -subject -dates | sed 's/^/    /'
