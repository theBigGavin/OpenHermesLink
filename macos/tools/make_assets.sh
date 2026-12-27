#!/usr/bin/env bash
# 从 AppIcon.icns 生成 Assets.car（通知横幅 / 系统 UI 用的是它，不是 icns 本身）。
#
# 为什么要有这一步（2026-10-30 实测）：App bundle 里只放 Resources/AppIcon.icns 时，
# 系统通知横幅左侧是**灰色空白方块**；补上 Assets.car + Info.plist 的 CFBundleIconName
# 之后，同一份图标才在横幅里出现。macOS 26 的系统 UI 走资产目录这条路径。
#
# 产物提交进仓库（与 AppIcon.icns 同理）：打包机不需要 Xcode 的 actool，CI 也有确定输入。
# 需要：Xcode（actool）。
#
#   ./tools/make_assets.sh
set -euo pipefail
cd "$(dirname "$0")/.."

SRC="AppIcon.icns"
OUT="Assets.car"
ACTOOL="/Applications/Xcode.app/Contents/Developer/usr/bin/actool"
[ -x "$ACTOOL" ] || { echo "缺 actool（需要 Xcode）"; exit 1; }
[ -f "$SRC" ] || { echo "缺 ${SRC}（先跑 tools/make_icns.sh）"; exit 1; }

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
iconutil -c iconset "$SRC" -o "$TMP/AppIcon.iconset"
mkdir -p "$TMP/Icon.xcassets/AppIcon.appiconset"
cp "$TMP/AppIcon.iconset"/*.png "$TMP/Icon.xcassets/AppIcon.appiconset/"
cat > "$TMP/Icon.xcassets/Contents.json" <<'JSON'
{"info":{"version":1,"author":"xcode"}}
JSON
cat > "$TMP/Icon.xcassets/AppIcon.appiconset/Contents.json" <<'JSON'
{"images":[
{"size":"16x16","idiom":"mac","filename":"icon_16x16.png","scale":"1x"},
{"size":"16x16","idiom":"mac","filename":"icon_16x16@2x.png","scale":"2x"},
{"size":"32x32","idiom":"mac","filename":"icon_32x32.png","scale":"1x"},
{"size":"32x32","idiom":"mac","filename":"icon_32x32@2x.png","scale":"2x"},
{"size":"128x128","idiom":"mac","filename":"icon_128x128.png","scale":"1x"},
{"size":"128x128","idiom":"mac","filename":"icon_128x128@2x.png","scale":"2x"},
{"size":"256x256","idiom":"mac","filename":"icon_256x256.png","scale":"1x"},
{"size":"256x256","idiom":"mac","filename":"icon_256x256@2x.png","scale":"2x"},
{"size":"512x512","idiom":"mac","filename":"icon_512x512.png","scale":"1x"},
{"size":"512x512","idiom":"mac","filename":"icon_512x512@2x.png","scale":"2x"}
],"info":{"version":1,"author":"xcode"}}
JSON

mkdir -p "$TMP/out"
"$ACTOOL" --compile "$TMP/out" --app-icon AppIcon --platform macosx --target-device mac \
    --minimum-deployment-target 13.0 --output-partial-info-plist "$TMP/out/partial.plist" \
    "$TMP/Icon.xcassets" >/dev/null
cp "$TMP/out/Assets.car" "$OUT"
echo "生成 ${OUT}（$(wc -c < "$OUT") B）"
