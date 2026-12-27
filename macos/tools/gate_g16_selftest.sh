#!/usr/bin/env bash
# macos/tools/gate_g16_selftest.sh —— G16（markdown 表格占满气泡宽度 + 单元格不换行，M-437）的 hermetic 自检。
#
# 为什么要有它：G16 是 M-437（表格不占满气泡、单元格列内换行）的防回归门禁 —— 旧实现直接取
# 自然列宽（`columnWidths`）作渲染宽，总宽停在自然宽、离可用宽差一截；单元格只给固定列宽、
# 无 `.fixedSize(horizontal:)`，加粗长单元格会被折成两行。判据本身「能红能绿」必须自证，且
# **不需要 macOS / swift**：把合成源码目录喂给**真** gate.sh（`HL_G16_SRC` 覆盖扫描根），
# 断言 G16 判红/判绿与样本一致。
#
# 用法：bash macos/tools/gate_g16_selftest.sh   （退出码 = 失败用例数）
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
GATE="$HERE/gate.sh"
[ -f "$GATE" ] || { echo "FAIL 找不到被测 gate.sh：$GATE"; exit 1; }

fails=0
pass() { echo "PASS  $1${2:+ — $2}"; }
fail() { echo "FAIL  $1${2:+ — $2}"; fails=$((fails+1)); }

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

run_g16() {  # <src-dir> -> PASS|FAIL|OTHER
    local out
    out="$(HL_G16_SRC="$1" bash "$GATE" --offline 2>&1)"
    if printf '%s\n' "$out" | grep -q '✅ 表格占满气泡宽度且单元格不换行'; then echo PASS
    elif printf '%s\n' "$out" | grep -q '❌ 表格不占满气泡'; then echo FAIL
    else echo OTHER; fi
}

check() {  # <name> <want> <src-dir>
    local name="$1" want="$2" d="$3" got
    got="$(run_g16 "$d")"
    if [ "$got" = "$want" ]; then pass "$name" "G16=$got"; else fail "$name" "期望 ${want}，实得 $got"; fi
}

# 修复后形状（M-437）：fittedWidths 按 availableWidth 分配余量、displayWidths 有实量下限、
# TableBlock 用 fittedWidths + frame(maxWidth:.infinity)、单元格 fixedSize(horizontal:true)。
write_fixed() {  # <dir>
    local d="$1"; mkdir -p "$d"
    printf '%s\n' \
        'import Foundation' \
        'enum MdTableLayout {' \
        '    static let cellGap: CGFloat = 6' \
        '    static let cellFontSize: CGFloat = 12' \
        '    static func columnWidths(header: [String], rows: [[String]]) -> [CGFloat] { [] }' \
        '    static func displayWidths(header: [String], rows: [[String]]) -> [CGFloat] {' \
        '        var widths = columnWidths(header: header, rows: rows)' \
        '        let need = ceil(TextMeasure.width("x", size: cellFontSize)) + cellGap' \
        '        if need > 0 { widths[0] = need }' \
        '        return widths' \
        '    }' \
        '    static func fittedWidths(header: [String], rows: [[String]], availableWidth: CGFloat) -> [CGFloat] {' \
        '        let base = displayWidths(header: header, rows: rows)' \
        '        guard availableWidth > 0 else { return base }' \
        '        return base' \
        '    }' \
        '}' \
        'private struct TableBlock {' \
        '    var body: some View {' \
        '        let widths = MdTableLayout.fittedWidths(header: [], rows: [], availableWidth: 320)' \
        '        ScrollView(.horizontal) {' \
        '            Text("x").fixedSize(horizontal: true, vertical: false).frame(width: widths[0])' \
        '        }' \
        '        .frame(maxWidth: .infinity, alignment: .leading)' \
        '    }' \
        '}' > "$d/Markdown.swift"
}

# ① 绿：修复后形状。
d="$tmp/green"; write_fixed "$d"
check "填满可用宽 + 单元格不换行（M-437）" PASS "$d"

# ② 红（旧实现）：TableBlock 直接取自然列宽当渲染宽 —— 总宽停在自然宽、不占满气泡。
d="$tmp/red1"; write_fixed "$d"
printf '%s\n' 'private struct LegacyTableBlock {' \
    '    var body: some View { let widths = MdTableLayout.columnWidths(header: [], rows: []) }' \
    '}' >> "$d/Markdown.swift"
check "直接取 columnWidths 当渲染宽（总宽=自然宽）" FAIL "$d"

# ③ 红：单元格没有 fixedSize(horizontal: true) —— 列宽略窄时折行。
d="$tmp/red2"; write_fixed "$d"
sed -i.bak 's/fixedSize(horizontal: true, vertical: false)/fixedSize(horizontal: false, vertical: false)/' "$d/Markdown.swift"
check "单元格无 fixedSize(horizontal: true)（列内换行）" FAIL "$d"

# ④ 红：没有 fittedWidths（总宽不分配余量）。
d="$tmp/red3"; write_fixed "$d"
grep -v 'static func fittedWidths' "$d/Markdown.swift" > "$d/tmp" && mv "$d/tmp" "$d/Markdown.swift"
check "没有 fittedWidths（总宽不填满）" FAIL "$d"

# ⑤ 红：displayWidths 不用实量显示宽作下限（拉丁单元格被低估 → 换行）。
d="$tmp/red4"; write_fixed "$d"
grep -v 'TextMeasure.width' "$d/Markdown.swift" > "$d/tmp" && mv "$d/tmp" "$d/Markdown.swift"
check "缺实量显示宽下限（拉丁低估换行）" FAIL "$d"

# ⑥ 红：列宽不按 availableWidth 计算。
d="$tmp/red5"; write_fixed "$d"
sed -i.bak 's/availableWidth/availW/g' "$d/Markdown.swift"
check "列宽不按 availableWidth 计算" FAIL "$d"

# ⑦ 红：表格宿主没有 .frame(maxWidth: .infinity) —— 不占满气泡。
d="$tmp/red6"; write_fixed "$d"
grep -v 'maxWidth: .infinity' "$d/Markdown.swift" > "$d/tmp" && mv "$d/tmp" "$d/Markdown.swift"
check "宿主无 frame(maxWidth: .infinity)（不占满）" FAIL "$d"

echo "failed: $fails"
exit "$fails"
