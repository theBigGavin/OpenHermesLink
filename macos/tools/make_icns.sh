#!/usr/bin/env bash
# 从 app/artwork/icon-source.jpg 生成 macOS 的 .icns（提交进仓库，打包时直接用）。
#
#   ./tools/make_icns.sh [源图]
#
# 为什么先生成再提交，而不是打包时现做：.icns 是构建产物没错，但它需要一个能跑的
# macOS 工具链（sips/iconutil）—— 把那一步留在开发机上，CI 和别的机器才有确定的输入。
set -euo pipefail
cd "$(dirname "$0")/.."

SRC="${1:-../app/artwork/icon-source.jpg}"
OUT="AppIcon.icns"
SET="$(mktemp -d)/AppIcon.iconset"
mkdir -p "$SET"

for sz in 16 32 64 128 256 512 1024; do
  sips -s format png -z "$sz" "$sz" "$SRC" --out "$SET/icon_${sz}x${sz}.png" >/dev/null
done
# Retina 变体：iconutil 要求 @2x 命名，否则 icns 里只有一组分辨率、Retina 上会糊。
sips -s format png -z 32 32 "$SRC" --out "$SET/icon_16x16@2x.png" >/dev/null
sips -s format png -z 64 64 "$SRC" --out "$SET/icon_32x32@2x.png" >/dev/null
sips -s format png -z 256 256 "$SRC" --out "$SET/icon_128x128@2x.png" >/dev/null
sips -s format png -z 512 512 "$SRC" --out "$SET/icon_256x256@2x.png" >/dev/null
sips -s format png -z 1024 1024 "$SRC" --out "$SET/icon_512x512@2x.png" >/dev/null

iconutil -c icns "$SET" -o "$OUT"
rm -rf "$(dirname "$SET")"
echo "生成 ${OUT}（$(wc -c < "${OUT}") B）"
