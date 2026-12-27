#!/usr/bin/env bash
# 构建 iOS 模拟器 .app（只在装了完整 Xcode 的 macOS 上跑；命令行工具不够）。
#
#   ./tools/build_sim_app.sh            # xcodebuild ios/HermesLink.xcodeproj → build/HermesLink.app
#   ./tools/build_sim_app.sh --preflight # 只读探测：Xcode / SDK / 模拟器数量，不编译
#
# 工程口径与仓库其余部分一致：
#   · 版本号只有一处来源：仓库根 VERSION / BUILD（与 Android/macOS 共用，见 tools/version.sh）；
#     build 时用 xcodebuild 的 MARKETING_VERSION / CURRENT_PROJECT_VERSION 覆盖进 Info.plist；
#   · 产物落 ios/build/HermesLink.app，供 run_link_selftest.sh / xcrun simctl 直接安装。
#
# 为什么单独一条脚本而不是让调用方自己敲 xcodebuild：门禁与人都要走**同一条**命令行，
# 否则"我本地能编"和"门禁编不过"就会各说各话。
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"      # 仓库根
IOS_DIR="$(cd "$(dirname "$0")/.." && pwd)"        # ios/
PROJECT="$IOS_DIR/HermesLink.xcodeproj"
APP="$IOS_DIR/build/HermesLink.app"
LOG="$IOS_DIR/build/build.log"

VERSION="$(cat "$ROOT/VERSION" 2>/dev/null || echo 0.0.0)"
BUILD="$(cat "$ROOT/BUILD" 2>/dev/null || echo 1)"

if ! command -v xcodebuild >/dev/null 2>&1 || ! xcode-select -p 2>/dev/null | grep -q "Xcode.app"; then
  echo "!! 没有完整 Xcode（xcodebuild/xcode-select 未指向 Xcode.app）—— 见 ops/docs/env-facts.md 的 mini_xcode_ready"
  echo "   xcode-select: $(xcode-select -p 2>/dev/null || echo '<无>')"
  exit 4
fi

if [ "${1:-}" = "--preflight" ]; then
  echo "== preflight（build_sim_app.sh）"
  echo "xcodebuild : $(xcodebuild -version 2>/dev/null | head -1)"
  echo "xcode-select: $(xcode-select -p)"
  echo "SDK        : $(xcrun --sdk iphonesimulator --show-sdk-path 2>/dev/null || echo '<无>')"
  echo "sims       : $(xcrun simctl list devices available 2>/dev/null | grep -cE 'iPhone|iPad' || true)"
  exit 0
fi

echo "== 编译（xcodebuild，Release / iphonesimulator，version=${VERSION} build=${BUILD}）"
mkdir -p "$IOS_DIR/build"
set +e
xcodebuild \
  -project "$PROJECT" \
  -target HermesLink \
  -configuration Release \
  -sdk iphonesimulator \
  -destination 'generic/platform=iOS Simulator' \
  MARKETING_VERSION="$VERSION" \
  CURRENT_PROJECT_VERSION="$BUILD" \
  CONFIGURATION_BUILD_DIR="$IOS_DIR/build" \
  build >"$LOG" 2>&1
RC=$?
set -e
if [ "$RC" -ne 0 ] || [ ! -d "$APP" ]; then
  echo "!! xcodebuild 失败（rc=$RC）—— 末尾日志："
  tail -25 "$LOG" | sed 's/^/    /'
  exit 4
fi
grep -E "BUILD SUCCEEDED|warning: .*sysroot" "$LOG" | tail -3 || true

echo "== 产物"
ls -l "$APP"
BIN_BYTES="$(wc -c < "$APP/HermesLink" | tr -d ' ')"
echo "app_bin_bytes=$BIN_BYTES"
echo "app_plist_version=$(/usr/libexec/PlistBuddy -c 'Print :CFBundleShortVersionString' "$APP/Info.plist" 2>/dev/null || echo '?')"
echo "app_plist_build=$(/usr/libexec/PlistBuddy -c 'Print :CFBundleVersion' "$APP/Info.plist" 2>/dev/null || echo '?')"
