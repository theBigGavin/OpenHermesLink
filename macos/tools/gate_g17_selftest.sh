#!/usr/bin/env bash
# macos/tools/gate_g17_selftest.sh —— G17（三栏同宽并排读数）+ G18（面板背景同源）的 hermetic 自检。
#
# 为什么是这两条一起（M-494）：M-386（面板背景）与 M-387（三栏结构）是同一次验收的「mac 两只」，
# 判据「能红能绿」必须自证、且**不需要 macOS / swift**：
#   * G17 委托 `tools/check_layout_parity.py`，该工具自带 `--selftest`（合成夹具把 mac 面板改 360
#     → 逐项差 >2 必红）；这里跑它并断言 `selftest fails=0`。
#   * G18 有 `HL_G18_SRC` 扫描根接缝：喂一份「两条入口都委派到 Ux.surface」的合成源必绿，
#     把 `decisionPanelRaw` 改委派到另一个 token 必红。跑**真** gate.sh，只读它那一行读数。
#
# 用法：bash macos/tools/gate_g17_selftest.sh   （退出码 = 失败用例数）
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
GATE="$HERE/gate.sh"
ROOT="$(cd "$HERE/../.." && pwd)"
[ -f "$GATE" ] || { echo "FAIL 找不到被测 gate.sh：$GATE"; exit 1; }

fails=0
pass() { echo "PASS  $1${2:+ — $2}"; }
fail() { echo "FAIL  $1${2:+ — $2}"; fails=$((fails+1)); }

# ① G17：并排读数工具的 hermetic 自检（对齐夹具绿 / 面板改 360 红）。
out="$(python3 "$ROOT/tools/check_layout_parity.py" --selftest 2>&1)"; rc=$?
if [ "$rc" -eq 0 ] && printf '%s\n' "$out" | grep -q 'SELFTEST PASS: 面板 360 的夹具红'; then
    pass "并排读数工具能红能绿" "$(printf '%s\n' "$out" | grep -c 'SELFTEST PASS') 条 PASS"
else
    printf '%s\n' "$out" | tail -5
    fail "并排读数工具自检" "rc=$rc"
fi

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

write_design() {  # <dir> <decisionPanelRaw-target>
    local d="$1" target="$2"; mkdir -p "$d"
    printf '%s\n' \
        'import SwiftUI' \
        'enum Ux {' \
        '    static let surfaceLight: UInt32 = 0xFFFFFFFF' \
        '    static let surfaceDark: UInt32 = 0xFF111311' \
        '    static let surfaceContainerLight: UInt32 = 0xFFF4F6F3' \
        '    static func surface(scheme: ColorScheme) -> Color { Color.white }' \
        '    static func surfaceRaw(_ scheme: ColorScheme) -> UInt32 { scheme == .dark ? surfaceDark : surfaceLight }' \
        '    static func surfaceContainerRaw(_ scheme: ColorScheme) -> UInt32 { surfaceContainerLight }' \
        '}' \
        'enum ContentBackground {' \
        '    static func chat(_ scheme: ColorScheme) -> Color { Ux.surface(scheme: scheme) }' \
        '    static func decisionPanel(_ scheme: ColorScheme) -> Color { Ux.surface(scheme: scheme) }' \
        '    static func chatRaw(_ scheme: ColorScheme) -> UInt32 { Ux.surfaceRaw(scheme) }' \
        "    static func decisionPanelRaw(_ scheme: ColorScheme) -> UInt32 { $target }" \
        '}' > "$d/DesignTokens.swift"
}

g18_line() {  # <src-dir> -> PASS|FAIL|OTHER
    local out
    out="$(HL_G18_SRC="$1" bash "$GATE" --offline 2>&1)"
    if printf '%s\n' "$out" | grep -q '✅ 决策面板背景 == 对话页背景'; then echo PASS
    elif printf '%s\n' "$out" | grep -q '❌ 决策面板背景与对话页不同源'; then echo FAIL
    else echo OTHER; fi
}

check18() {  # <name> <want> <src-dir>
    local name="$1" want="$2" d="$3" got
    got="$(g18_line "$d")"
    if [ "$got" = "$want" ]; then pass "$name" "G18=$got"; else fail "$name" "期望 ${want}，实得 $got"; fi
}

# ② G18 绿：两条入口都委派到主题 surface。
write_design "$tmp/green" "Ux.surfaceRaw(scheme)"
check18 "面板背景与对话页同源" PASS "$tmp/green"
# ③ G18 红：decisionPanelRaw 委派到另一个 token（背景被改成 surfaceContainer 那一层）。
write_design "$tmp/red" "Ux.surfaceContainerRaw(scheme)"
check18 "面板背景改用别的 token" FAIL "$tmp/red"

echo "failed: $fails"
exit "$fails"
