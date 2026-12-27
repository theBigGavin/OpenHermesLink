#!/usr/bin/env bash
# 把一个 Hermes 接入 HermesLink（NODE-1 的第一步）。默认只打印计划，什么都不改。
#
#   tools/onboard-node.sh --dry-run --node m4max
#   tools/onboard-node.sh --apply   --node m4max --server wss://<public-ip>:50191 --token <TOKEN>
#
# 三步（按这套 Hermes 的真实形状，不按文档猜）：
#   1) 插件目录 → ~/.hermes/plugins/hermeslink
#   2) ~/.hermes/.env 写 HERMESLINK_SERVER / _TOKEN / _NODE / _PROFILES（已有 key 就替换那一行）
#   3) ~/.hermes/config.yaml 的 plugins.enabled 里加 hermeslink-platform（幂等）
#
# ⚠️ 节点一律 **IP 直连**（`wss://<公网IP>:50191`，自签证书），**绝不**用 CF 隧道域名
#   `gateway.example.com`：隧道绕海外 Cloudflare 边缘，国内节点慢好几倍（owner 硬口径 2026-11-23）。
#   直连端点需要 `HERMESLINK_CA_FILE` 指到网关证书副本（或临时 `HERMESLINK_INSECURE=1`），
#   见 plugin/hermeslink/adapter.py 的 `_ssl_context`。中继直连腿 `203.0.113.10:50191`
#   见治理仓 ops/docs/env-facts.md §3。
#   这个默认值会被 `ops/checks/plugin_no_drift` 判据扫描：改回隧道域名即红。
#
# 为什么不是写 `platforms:` 块：这套 Hermes 用 plugins.enabled 开平台插件，凭据走 .env 的
# secret scope（adapter 的 _secret() 先查 scoped secret、再退回 os.environ）。写成 platforms 块的
# 后果是"配置看着对、插件根本没加载"，现象就是 node 永远 offline——第一版脚本就是这么错的。
set -uo pipefail

NODE_ID=""
# 默认直连 IP（owner 硬口径：节点不走 CF 隧道）。`--server` 或 HERMESLINK_SERVER 可覆盖。
SERVER="${HERMESLINK_SERVER:-wss://203.0.113.10:50191}"
TOKEN=""
PROFILE="default"
APPLY=0
HERMES_HOME="${HERMES_HOME:-$HOME/.hermes}"
PLUGIN_SRC="$(cd "$(dirname "$0")/.." && pwd)/plugin/hermeslink"

while [ $# -gt 0 ]; do
    case "$1" in
        --dry-run) APPLY=0 ;;
        --apply)   APPLY=1 ;;
        --node)    NODE_ID="${2:-}"; shift ;;
        --server)  SERVER="${2:-}"; shift ;;
        --token)   TOKEN="${2:-}"; shift ;;
        --profile) PROFILE="${2:-}"; shift ;;
        --plugin)  PLUGIN_SRC="${2:-}"; shift ;;
        *) echo "unknown arg: $1" >&2; exit 2 ;;
    esac
    shift
done

[ -n "$NODE_ID" ] || { echo "!! --node is required (a stable id, e.g. m4max)" >&2; exit 2; }
[ -d "$PLUGIN_SRC" ] || { echo "!! plugin dir not found: $PLUGIN_SRC" >&2; exit 2; }
CONFIG="$HERMES_HOME/config.yaml"

echo "== plan =="
echo "node id      : $NODE_ID"
echo "gateway      : $SERVER"
echo "profile(s)   : $PROFILE"
echo "plugin src   : $PLUGIN_SRC"
echo "plugin dst   : $HERMES_HOME/plugins/hermeslink"
echo "config       : $CONFIG"
if grep -q '^  hermeslink:' "$CONFIG" 2>/dev/null; then
    echo "config state : a 'hermeslink' platform block already exists (will NOT touch it)"
fi

if [ "$APPLY" -ne 1 ]; then
    echo
    echo "dry-run: nothing written. Re-run with --apply to copy the plugin and add the platform block."
    exit 0
fi

[ -n "$TOKEN" ] || { echo "!! --token is required with --apply" >&2; exit 2; }

set -e
mkdir -p "$HERMES_HOME/plugins"
rm -rf "$HERMES_HOME/plugins/hermeslink"
cp -a "$PLUGIN_SRC" "$HERMES_HOME/plugins/hermeslink"
echo "-- plugin copied"

# Credentials + enablement. Two files, because that is where this stack reads them from:
#   ~/.hermes/.env         → HERMESLINK_SERVER/_TOKEN/_NODE/_PROFILES (scoped secret store)
#   ~/.hermes/config.yaml  → plugins.enabled += hermeslink-platform
ENVFILE="$HERMES_HOME/.env"
[ -f "$ENVFILE" ] || { echo "!! no $ENVFILE on this host — is Hermes installed for this user?" >&2; exit 2; }
cp "$ENVFILE" "$ENVFILE.bak-$(date +%Y%m%d-%H%M%S)"
python3 - "$ENVFILE" "$SERVER" "$TOKEN" "$NODE_ID" "$PROFILE" <<'PY'
import sys, pathlib, re
path, server, token, node, profiles = sys.argv[1:6]
p = pathlib.Path(path)
lines = p.read_text().splitlines()
want = {"HERMESLINK_SERVER": server, "HERMESLINK_TOKEN": token,
        "HERMESLINK_NODE": node, "HERMESLINK_PROFILES": profiles}
seen, out = set(), []
for line in lines:
    m = re.match(r"^([A-Z0-9_]+)=", line)
    if m and m.group(1) in want:
        key = m.group(1); seen.add(key); out.append(f"{key}={want[key]}")
    else:
        out.append(line)
for key, val in want.items():
    if key not in seen:
        out.append(f"{key}={val}")
p.write_text("\n".join(out) + "\n")
print("-- env updated:", ", ".join(sorted(want)))
PY

python3 - "$CONFIG" <<'PY'
import sys, pathlib, re
p = pathlib.Path(sys.argv[1])
text = p.read_text()
if "hermeslink-platform" in text:
    print("-- plugins.enabled already lists hermeslink-platform"); sys.exit(0)
pathlib.Path(str(p) + ".bak-onboard").write_text(text)
# Two shapes exist in the fleet: `enabled: []` (m1) and `enabled:` + list items (this host). Handle both.
inline = re.search(r"^  enabled:\s*\[\]\s*$", text, re.M)
if inline:
    text = text[:inline.start()] + "  enabled:\n    - hermeslink-platform" + text[inline.end():]
else:
    m = re.search(r"^plugins:\s*\n(?:  .*\n)*?  enabled:\s*\n((?:    - .*\n)*)", text, re.M)
    if not m:
        print("!! could not find a 'plugins.enabled' block (neither [] nor a list)"); sys.exit(1)
    text = text[:m.end(1)] + "    - hermeslink-platform\n" + text[m.end(1):]
p.write_text(text)
print("-- plugins.enabled += hermeslink-platform")
PY

echo
echo "next:"
echo "  1) restart Hermes on this host"
echo "  2) check   : curl -s -H \"Authorization: Bearer <APP_TOKEN>\" <gateway>/api/v1/nodes | grep $NODE_ID"
echo "  3) round trip: send a message from the App to this node's profile; expect a reply within 10s"
