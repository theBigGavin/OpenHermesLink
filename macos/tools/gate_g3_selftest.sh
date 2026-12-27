#!/usr/bin/env bash
# macos/tools/gate_g3_selftest.sh —— gate.sh 的 G3（Markdown 解析单测口径）的 hermetic 自检。
#
# 为什么要有它：2026-11-19 出现过自相矛盾的 mac_gate 读数 —— swift test 打出
#   「Executed 300 tests, with 0 failures (0 unexpected) in 1.146 (1.164) seconds」
# 却在 G3 判红。根因是旧口径卡**位置**：
#   swift test --filter MarkdownTests 2>&1 | tail -3 | grep -qE "Executed N tests, with 0 failures"
# 新版 Swift 在 XCTest 汇总行之后还会打印 swift-testing 的收尾行，汇总行落到 tail -3 之外 →
# grep 取不到 → 0 失败也判红。修法见 gate.sh：全量取**最后一条**汇总行、以 failures 数为准。
#
# 本自检**不需要 macOS / swift**：在 PATH 前面放一只假 `swift`（只 `cat` 一份夹具），把样本喂给
# **真** gate.sh，断言 G3 的判红/判绿与样本一致。既覆盖正向（0 失败判绿），也覆盖反向
# （有失败/无汇总行判红），并含「旧口径会漏、新口径必须抓」的那条关键样本。
#
# 用法：bash macos/tools/gate_g3_selftest.sh   （退出码 = 失败用例数）
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
GATE="$HERE/gate.sh"
[ -f "$GATE" ] || { echo "FAIL 找不到被测 gate.sh：$GATE"; exit 1; }

fails=0
pass() { echo "PASS  $1${2:+ — $2}"; }
fail() { echo "FAIL  $1${2:+ — $2}"; fails=$((fails+1)); }

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/bin"
cat > "$tmp/bin/swift" <<'SW'
#!/usr/bin/env bash
# 假 swift：忽略参数，把夹具原样吐到 stdout（gate.sh 只看 swift test 的输出文本）。
cat "${HL_G3_FIXTURE:?HL_G3_FIXTURE 未设置}"
SW
chmod +x "$tmp/bin/swift"

# 跑真 gate.sh（--offline：跳过需要网关的 G2），只看 G3 段的结果行。
expect() {  # name fixture want(PASS|FAIL)
    local name="$1" fx="$2" want="$3" out got
    printf '%b' "$fx" > "$tmp/fixture"
    out="$(PATH="$tmp/bin:$PATH" HL_G3_FIXTURE="$tmp/fixture" bash "$GATE" --offline 2>&1)"
    if printf '%s\n' "$out" | grep -q '✅ 解析用例全过'; then got=PASS
    elif printf '%s\n' "$out" | grep -q '❌ Markdown 用例失败'; then got=FAIL
    else got=OTHER; fi
    if [ "$got" = "$want" ]; then pass "$name" "G3=$got"; else fail "$name" "期望 ${want}，实得 $got"; fi
}

# 关键样本：汇总行之后还有 ≥3 行 swift-testing 收尾 → 汇总行落出 tail -3（旧口径会假红，
# 本自检在旧 gate.sh 上确实判红 —— 能红能绿的"红"半边就靠这条）。
expect "汇总行后带 swift-testing 收尾行（2026-11-19 假红场景）" \
    'Test Suite HermesLinkTests.xctest passed\n\t Executed 300 tests, with 0 failures (0 unexpected) in 1.1s\n◇ Test run started.\n◇ 1 test passed after 0.001 seconds\nTest run with 1 test passed after 0.002 seconds.\n' PASS
expect "确有失败（M=2）"        'Executed 5 tests, with 2 failures (0 unexpected) in 0.2s\n' FAIL
expect "单数用例全过（1 test, 0 failures）" 'Executed 1 test, with 0 failures (0 unexpected) in 0.1s\n' PASS
expect "编译失败、没有汇总行"   "error: cannot find 'X' in scope\n" FAIL
expect "空输出"                 '' FAIL

echo "failed: $fails"
exit "$fails"
