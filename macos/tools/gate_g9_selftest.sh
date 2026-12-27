#!/usr/bin/env bash
# macos/tools/gate_g9_selftest.sh —— G9（小程序 WebView 只走直连腿）的 hermetic 自检。
#
# 为什么要有它：G9 是 M-431 的防回归门禁 —— browserURL（CF 隧道域名）进 WebView 会被客户端
# 证书 pin 拒掉、页面静默空白；另一条腿（app.url / *.d.example.com）才有画面。判据本身
# 「能红能绿」必须自证，且**不需要 macOS / swift**：把合成源码目录喂给**真** gate.sh
# （`HL_G9_SRC` 覆盖扫描根），断言 G9 的判红/判绿与样本一致。
#
# 用法：bash macos/tools/gate_g9_selftest.sh   （退出码 = 失败用例数）
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
GATE="$HERE/gate.sh"
[ -f "$GATE" ] || { echo "FAIL 找不到被测 gate.sh：$GATE"; exit 1; }

fails=0
pass() { echo "PASS  $1${2:+ — $2}"; }
fail() { echo "FAIL  $1${2:+ — $2}"; fails=$((fails+1)); }

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

run_g9() {  # <src-dir> -> PASS|FAIL|OTHER
    local out
    out="$(HL_G9_SRC="$1" bash "$GATE" --offline 2>&1)"
    if printf '%s\n' "$out" | grep -q '✅ browserURL 未进入 WebView'; then echo PASS
    elif printf '%s\n' "$out" | grep -q '❌ browserURL 进了 WebView'; then echo FAIL
    else echo OTHER; fi
}

check() {  # <name> <want> <src-dir>
    local name="$1" want="$2" d="$3" got
    got="$(run_g9 "$d")"
    if [ "$got" = "$want" ]; then pass "$name" "G9=$got"; else fail "$name" "期望 ${want}，实得 $got"; fi
}

# ── 绿：宿主走直连腿（webViewURL）；系统浏览器用 browserURL —— 两个文件分开（真实代码里
#        也是 SettingsView 用 browserURL、MiniAppWeb/MiniAppFloat 是 WebView 宿主）。
d="$tmp/c1"; mkdir -p "$d"
printf '%s\n' \
'import WebKit' \
'final class Host {' \
'    func load(_ w: WKWebView, _ app: MiniApp) {' \
'        if let u = URL(string: app.webViewURL) { w.load(URLRequest(url: u)) }' \
'    }' \
'}' > "$d/MiniAppWeb.swift"
printf '%s\n' \
'import AppKit' \
'final class Browser { func open(_ app: MiniApp) { NSWorkspace.shared.open(URL(string: app.browserURL)!) } }' > "$d/SettingsView.swift"
check "宿主走直连腿 + 系统浏览器用 browserURL" PASS "$d"

# ── 红：WebView 宿主加载 browserURL（CF 隧道域名 → pin 拒 → 静默空白，正是 M-431 的缺陷形状）。
d="$tmp/c2"; mkdir -p "$d"
printf '%s\n' \
'import WebKit' \
'final class Host {' \
'    let w = WKWebView()' \
'    func load(_ app: MiniApp) { w.load(URLRequest(url: URL(string: app.browserURL)!)) }' \
'}' > "$d/MiniAppWeb.swift"
check "WebView 宿主加载 browserURL（M-431 缺陷形状）" FAIL "$d"

# ── 红：非宿主文件里 browserURL 与加载动词（URLRequest/load/loadHTMLString）同现。
d="$tmp/c3"; mkdir -p "$d"
printf '%s\n' \
'import Foundation' \
'func go(_ app: MiniApp) -> URLRequest { URLRequest(url: URL(string: app.browserURL)!) }' > "$d/Router.swift"
check "browserURL 进入加载路径（URLRequest 同现）" FAIL "$d"

# ── 绿：宿主里只有直连腿、无 browserURL（真实修复后的 MiniAppWeb/MiniAppFloat 形状）。
d="$tmp/c4"; mkdir -p "$d"
printf '%s\n' \
'import WebKit' \
'final class Web {' \
'    let w = WKWebView()' \
'    func load(_ app: MiniApp) { w.load(URLRequest(url: URL(string: app.webViewURL)!)) }' \
'}' > "$d/MiniAppFloat.swift"
check "宿主里只有直连腿、无 browserURL" PASS "$d"

# ── 红：webViewURL 定义回退到 browserURL（清单 url 为空时又把隧道域名塞进 WebView —— M-431 的形状）。
#        模型文件本身不是宿主（无 WKWebView / makeWebView、也无加载动词），旧判据漏它，故单列一条。
d="$tmp/c5"; mkdir -p "$d"
printf '%s\n' \
'import Foundation' \
'struct MiniApp {' \
'    var browserURL: String { publicUrl }' \
'    var webViewURL: String { url.isEmpty ? browserURL : url }' \
'}' > "$d/Models.swift"
check "webViewURL 回退到 browserURL（M-431 形状）" FAIL "$d"

# ── 绿：webViewURL 纯直连腿（不回退），browserURL 只另有定义、不进加载路径。
d="$tmp/c6"; mkdir -p "$d"
printf '%s\n' \
'import Foundation' \
'struct MiniApp {' \
'    var browserURL: String { publicUrl }' \
'    var webViewURL: String { url }' \
'}' > "$d/Models.swift"
check "webViewURL 纯直连腿、不回退" PASS "$d"

echo "failed: $fails"
exit "$fails"
