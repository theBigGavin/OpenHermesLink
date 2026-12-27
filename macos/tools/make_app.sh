#!/usr/bin/env bash
# 打 .app + .dmg（只在 macOS 上跑；hdiutil 是系统工具）。
#
#   ./tools/make_app.sh [--identity <名字>] [版本号 [build]]
#   ./tools/make_app.sh --preflight      # 只做只读探测（SDK 路径 / 签名身份 / 非交互替代路），
#                                        # 不编译、不签名、不读私钥；rc=0 打印读数
#
# 产物：build/HermesLink.app 与 build/HermesLink-<版本>.dmg
#
# 签名：默认 ad-hoc（--sign -）。ad-hoc 没有公证，别的机器下载后会被 Gatekeeper 拦，
# 需要右键"打开"或 `xattr -dr com.apple.quarantine`。
# 要正式签名：`--identity <名字>` 或设环境变量 SIGN_IDENTITY（钥匙串里有
# `Apple Development: guowei_man@126.com (NN4D5A8358)`）。注意：必须**在图形会话里**跑 ——
# SSH 下拿不到钥匙串解锁态，`security show-keychain-info` 报 "User interaction is not allowed"。
set -euo pipefail

# 版本号只有一处来源：仓库根的 VERSION / BUILD（与 Android 共用，见 tools/version.sh）。
# 参数仍然可覆盖，但只给"临时验证包"用；正式发布不传参。
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
MACOS_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$MACOS_DIR"

# 小程序 SDK 路径解析（#257）。默认取仓库内 macos/assets/hermeslink.js；可用环境变量 SDK_SRC 覆盖。
# 只用 "${SDK_SRC+x}" 判定「是否真的设过」：unset 才回落默认；显式设为空串 → 保留空串，
# 由组装步骤 / --preflight 报明确错误，而不是让 `set -u` 抛 unbound（崩在变量名上零信息量）。
if [ -z "${SDK_SRC+x}" ]; then
  SDK_SRC="${MACOS_DIR}/assets/hermeslink.js"
fi

# 参数解析：--identity <名字> / --identity=<名字> 指定正式签名身份；
# --preflight 只做只读探测后退出；其余位置参数仍是 [版本号 [build]]，语义不变。
IDENTITY=""
PREFLIGHT=0
POSITIONAL=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --preflight)
      PREFLIGHT=1
      shift
      ;;
    --identity)
      if [[ $# -ge 2 ]]; then
        IDENTITY="$2"
        shift 2
      else
        echo "!! --identity 需要参数" >&2
        exit 1
      fi
      ;;
    --identity=*)
      IDENTITY="${1#--identity=}"
      shift
      ;;
    *)
      POSITIONAL+=("$1")
      shift
      ;;
  esac
done
# --identity 优先；没给再落环境变量 SIGN_IDENTITY。
if [[ -z "${IDENTITY}" ]]; then
  IDENTITY="${SIGN_IDENTITY:-}"
fi
VERSION="${POSITIONAL[0]:-$(cat "$ROOT/VERSION" 2>/dev/null || echo 0.0.0)}"
BUILD="${POSITIONAL[1]:-$(cat "$ROOT/BUILD" 2>/dev/null || echo 1)}"   # 自更新按 build 比较，不看版本号字符串
APP="build/HermesLink.app"
DMG="build/HermesLink-${VERSION}-${BUILD}.dmg"

# ---- --preflight（#257）---------------------------------------------------------
# 只读探测：解析出的 SDK 路径、签名身份可用性、以及非交互（ssh/CI）上下文下能走的替代路径。
# 不编译、不签名、不读任何私钥内容（security 只列身份名）。正常（SDK 可解析）rc=0 并打印读数。
run_preflight() {
  local rc=0
  echo "== preflight（make_app.sh）"
  echo "macos 目录: ${MACOS_DIR}"
  echo "SDK 路径: ${SDK_SRC:-<空>}"
  if [ -z "${SDK_SRC}" ]; then
    echo "!! SDK_SRC 为空：小程序 SDK 路径未解析（明确错误，不是 unbound）" >&2
    rc=2
  elif [ -f "${SDK_SRC}" ]; then
    echo "SDK 状态: 存在（$(wc -c < "${SDK_SRC}" | tr -d ' ') 字节）"
  else
    echo "SDK 状态: 缺失（${SDK_SRC}）—— 小程序会报 bridge unavailable，但不阻塞打包"
  fi

  echo "请求的签名身份: ${IDENTITY:-<无 → ad-hoc>}"
  if command -v security >/dev/null 2>&1; then
    echo "身份状态:"
    security find-identity -v -p codesigning 2>&1 | sed 's/^/  /' || true
  else
    echo "身份状态: security 不可用（非 macOS 或缺 Xcode 命令行工具）→ 只能 ad-hoc"
  fi

  # console / login keychain（仅 macOS）：停在登录窗口或钥匙串锁着时，正式签名必 errSecInternalComponent。
  if [ "$(uname -s)" = "Darwin" ]; then
    echo "console 属主: $(stat -f %Su /dev/console 2>/dev/null || echo '?')"
    echo "login keychain: $(security show-keychain-info "${HOME}/Library/Keychains/login.keychain-db" 2>&1 | head -1 || true)"
  fi

  # 非交互检测：ssh / CI / 无 tty。
  if [ -n "${SSH_CONNECTION:-}" ] || [ -n "${SSH_CLIENT:-}" ] || [ -n "${SSH_TTY:-}" ] \
     || [ -n "${CI:-}" ] || [ ! -t 0 ]; then
    echo "上下文: 非交互（ssh/CI/无 tty）→ 拿不到 login keychain 解锁态，正式签名会 errSecInternalComponent"
    echo "替代路径（临时 keychain；本行不打印任何口令/私钥，请自行用安全方式传口令）:"
    echo "  security create-keychain -p <临时口令> build.keychain"
    echo "  security import <证书.p12> -k build.keychain -P <p12口令> -T /usr/bin/codesign"
    echo "  security unlock-keychain -p <临时口令> build.keychain"
    echo "  codesign --keychain build.keychain --sign \"<身份>\" --force --deep \"\$APP\""
    echo "  security delete-keychain build.keychain"
    echo "降级路径: 不指定 --identity（走 ad-hoc --sign -），不需要钥匙串；代价是无公证、"
    echo "          别的机器下载后被 Gatekeeper 拦（需右键打开或去 quarantine）。"
  else
    echo "上下文: 交互（图形会话）→ 正式签名可直接用 login keychain"
  fi
  return "$rc"
}

if [ "$PREFLIGHT" = "1" ]; then
  if run_preflight; then exit 0; else exit $?; fi
fi

echo "== 编译（release）"
swift build -c release
BIN="$(swift build -c release --show-bin-path)/HermesLink"

echo "== 组装 app bundle"
rm -rf "$APP" "$DMG"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp "$BIN" "$APP/Contents/MacOS/HermesLink"

# 图标：仓库里带了 AppIcon.icns（tools/make_icns.sh 从 artwork 生成）。缺了不致命，
# 但会让 Dock/访达里是一个白底占位图 —— 那就等于没有产品标识。
# 小程序 SDK：与 Android 共用同一份文件（macos/assets/hermeslink.js 是 app/.../miniapp/hermeslink.js 的副本）。
# 打进 Resources 后由 MiniAppWeb 在文档开始时注入；缺了小程序会报 bridge unavailable，但不会崩。
# #257：引用一律用 ${SDK_SRC} 大括号形式 —— m4 上 bash 把紧跟变量的全角括号首字节并进变量名
# （`SDK_SRC` + 非 ASCII 字节），`set -u` 下报 unbound（崩在变量名上零信息量）。
if [ -z "${SDK_SRC}" ]; then
  echo "!! SDK_SRC 为空：小程序 SDK 路径未解析（明确错误，不是 unbound）" >&2
elif [ -f "${SDK_SRC}" ]; then
  cp "${SDK_SRC}" "$APP/Contents/Resources/hermeslink.js"
else
  echo "!! 缺小程序 SDK（${SDK_SRC}）" >&2
fi

# 小程序的图标：与 Android 共用同一张（app/app/src/main/assets/miniapp/icons/vnc.png）。
# 图标随 macos/ 一起走：构建机上只有 macos/（rsync 只同步这一层），仓库根那份要回退用。
VNC_ICON_SRC="${MACOS_DIR}/assets/vnc.png"
[ -f "$VNC_ICON_SRC" ] || VNC_ICON_SRC="${ROOT}/app/app/src/main/assets/miniapp/icons/vnc.png"
if [ -f "$VNC_ICON_SRC" ]; then
  cp "$VNC_ICON_SRC" "$APP/Contents/Resources/vnc.png"
else
  echo "!! 缺远程桌面图标（${VNC_ICON_SRC}）" >&2
fi

ICON="AppIcon.icns"
if [ -f "$ICON" ]; then
  cp "$ICON" "$APP/Contents/Resources/AppIcon.icns"
else
  echo "!! 缺 ${ICON}（先跑 tools/make_icns.sh）；本次打包没有图标" >&2
fi

# 2026-11-06 实测（owner 的可复现 demo：/Users/gavin/playground/swifticon-demo）：
# 只带 Resources/AppIcon.icns + CFBundleIconFile、**不要** CFBundleIconName，通知横幅就带图标。
# 我们此前写 CFBundleIconName=AppIcon，但 Assets.car 里那个资产类型是 "Icon Image" 而不是 "App Icon"，
# 系统按 CFBundleIconName 找不到 App Icon 集合就退回灰色占位方块 —— 键不写反而走 icns 这条正常路径。
# 资产目录：**通知横幅**取的是 Assets.car 里的 AppIcon，不是 Resources/AppIcon.icns。
# 实测（2026-10-30）：只带 icns 时系统通知右侧是灰色空白方块；补上 Assets.car +
# CFBundleIconName 之后同一份 AppIcon 才在横幅里显示出来。
# Assets.car 由 tools/make_assets.sh 从 AppIcon.icns 生成并提交（与 icns 同理：不在打包时现做）。
ASSETS="Assets.car"
if [ -f "$ASSETS" ]; then
  cp "$ASSETS" "$APP/Contents/Resources/Assets.car"
else
  echo "!! 缺 ${ASSETS}（先跑 tools/make_assets.sh）；通知横幅里不会有 App 图标" >&2
fi

cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleName</key><string>HermesLink</string>
    <key>CFBundleDisplayName</key><string>HermesLink</string>
    <key>CFBundleIdentifier</key><string>cd.hermes.hermeslink.mac</string>
    <key>CFBundleExecutable</key><string>HermesLink</string>
    <key>CFBundlePackageType</key><string>APPL</string>
    <key>CFBundleIconFile</key><string>AppIcon</string>
    <key>CFBundleShortVersionString</key><string>${VERSION}</string>
    <key>CFBundleVersion</key><string>${BUILD}</string>
    <key>LSMinimumSystemVersion</key><string>14.0</string>
    <key>NSHighResolutionCapable</key><true/>
    <key>NSPrincipalClass</key><string>NSApplication</string>
    <key>LSApplicationCategoryType</key><string>public.app-category.productivity</string>
    <!-- ATS：直连端点用的是自签证书（我们自己的 CA），系统信任链不认。
         证书本身由 App 逐字节钉指纹校验，比 ATS 能给的保证更强；这里只是不让 ATS
         在 URLSession 的挑战回调之前就把连接掐掉 —— 打进 .app 之后才会触发（命令行裸跑不触发），
         症状是 "A TLS error caused the secure connection to fail"。 -->
    <key>NSAppTransportSecurity</key>
    <dict>
        <key>NSAllowsArbitraryLoads</key><true/>
        <key>NSAllowsLocalNetworking</key><true/>
    </dict>
</dict>
</plist>
PLIST

# 签名前置检查（#58）：m1 停在登录窗口时 keychain 锁着，codesign 只会给 errSecInternalComponent。
# 只对正式身份判（ad-hoc 不需要钥匙串）；不满足就带着可执行提示退出，而不是让 codesign 报内部错。
if [[ -n "${IDENTITY}" ]]; then
  "$BIN" --sign-preflight "${IDENTITY}" || exit 1
fi

if [[ -n "${IDENTITY}" ]]; then
  echo "== 签名（--sign \"${IDENTITY}\"）"
  codesign --force --deep --sign "${IDENTITY}" "$APP" 2>&1 | tail -2
else
  echo "== ad-hoc 签名（未指定 SIGN_IDENTITY / --identity，用 ad-hoc -）"
  codesign --force --deep --sign - "$APP" 2>&1 | tail -2
fi
echo "== 签名信息"
codesign -dv --verbose=2 "$APP" 2>&1 | grep -E "Identifier|TeamIdentifier|flags"

echo "== 打 dmg"
STAGE="$(mktemp -d)"
cp -R "$APP" "$STAGE/"
ln -s /Applications "$STAGE/Applications"
hdiutil create -volname "HermesLink" -srcfolder "$STAGE" -ov -format UDZO "$DMG" >/dev/null
rm -rf "$STAGE"

echo "== 产物"
ls -l "$APP" "$DMG"
shasum -a 256 "$DMG"
