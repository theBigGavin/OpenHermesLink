#!/usr/bin/env bash
# macos/tools/gate_g11_selftest.sh —— G11（小程序加载失败可自诊）的 hermetic 自检。
#
# 为什么要有它：M-428 要让失败**可自诊** —— 光有「失败 + 重试」不够，用户/排障要能看出
# **哪种失败**（证书不被信任 / 超时 / DNS / HTTP）、**哪台主机**、**哪条地址**。判据本身
# 「能红能绿」必须自证，且**不需要 macOS / swift**：把合成源码目录喂给**真** gate.sh
# （`HL_G11_SRC` 覆盖扫描根），断言 G11 的判红/判绿与样本一致。
#
# 用法：bash macos/tools/gate_g11_selftest.sh   （退出码 = 失败用例数）
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
GATE="$HERE/gate.sh"
[ -f "$GATE" ] || { echo "FAIL 找不到被测 gate.sh：$GATE"; exit 1; }

fails=0
pass() { echo "PASS  $1${2:+ — $2}"; }
fail() { echo "FAIL  $1${2:+ — $2}"; fails=$((fails+1)); }

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

run_g11() {  # <src-dir> -> PASS|FAIL|OTHER
    local out
    out="$(HL_G11_SRC="$1" bash "$GATE" --offline 2>&1)"
    if printf '%s\n' "$out" | grep -q '✅ 加载失败可自诊'; then echo PASS
    elif printf '%s\n' "$out" | grep -q '❌ 加载失败不可自诊'; then echo FAIL
    else echo OTHER; fi
}

check() {  # <name> <want> <src-dir>
    local name="$1" want="$2" d="$3" got
    got="$(run_g11 "$d")"
    if [ "$got" = "$want" ]; then pass "$name" "G11=$got"; else fail "$name" "期望 ${want}，实得 $got"; fi
}

# ── 绿：失败面显示类别（info.kind）+ 主机（info.host）+ 地址（info.url）+ 重试（onRetry）；
#        分类器含 certificate（真实修复后的形状）。
d="$tmp/c1"; mkdir -p "$d"
printf '%s\n' \
'import SwiftUI' \
'enum MiniAppLoadErrorKind: String { case certificate, timeout, dns, http, offline, other }' \
'struct MiniAppLoadFailure: View {' \
'    let info: MiniAppLoadFailureInfo' \
'    let onRetry: () -> Void' \
'    var reason: String { "\(info.kind) \(info.host) \(info.url)" }' \
'    var body: some View { Button("重试", action: onRetry) }' \
'}' > "$d/MiniAppWeb.swift"
check "失败面带类别+主机+地址+重试；分类含 certificate" PASS "$d"

# ── 红：修前形状 —— 只有一句 localizedDescription（reason: String）+ 重试，没有类别/主机/地址。
d="$tmp/c2"; mkdir -p "$d"
printf '%s\n' \
'import SwiftUI' \
'struct MiniAppLoadFailure: View {' \
'    let reason: String' \
'    let isDirectLeg: Bool' \
'    let onRetry: () -> Void' \
'    var body: some View { Button("重试", action: onRetry) }' \
'}' > "$d/MiniAppWeb.swift"
check "只看得到一句系统文案（无类别/主机/地址，M-428 缺陷形状）" FAIL "$d"

# ── 红：有类别/主机/地址，但分类器没有 certificate —— 证书不被信任（M-428 根因）认不出来。
d="$tmp/c3"; mkdir -p "$d"
printf '%s\n' \
'import SwiftUI' \
'enum MiniAppLoadErrorKind: String { case timeout, dns, http, offline, other }' \
'struct MiniAppLoadFailure: View {' \
'    let info: MiniAppLoadFailureInfo' \
'    let onRetry: () -> Void' \
'    var reason: String { "\(info.kind) \(info.host) \(info.url)" }' \
'    var body: some View { Button("重试", action: onRetry) }' \
'}' > "$d/MiniAppWeb.swift"
check "分类缺 certificate（证书不被信任认不出）" FAIL "$d"

echo "failed: $fails"
exit "$fails"
