#!/usr/bin/env bash
# macos/tools/gate_g10_selftest.sh —— G10（小程序加载失败必须可见）的 hermetic 自检。
#
# 为什么要有它：G10 是 M-428 的判据 —— 地址进不了 WebView（pin 不认 / 不可用）时，
# 页面不许纯黑空白、零提示；要么给「失败 + 原因 + 重试」的可见面，要么给 pin 冲突的可操作提示。
# 判据本身「能红能绿」必须自证，且**不需要 macOS / swift**：把合成源码目录喂给**真** gate.sh
# （`HL_G10_SRC` 覆盖扫描根），断言 G10 的判红/判绿与样本一致。
#
# 用法：bash macos/tools/gate_g10_selftest.sh   （退出码 = 失败用例数）
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
GATE="$HERE/gate.sh"
[ -f "$GATE" ] || { echo "FAIL 找不到被测 gate.sh：$GATE"; exit 1; }

fails=0
pass() { echo "PASS  $1${2:+ — $2}"; }
fail() { echo "FAIL  $1${2:+ — $2}"; fails=$((fails+1)); }

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

run_g10() {  # <src-dir> -> PASS|FAIL|OTHER
    local out
    out="$(HL_G10_SRC="$1" bash "$GATE" --offline 2>&1)"
    if printf '%s\n' "$out" | grep -q '✅ 加载失败可见'; then echo PASS
    elif printf '%s\n' "$out" | grep -q '❌ 小程序加载失败会静默空白'; then echo FAIL
    else echo OTHER; fi
}

check() {  # <name> <want> <src-dir>
    local name="$1" want="$2" d="$3" got
    got="$(run_g10 "$d")"
    if [ "$got" = "$want" ]; then pass "$name" "G10=$got"; else fail "$name" "期望 ${want}，实得 $got"; fi
}

# ── 绿：失败面 + 重试、宿主挂上它、桥两条失败回调都回报、失败状态可达（真实修复后的形状）。
d="$tmp/c1"; mkdir -p "$d"
printf '%s\n' \
'import WebKit' \
'struct MiniAppLoadFailure { let reason: String; let isDirectLeg: Bool; let onRetry: () -> Void }' \
'enum MiniAppLoadEvent { case failed(String) }' \
'final class Bridge: NSObject, WKNavigationDelegate {' \
'    func webView(_ w: WKWebView, didFailProvisionalNavigation n: WKNavigation!, withError e: Error) {' \
'        emit(.failed(e.localizedDescription)) }' \
'    func webView(_ w: WKWebView, didFail navigation: WKNavigation!, withError e: Error) {' \
'        emit(.failed(e.localizedDescription)) }' \
'}' \
'struct Host { func body() { MiniAppWebHost(); MiniAppLoadFailure(reason: "x", onRetry: {}) } }' \
'func wire(_ k: String) { loadStates[k] = .failed("x") }' > "$d/MiniAppWeb.swift"
check "失败面 + 宿主 + 两条失败回调 + 状态可达" PASS "$d"

# ── 红：宿主用了 WebView 却没挂失败面（加载失败静默空白，正是 M-428 的缺陷形状）。
d="$tmp/c2"; mkdir -p "$d"
printf '%s\n' \
'import WebKit' \
'struct Host { func body() { MiniAppWebHost() } }' > "$d/MiniAppFloat.swift"
check "宿主没挂失败面（M-428 缺陷形状）" FAIL "$d"

# ── 红：有失败面、宿主也挂了，但桥只回报 didFail，漏掉 didFailProvisionalNavigation
#        （TLS 挑战被拒走的正是后者 → 空白）。
d="$tmp/c3"; mkdir -p "$d"
printf '%s\n' \
'import WebKit' \
'struct MiniAppLoadFailure { let isDirectLeg: Bool; let onRetry: () -> Void }' \
'enum MiniAppLoadEvent { case failed(String) }' \
'final class Bridge: NSObject, WKNavigationDelegate {' \
'    func webView(_ w: WKWebView, didFail navigation: WKNavigation!, withError e: Error) {' \
'        emit(.failed(e.localizedDescription)) }' \
'}' \
'struct Host { func body() { MiniAppWebHost(); MiniAppLoadFailure(onRetry: {}) } }' \
'func wire(_ k: String) { loadStates[k] = .failed("x") }' > "$d/MiniAppWeb.swift"
check "桥漏掉 didFailProvisionalNavigation（TLS 拒绝不上报）" FAIL "$d"

# ── 红：定义了失败面却没人把状态置成 .failed（判据形同虚设，失败永远到不了界面）。
d="$tmp/c4"; mkdir -p "$d"
printf '%s\n' \
'import WebKit' \
'struct MiniAppLoadFailure { let isDirectLeg: Bool; let onRetry: () -> Void }' \
'enum MiniAppLoadEvent { case failed(String) }' \
'final class Bridge: NSObject, WKNavigationDelegate {' \
'    func webView(_ w: WKWebView, didFailProvisionalNavigation n: WKNavigation!, withError e: Error) {' \
'        emit(.failed(e.localizedDescription)) }' \
'    func webView(_ w: WKWebView, didFail navigation: WKNavigation!, withError e: Error) {' \
'        emit(.failed(e.localizedDescription)) }' \
'}' \
'struct Host { func body() { MiniAppWebHost(); MiniAppLoadFailure(onRetry: {}) } }' > "$d/MiniAppWeb.swift"
check "失败状态不可达（没人置 .failed）" FAIL "$d"

# ── 红：失败面没有 pin 冲突判别（isDirectLeg）—— 隧道域名与网络抖动读成同一种「失败」，无操作提示。
d="$tmp/c5"; mkdir -p "$d"
printf '%s\n' \
'import WebKit' \
'struct MiniAppLoadFailure { let onRetry: () -> Void }' \
'enum MiniAppLoadEvent { case failed(String) }' \
'final class Bridge: NSObject, WKNavigationDelegate {' \
'    func webView(_ w: WKWebView, didFailProvisionalNavigation n: WKNavigation!, withError e: Error) {' \
'        emit(.failed(e.localizedDescription)) }' \
'    func webView(_ w: WKWebView, didFail navigation: WKNavigation!, withError e: Error) {' \
'        emit(.failed(e.localizedDescription)) }' \
'}' \
'struct Host { func body() { MiniAppWebHost(); MiniAppLoadFailure(onRetry: {}) } }' \
'func wire(_ k: String) { loadStates[k] = .failed("x") }' > "$d/MiniAppWeb.swift"
check "失败面无 pin 冲突判别（隧道域名无操作提示）" FAIL "$d"

echo "failed: $fails"
exit "$fails"
