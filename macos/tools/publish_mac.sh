#!/usr/bin/env bash
# 发布 macOS 版：上传 dmg 到网关媒体库，再写一份平台专属更新清单。
#
#   ./tools/publish_mac.sh 0.4.0 4 "更新说明"
#
# 清单写在哪：默认 ~/.hermes/hermeslink-latest-app-macos.json（网关 `?platform=macos` 读它）。
# 与 Android 的清单分开是刻意的 —— 同一份清单会让 Mac 端拿到 APK 的下载链接。
set -euo pipefail

# 默认版本/构建号来自仓库根的 VERSION / BUILD（与 Android 同一套，见 tools/version.sh）。
# 参数仍可传（临时验证包），正式发布不传。
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
VERSION="${1:-$(cat "$ROOT/VERSION" 2>/dev/null)}"
BUILD="${2:-$(cat "$ROOT/BUILD" 2>/dev/null)}"
NOTES="${3:-}"
[ -n "$VERSION" ] && [ -n "$BUILD" ] || { echo "缺少 VERSION/BUILD：先跑 tools/version.sh get" >&2; exit 1; }
cd "$(dirname "$0")/.."

: "${HERMESLINK_GATEWAY:=https://127.0.0.1:50191}"
: "${HERMESLINK_TOKEN_FILE:=$HOME/.hermes/hermeslink-gw.env}"

# shellcheck disable=SC1090
set -a; . "$HERMESLINK_TOKEN_FILE"; set +a
TOKEN="${HERMESLINK_APP_TOKEN:?缺少 HERMESLINK_APP_TOKEN}"

if [ "${SKIP_BUILD:-0}" = "1" ]; then
  echo "== 跳过打包（SKIP_BUILD=1，用 build/ 里已有的 dmg）"
elif [ "$(uname -s)" = "Darwin" ]; then
  echo "== 打包"
  ./tools/make_app.sh "$VERSION" "$BUILD" | tail -3
else
  # 非 macOS（发版链跑在 Linux 网关机）：macOS 只能在 Mac 上编（Xcode 工具链）。自动驱动 m1
  # 构建并取回 dmg，不再以"提示人手工做"结束；任一步失败即非 0 退出并保留原样读数。
  # ssh 别名 m1 见 ops/docs/env-facts.md#1；m1 上的副本见 docs/MACHINE-LAYOUT.md
  # （~/hermes_space/hermeslink，rsync 快照）。MAC_REMOTE_DIR 与
  # ops/checks/markdown_parity_android.sh 同口径（远端仓库根，可用环境变量覆盖）。
  # 要直接用 build/ 里已有的 dmg 跳过这段，显式设 SKIP_BUILD=1。
  MAC_REMOTE_DIR="${MAC_REMOTE_DIR:-/Users/gavin/hermes_space/hermeslink}"
  echo "== 非 macOS（$(uname -s)）：在 m1 上构建 dmg"
  ssh m1 "cd '$MAC_REMOTE_DIR/macos' && ./tools/make_app.sh $VERSION $BUILD" \
    || { rc=$?; echo "!! mac 构建失败：ssh m1 make_app.sh（rc=$rc），原样读数见上" >&2; exit "$rc"; }
  mkdir -p build
  scp "m1:$MAC_REMOTE_DIR/macos/build/HermesLink-$VERSION-$BUILD.dmg" build/ \
    || { rc=$?; echo "!! mac dmg 回传失败：scp（rc=$rc），原样读数见上" >&2; exit "$rc"; }
fi
DMG="build/HermesLink-${VERSION}-${BUILD}.dmg"
SIZE=$(wc -c < "$DMG" | tr -d ' ')   # BSD 的 stat -f%z 在 Linux 上没有，用 wc 两头都能跑
if command -v sha256sum >/dev/null; then SHA=$(sha256sum "$DMG" | awk '{print $1}'); else SHA=$(shasum -a 256 "$DMG" | awk '{print $1}'); fi
echo "dmg: $DMG ($SIZE B, sha256 ${SHA:0:12}…)"

echo "== 上传"
RESP=$(curl -sk -X POST "${HERMESLINK_GATEWAY%/}/api/v1/media" \
  -H "Authorization: Bearer ${TOKEN}" \
  -H "Content-Type: application/octet-stream" \
  -H "X-Filename: $(basename "$DMG")" \
  -H "X-SHA256: ${SHA}" \
  --data-binary "@${DMG}")
MEDIA_ID=$(printf '%s' "$RESP" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("media_id",""))')
[ -n "$MEDIA_ID" ] || { echo "上传失败: $RESP"; exit 1; }
echo "media_id: $MEDIA_ID"

# 下载地址故意指向**直连**端点：Cloudflare 域名在墙内慢，更新卡住比没有更新更糟。
DIRECT="${HERMESLINK_PUBLIC_MAC_URL:-https://203.0.113.10:50191}"
URL="${DIRECT%/}/m/${MEDIA_ID}?exp=0&sig=pending"   # 网关会按 media id 重签，这里的 exp/sig 只是占位
PUBLIC="${HERMESLINK_PUBLIC_URL:-https://gateway.example.com}"
URL_PUBLIC="${PUBLIC%/}/m/${MEDIA_ID}?exp=0&sig=pending"

MANIFEST="${HERMESLINK_APP_LATEST_FILE_MACOS:-$HOME/.hermes/hermeslink-latest-app-macos.json}"
python3 - "$MANIFEST" "$VERSION" "$BUILD" "$URL" "$SHA" "$SIZE" "$NOTES" "$URL_PUBLIC" <<'PY'
import json, sys, datetime, pathlib
path, version, build, url, sha, size, notes, url_public = sys.argv[1:9]
data = {
    "platform": "macos",
    "version_name": version,
    "build": int(build),
    "url": url,
    "url_public": url_public,
    "sha256": sha,
    "size": int(size),
    "notes": notes,
    "published_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
}
p = pathlib.Path(path).expanduser()
p.parent.mkdir(parents=True, exist_ok=True)
p.write_text(json.dumps(data, ensure_ascii=False, indent=2))
print("清单:", p, "→", version, "build", build)
PY

echo "== 网关确认（这是 Mac 端会看到的原文）"
curl -sk "${HERMESLINK_GATEWAY%/}/api/v1/app-version?platform=macos" \
  -H "Authorization: Bearer ${TOKEN}" | python3 -m json.tool
