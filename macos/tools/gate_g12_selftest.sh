#!/usr/bin/env bash
# macos/tools/gate_g12_selftest.sh —— G12（输入框可滚动 + 回车按光标走）的 hermetic 自检。
#
# 为什么要有它：G12 是 M-432 的防回归门禁 —— 旧实现 `TextField(axis:.vertical)` 不可滚、
# 且回车由 SwiftUI 追加到末尾。判据本身「能红能绿」必须自证，且**不需要 macOS / swift**：
# 把合成源码目录喂给**真** gate.sh（`HL_G12_SRC` 覆盖扫描根），断言 G12 判红/判绿与样本一致。
#
# 用法：bash macos/tools/gate_g12_selftest.sh   （退出码 = 失败用例数）
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
GATE="$HERE/gate.sh"
[ -f "$GATE" ] || { echo "FAIL 找不到被测 gate.sh：$GATE"; exit 1; }

fails=0
pass() { echo "PASS  $1${2:+ — $2}"; }
fail() { echo "FAIL  $1${2:+ — $2}"; fails=$((fails+1)); }

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

run_g12() {  # <src-dir> -> PASS|FAIL|OTHER
    local out
    out="$(HL_G12_SRC="$1" bash "$GATE" --offline 2>&1)"
    if printf '%s\n' "$out" | grep -q '✅ 输入框可滚动且回车按光标走'; then echo PASS
    elif printf '%s\n' "$out" | grep -q '❌ 输入框不可滚'; then echo FAIL
    else echo OTHER; fi
}

check() {  # <name> <want> <src-dir>
    local name="$1" want="$2" d="$3" got
    got="$(run_g12 "$d")"
    if [ "$got" = "$want" ]; then pass "$name" "G12=$got"; else fail "$name" "期望 ${want}，实得 $got"; fi
}

# ── 绿：NSTextView+NSScrollView 宿主，回车走 ComposerInput.apply（带 selection）。
d="$tmp/c1"; mkdir -p "$d"
printf '%s\n' \
'import Foundation' \
'enum ComposerInput {' \
'    static func apply(_ key: ComposerKey, to text: String, selection: NSRange)' \
'        -> (text: String, selection: NSRange, send: Bool) { (text, selection, false) }' \
'}' > "$d/ComposerInput.swift"
printf '%s\n' \
'import AppKit' \
'final class ComposerScrollView: NSScrollView {}' \
'final class ComposerNSTextView: NSTextView {' \
'    override func insertNewline(_ sender: Any?) {' \
'        _ = ComposerInput.apply(.return, to: string, selection: selectedRange())' \
'    }' \
'}' > "$d/ComposerTextView.swift"
printf '%s\n' \
'import SwiftUI' \
'struct ChatView: View {' \
'    var body: some View { composerField }' \
'    private var composerField: some View { ComposerTextView() }' \
'}' > "$d/ChatView.swift"
check "可滚宿主 + 回车走纯函数" PASS "$d"

# ── 红（M-432 旧形状）：composerField 仍是 TextField(axis:.vertical)，apply 无 selection，无滚动宿主。
d="$tmp/c2"; mkdir -p "$d"
printf '%s\n' \
'import Foundation' \
'enum ComposerInput {' \
'    static func apply(_ key: ComposerKey, to text: String) -> (text: String, send: Bool) { (text, false) }' \
'}' > "$d/ComposerInput.swift"
printf '%s\n' \
'import SwiftUI' \
'struct ChatView: View {' \
'    var body: some View { composerField }' \
'    private var composerField: some View {' \
'        TextField("发消息…", text: $b, axis: .vertical).lineLimit(1...4)' \
'    }' \
'}' > "$d/ChatView.swift"
check "旧形状：TextField(axis:.vertical) + 无光标" FAIL "$d"

# ── 红：有 NSTextView 宿主，但回车没走 ComposerInput.apply（仍是追加/交给系统）。
d="$tmp/c3"; mkdir -p "$d"
printf '%s\n' \
'import Foundation' \
'enum ComposerInput {' \
'    static func apply(_ key: ComposerKey, to text: String, selection: NSRange)' \
'        -> (text: String, selection: NSRange, send: Bool) { (text, selection, false) }' \
'}' > "$d/ComposerInput.swift"
printf '%s\n' \
'import AppKit' \
'final class ComposerScrollView: NSScrollView {}' \
'final class ComposerNSTextView: NSTextView {' \
'    override func insertNewline(_ sender: Any?) {' \
'        insertText("\n", replacementRange: selectedRange())' \
'    }' \
'}' > "$d/ComposerTextView.swift"
printf '%s\n' \
'import SwiftUI' \
'struct ChatView: View {' \
'    var body: some View { composerField }' \
'    private var composerField: some View { ComposerTextView() }' \
'}' > "$d/ChatView.swift"
check "宿主存在但回车没接纯函数" FAIL "$d"

echo "failed: $fails"
exit "$fails"
