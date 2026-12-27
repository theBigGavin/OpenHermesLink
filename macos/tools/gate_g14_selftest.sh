#!/usr/bin/env bash
# macos/tools/gate_g14_selftest.sh —— G14（输入框：固定容器 + 绘制/布局路径不改 frame，M-436）的 hermetic 自检。
#
# 为什么要有它：G14 是 M-436（粘贴长文本 SIGABRT 崩溃）的防回归门禁 —— M-432 把文档 frame
# 的更新放进 draw/layout 路径（`layout()` 里 setFrame / draw 里改约束）；在 SwiftUI 宿主里这
# 等于「绘制期改布局」（`_resizeTextViewForTextContainer: → setFrameSize: →
# NSHostingView.beginTransaction() → NSException → abort`）。判据本身「能红能绿」必须自证，且
# **不需要 macOS / swift**：把合成源码目录喂给**真** gate.sh（`HL_G14_SRC` 覆盖扫描根），
# 断言 G14 判红/判绿与样本一致。
#
# 用法：bash macos/tools/gate_g14_selftest.sh   （退出码 = 失败用例数）
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
GATE="$HERE/gate.sh"
[ -f "$GATE" ] || { echo "FAIL 找不到被测 gate.sh：$GATE"; exit 1; }

fails=0
pass() { echo "PASS  $1${2:+ — $2}"; }
fail() { echo "FAIL  $1${2:+ — $2}"; fails=$((fails+1)); }

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

run_g14() {  # <src-dir> -> PASS|FAIL|OTHER
    local out
    out="$(HL_G14_SRC="$1" bash "$GATE" --offline 2>&1)"
    if printf '%s\n' "$out" | grep -q '✅ 输入框绘制/布局不改 frame'; then echo PASS
    elif printf '%s\n' "$out" | grep -q '❌ 输入框在绘制或布局路径改 frame'; then echo FAIL
    else echo OTHER; fi
}

check() {  # <name> <want> <src-dir>
    local name="$1" want="$2" d="$3" got
    got="$(run_g14 "$d")"
    if [ "$got" = "$want" ]; then pass "$name" "G14=$got"; else fail "$name" "期望 ${want}，实得 $got"; fi
}

# 修复后形状：不覆写 layout、draw 只画字、光标跟随、容器高度走 fieldHeight、上限 4 行。
write_fixed() {  # <dir>
    local d="$1"; mkdir -p "$d"
    printf '%s\n' \
        'import Foundation' \
        'enum ComposerLayout {' \
        '    static let maxLines = 4' \
        '    static func fieldHeight(measuredTextHeight h: CGFloat) -> CGFloat { min(100, h) }' \
        '}' > "$d/ComposerInput.swift"
    printf '%s\n' \
        'import AppKit' \
        'final class ComposerScrollView: NSScrollView {}' \
        'final class ComposerNSTextView: NSTextView {' \
        '    override func draw(_ dirtyRect: NSRect) { super.draw(dirtyRect) }' \
        '    func scrollCaretToVisible() { scrollRangeToVisible(selectedRange()) }' \
        '}' \
        'struct ComposerTextView {' \
        '    func sizeThatFits(_ w: CGFloat) -> CGFloat { ComposerLayout.fieldHeight(measuredTextHeight: 10) }' \
        '}' > "$d/ComposerTextView.swift"
}

# ① 绿：修复后形状。
d="$tmp/green"; write_fixed "$d"
check "绘制/布局不改 frame + 光标跟随 + 上限 4 行" PASS "$d"

# ② 红（M-436 崩溃形状）：覆写 layout() 并在里面改 frame（布局期改布局）。
d="$tmp/red1"; write_fixed "$d"
printf '%s\n' \
    'extension ComposerNSTextView {' \
    '    override func layout() {' \
    '        super.layout()' \
    '        self.frame = NSRect(x: 0, y: 0, width: 10, height: 10)' \
    '    }' \
    '}' >> "$d/ComposerTextView.swift"
check "在 layout() 里改 frame" FAIL "$d"

# ③ 红（M-436 崩溃栈）：draw(_:) 里改 frame（绘制期改布局）。
d="$tmp/red2"; write_fixed "$d"
sed -i.bak 's/super.draw(dirtyRect) }/super.draw(dirtyRect); self.frame = NSRect(x:0,y:0,width:1,height:1) }/' "$d/ComposerTextView.swift"
check "在 draw(_:) 里改 frame" FAIL "$d"

# ④ 红：没有 scrollRangeToVisible（不跟随插入点，会停在第一行）。
d="$tmp/red3"; write_fixed "$d"
grep -v 'scrollRangeToVisible' "$d/ComposerTextView.swift" > "$d/tmp" && mv "$d/tmp" "$d/ComposerTextView.swift"
check "光标不跟随插入点" FAIL "$d"

# ⑤ 红：行数上限被改（与 Android 不同源）。
d="$tmp/red4"; write_fixed "$d"
sed -i.bak 's/static let maxLines = 4/static let maxLines = 6/' "$d/ComposerInput.swift"
check "行数上限不是 4（改上限口径回避）" FAIL "$d"

# ⑥ 红：容器高度不再由行数上限定（没有 fieldHeight(measuredTextHeight:) 封顶）。
d="$tmp/red5"; write_fixed "$d"
grep -v 'fieldHeight(measuredTextHeight' "$d/ComposerTextView.swift" > "$d/tmp" && mv "$d/tmp" "$d/ComposerTextView.swift"
check "容器高度不再走行数上限" FAIL "$d"

echo "failed: $fails"
exit "$fails"
