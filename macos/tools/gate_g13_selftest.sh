#!/usr/bin/env bash
# macos/tools/gate_g13_selftest.sh —— G13（当前模型链路 M-423）的 hermetic 自检。
#
# 为什么要有它：G13 是 M-423 的防回归门禁 —— mac 端原来 runtime.get / op=runtime **零实现**，
# 从不问节点 → 只能显示卡片里的旧值或「—」。判据本身「能红能绿」必须自证，且**不需要
# macOS / swift**：把合成源码目录喂给**真** gate.sh（`HL_G13_SRC` 覆盖扫描根），断言 G13 判红/判绿
# 与样本一致。
#
# 用法：bash macos/tools/gate_g13_selftest.sh   （退出码 = 失败用例数）
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
GATE="$HERE/gate.sh"
[ -f "$GATE" ] || { echo "FAIL 找不到被测 gate.sh：$GATE"; exit 1; }

fails=0
pass() { echo "PASS  $1${2:+ — $2}"; }
fail() { echo "FAIL  $1${2:+ — $2}"; fails=$((fails+1)); }

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

run_g13() {  # <src-dir> -> PASS|FAIL|OTHER
    local out
    out="$(HL_G13_SRC="$1" bash "$GATE" --offline 2>&1)"
    if printf '%s\n' "$out" | grep -q '✅ 当前模型链路齐全'; then echo PASS
    elif printf '%s\n' "$out" | grep -q '❌ 当前模型链路缺失'; then echo FAIL
    else echo OTHER; fi
}

check() {  # <name> <want> <src-dir>
    local name="$1" want="$2" d="$3" got
    got="$(run_g13 "$d")"
    if [ "$got" = "$want" ]; then pass "$name" "G13=$got"; else fail "$name" "期望 ${want}，实得 $got"; fi
}

# 完整链路（修复后形状）：出站 runtime.get + 入站 case "runtime" + requestRuntime 调用 + 解析口径。
write_full() {  # <dir>
    local d="$1"; mkdir -p "$d"
    printf '%s\n' \
        'import Foundation' \
        'struct RuntimeModel { var model: String }' \
        'enum RuntimeGet {' \
        '    static func json(node: String, profile: String) -> String? { "runtime.get" }' \
        '}' \
        'enum CurrentModelResolver {' \
        '    static func resolve(runtime: RuntimeModel?, rows: [Msg]) -> String? {' \
        '        if let r = runtime { return r.model }' \
        '        return rows.last?.meta?["payload"] as? String  // current_model fallback' \
        '    }' \
        '}' > "$d/RuntimeModel.swift"
    printf '%s\n' \
        'import Foundation' \
        'func dispatch(_ f: [String: Any]) {' \
        '    switch f["op"] as? String {' \
        '    case "runtime": onRuntime(f)' \
        '    default: break' \
        '    }' \
        '}' \
        'func onRuntime(_ f: [String: Any]) {}' > "$d/Frames.swift"
    printf '%s\n' \
        'import Foundation' \
        'final class Sessions {' \
        '    func open() { requestRuntime() }' \
        '    func requestRuntime() {}' \
        '}' > "$d/Sessions.swift"
}

# ① 绿：四处齐全。
d="$tmp/green"; write_full "$d"
check "完整链路（修复后形状）" PASS "$d"

# ② 红（M-423 缺陷形状）：没有任何 runtime.get 帧构造。
d="$tmp/red1"; write_full "$d"
grep -v 'runtime.get' "$d/RuntimeModel.swift" > "$d/RuntimeModel.tmp" && mv "$d/RuntimeModel.tmp" "$d/RuntimeModel.swift"
check "没有 runtime.get 出站（从不问节点）" FAIL "$d"

# ③ 红：帧分发里没有 case "runtime"（op=runtime 被丢）。
d="$tmp/red2"; write_full "$d"
grep -v 'case "runtime"' "$d/Frames.swift" > "$d/Frames.tmp" && mv "$d/Frames.tmp" "$d/Frames.swift"
check "没有 case runtime 入站（徽标永不更新）" FAIL "$d"

# ④ 红：没有 requestRuntime 调用（打开会话不请求）。
d="$tmp/red3"; write_full "$d"
grep -v 'requestRuntime' "$d/Sessions.swift" > "$d/Sessions.tmp" && mv "$d/Sessions.tmp" "$d/Sessions.swift"
check "没有 requestRuntime 调用（打开不请求）" FAIL "$d"

# ⑤ 红：没有解析口径（CurrentModelResolver / ModelBadge）。
d="$tmp/red4"; write_full "$d"
grep -v 'CurrentModelResolver' "$d/RuntimeModel.swift" > "$d/RuntimeModel.tmp" && mv "$d/RuntimeModel.tmp" "$d/RuntimeModel.swift"
check "没有当前模型解析口径" FAIL "$d"

echo "failed: $fails"
exit "$fails"
