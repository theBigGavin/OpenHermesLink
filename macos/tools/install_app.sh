#!/bin/bash
# 把 build 出来的 .app 装到 /Applications 并**刷新 LaunchServices 注册**。
#
# 为什么必须要刷新：ditto 覆盖 bundle 不会让 LaunchServices 重读 Info.plist/图标，
# 系统继续用缓存里那份（可能是不带图标的旧记录），表现就是"通知/程序坞里没有 App 图标"。
# 手工双击安装的人不会踩到，脚本反复覆盖的人一定踩到。
set -e
APP="${1:-build/HermesLink.app}"
DEST=/Applications/HermesLink.app
LSR=/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister

pkill -f "$DEST/Contents/MacOS/HermesLink" 2>/dev/null || true
sleep 1
rm -rf "$DEST"
ditto "$APP" "$DEST"
[ -x "$LSR" ] && "$LSR" -f "$DEST"
echo "installed $DEST"
