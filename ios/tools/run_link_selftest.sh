#!/usr/bin/env bash
# 在 iOS 模拟器里起 HermesLink 并跑一条到网关的链路自测，打印读数。
# 只在装了完整 Xcode 的 macOS 上跑（需要 xcrun simctl）。
#
# 用法：
#   HERMESLINK_GATEWAY_BASE=https://… HERMESLINK_DEVICE_ID=d_… HERMESLINK_DEVICE_SECRET=… \
#     ./tools/run_link_selftest.sh
#   SIM_DEVICE=<udid>   指定模拟器（默认取第一个可用 iPhone）
#   SKIP_BUILD=1        不重新编译，用 build/HermesLink.app
#   HERMESLINK_CREDS_FILE=<path>  从 macOS 端 credentials.json 读 base/deviceId/secret（设备名与 mac 端同构）
#
# 判据 `ios_app_builds_and_runs` 驱动本脚本：构建成功 + 模拟器启动 + 应用日志里出现
# `ios_link=PASS`（连接/认证/hello/收帧都通）。
set -euo pipefail

IOS_DIR="$(cd "$(dirname "$0")/.." && pwd)"
APP="$IOS_DIR/build/HermesLink.app"
BUNDLE_ID="cd.hermes.hermeslink.ios"

if ! command -v xcrun >/dev/null 2>&1 || ! xcodebuild -version >/dev/null 2>&1; then
  echo "!! 没有完整 Xcode —— 见 ops/docs/env-facts.md 的 mini_xcode_ready"
  exit 4
fi

# 凭据：优先显式环境变量；否则从 macOS 端 credentials.json 读（不打印任何秘密值）。
if [ -n "${HERMESLINK_CREDS_FILE:-}" ] && [ -f "${HERMESLINK_CREDS_FILE}" ]; then
  _read_json() { /usr/bin/python3 -c "import json,sys;print(json.load(open(sys.argv[1])).get(sys.argv[2],''))" "$1" "$2" 2>/dev/null || true; }
  HERMESLINK_GATEWAY_BASE="${HERMESLINK_GATEWAY_BASE:-$(_read_json "$HERMESLINK_CREDS_FILE" server)}"
  HERMESLINK_DEVICE_ID="${HERMESLINK_DEVICE_ID:-$(_read_json "$HERMESLINK_CREDS_FILE" deviceId)}"
  HERMESLINK_DEVICE_SECRET="${HERMESLINK_DEVICE_SECRET:-$(_read_json "$HERMESLINK_CREDS_FILE" secret)}"
fi
if [ -z "${HERMESLINK_GATEWAY_BASE:-}" ] || [ -z "${HERMESLINK_DEVICE_ID:-}" ] || [ -z "${HERMESLINK_DEVICE_SECRET:-}" ]; then
  echo "BLOCKED credentials_missing（gateway base / device id / secret 三者缺一）"
  echo "  传法：HERMESLINK_CREDS_FILE=~/Library/Application\\ Support/HermesLink/credentials.json 或显式 env"
  exit 4
fi

if [ "${SKIP_BUILD:-0}" != "1" ]; then
  "$IOS_DIR/tools/build_sim_app.sh"
fi
[ -d "$APP" ] || { echo "!! 缺 $APP（先跑 build_sim_app.sh）"; exit 4; }

# 选模拟器：SIM_DEVICE 优先，否则第一个可用 iPhone。
UDID="${SIM_DEVICE:-}"
if [ -z "$UDID" ]; then
  UDID="$(xcrun simctl list devices available | grep -Eo '[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12}' | head -1)"
fi
[ -n "$UDID" ] || { echo "!! 没有可用 iOS 模拟器（xcrun simctl list devices available）"; exit 4; }
echo "sim_device=$UDID"

xcrun simctl bootstatus "$UDID" -b >/dev/null 2>&1 || true
echo "== 安装"
xcrun simctl install "$UDID" "$APP"
echo "== 启动（--link-selftest，--console 透传 stdout）"
set +e
SIMCTL_CHILD_HERMESLINK_IOS_SELFTEST=1 \
SIMCTL_CHILD_HERMESLINK_GATEWAY_BASE="$HERMESLINK_GATEWAY_BASE" \
SIMCTL_CHILD_HERMESLINK_DEVICE_ID="$HERMESLINK_DEVICE_ID" \
SIMCTL_CHILD_HERMESLINK_DEVICE_SECRET="$HERMESLINK_DEVICE_SECRET" \
  xcrun simctl launch --console --terminate-running-process "$UDID" "$BUNDLE_ID"
RC=$?
set -e
echo "app_exit=$RC"
exit "$RC"
