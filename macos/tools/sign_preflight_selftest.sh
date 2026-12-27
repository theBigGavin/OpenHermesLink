#!/usr/bin/env bash
# sign_preflight_selftest —— `--sign-preflight` 的「状态 vs 故障」门禁本体（#259）。
#
# 为什么有它：#259 里 `HermesLink --sign-preflight`（不带身份）打印 `keychain=identityMissing`，
# 那是「未指定身份」的**正常状态**，读起来却像「钥匙串里没有可用身份」的**故障**。
# 本脚本把这条区别变成会红的判据：
#   S1 未指定身份必须走独立分支（`.notSpecified`）并明写「未指定签名身份（非故障）」（旧源码没有 → 红）。
#   S2 未指定/ad-hoc 分支**不得**打印 `keychain=`（否则又会把 not-specified 印成 identityMissing）。
#   S3 指定了但钥匙串里没有 → `.identityMissing` 必须返回 `.blocked` 且**点名**缺哪个身份。
#   S4 反向自检（hermetic）：把改前的措辞喂进**同一套静态判据**，必须能红 —— 证明判据本身
#      不是「恒绿」。D①②③ 要真机二进制，本机（无 swift/无 mac）恒 SKIP，S4 是这台机器上
#      唯一能证明「改完不是永不红」的读数。
#   D 真机三连（有二进制时才跑）：
#      ① 不带身份 → rc=0 且 stdout 含「未指定」、不含 `keychain=identityMissing`；
#      ② 指定一个不存在的身份 → **rc≠0**（反向自检：改完不是永不红）；
#      ③ 显式 `--identity -`（ad-hoc）→ rc=0；
#      ④ 指定一个真实存在的身份 → rc=0（无可用身份则记「未测」）。
#
# 本机（Linux 沙箱）没有 swift，也没有到 m1 的 ssh：S1..S3 照跑（对着源码静态判），
# D 若找不到二进制就明确打「未测」，不假装绿。
# 想看 D 的读数：在 mac 上 `swift build` 后把 `SIGN_PREFLIGHT_BIN` 指向 `.build/debug/HermesLink`。
#
# 用法：bash macos/tools/sign_preflight_selftest.sh [SignPreflight.swift]
# 读数：末行 `fails=N`（0=绿）。
set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
MACOS_DIR="$(cd "$HERE/.." && pwd)"
SRC="${1:-$MACOS_DIR/Sources/HermesLink/SignPreflight.swift}"
fails=0
ok()  { printf 'PASS  %s — %s\n' "$1" "$2"; }
bad() { printf 'FAIL  %s — %s\n' "$1" "$2"; fails=$((fails+1)); }

[ -f "$SRC" ] || { printf 'FAIL  src_present — 找不到 %s\n' "$SRC"; echo "fails=1"; exit 1; }

# ---- S1..S3 静态：判定表结构与措辞（python 读源码；旧实现必然红）---------------------
static_check() {   # $1 = 源码路径 → 逐行打印 fail 项（无 fail 则空）
python3 - "$1" <<'PY'
import sys, pathlib, re
p = pathlib.Path(sys.argv[1]); t = p.read_text(encoding='utf-8')

def case_block(name):
    """取 `case .name:` 到下一个同级 `case ` 之间的正文。"""
    m = re.search(r'\n\s*case \.' + name + r'\b', t)
    if not m:
        return None
    rest = t[m.end():]
    nxt = re.search(r'\n\s*case \.[A-Za-z]', rest)
    return rest[:nxt.start()] if nxt else rest

fails = []
# S1：未指定 → 独立分支 + 明写「非故障」
if '.notSpecified' not in t or '未指定' not in t or '非故障' not in t:
    fails.append('S1 无「未指定身份=非故障」的独立分支（旧实现只有 ok/blocked）')
# S2：未指定/ad-hoc 分支不得打印 keychain=（否则又像 identityMissing 故障）
for nm in ('notSpecified', 'adHoc'):
    b = case_block(nm)
    if b is None:
        fails.append(f'S2 缺 case .{nm}')
    elif 'keychain=' in b:
        fails.append(f'S2 case .{nm} 仍打印 keychain=（会把状态印成故障）')
# S3：指定但缺身份 → .blocked 且点名身份
b = case_block('identityMissing')
if b is None or '.blocked' not in b:
    fails.append('S3 case .identityMissing 不是 .blocked（还有身份缺失不报红的口子）')
elif '\\(identity)' not in b and '\\(identity' not in b:
    fails.append('S3 case .identityMissing 未点名缺的是哪个身份')
# 附带：ok 分支仍是绿（不该被顺手改坏）
b = case_block('usable') or t
if 'keychain=' not in t:
    fails.append('S-ok 找不到 keychain= 读数行（绿态读数被删）')
print('\n'.join(fails))
PY
}

static_out="$(static_check "$SRC")"
if [ -z "$static_out" ]; then
    ok "S1/S2/S3 静态" "未指定=非故障分支；ad-hoc/未指定不印 keychain=；缺身份=.blocked 且点名"
else
    while IFS= read -r line; do [ -n "$line" ] && bad "${line%% *}" "${line#* }"; done <<< "$static_out"
fi

# ---- S4 反向自检（hermetic）：改前措辞喂同一判据必须能红 ----------------------------
# 内联一份改前实现（未指定走 .ok、没有 .notSpecified/.adHoc、CLI 恒印 keychain=），
# 跑同一套 static_check，断言它必须产出 ≥1 条 FAIL —— 判据自身可红，不是恒绿。
OLD_SRC="$(mktemp)"
trap 'rm -f "$OLD_SRC"' EXIT
cat > "$OLD_SRC" <<'SWIFT'
enum SignPreflight {
    enum ConsoleUser { case guiUser(String), loginWindow, unknown(String) }
    enum KeychainState { case usable, locked, identityMissing, unknown(String) }
    enum Verdict { case ok, blocked(String) }
    static func evaluate(identity: String, console: ConsoleUser, keychain: KeychainState) -> Verdict {
        if identity.isEmpty || identity == "-" { return .ok }
        switch keychain {
        case .usable: return .ok
        case .identityMissing:
            return .blocked("钥匙串里找不到签名身份 \"\(identity)\"（security find-identity -v -p codesigning 无此条目）。")
        case .unknown(let why): return .blocked("无法判断 keychain 状态：\(why)")
        }
    }
    static func runAndExit(identity: String) -> Never {
        let owner = run("/usr/bin/stat", ["-f", "%Su", "/dev/console"]).out
        switch evaluate(identity: identity, console: consoleUser(rawOwner: owner), keychain: .unknown("x")) {
        case .ok:
            print("sign-preflight: ok console=\(console) keychain=\(keychain)")
            exit(0)
        case .blocked(let msg):
            FileHandle.standardError.write(Data(("sign-preflight: BLOCKED\n" + msg + "\n").utf8))
            exit(1)
        }
    }
}
SWIFT
old_out="$(static_check "$OLD_SRC")"
if [ -n "$old_out" ]; then
    ok "S4 反向自检" "改前措辞喂同一判据 → $(printf '%s' "$old_out" | tr '\n' ';')（判据可红，非恒绿）"
else
    bad "S4 反向自检" "改前措辞竟然判绿 —— 判据失效（恒绿/永不红）"
fi

# ---- D 真机三连（有二进制才跑）------------------------------------------------------
BIN="${SIGN_PREFLIGHT_BIN:-}"
if [ -z "$BIN" ]; then
    for c in "$MACOS_DIR/.build/debug/HermesLink" "$MACOS_DIR/.build/release/HermesLink"; do
        [ -x "$c" ] && { BIN="$c"; break; }
    done
fi
if [ -z "$BIN" ] || [ ! -x "$BIN" ]; then
    printf 'SKIP  D 真机三连 — 未测（本机无已构建二进制；无 swift/无 ssh，见脚本头）\n'
else
    out="$("$BIN" --sign-preflight </dev/null 2>&1)"; rc=$?
    if [ "$rc" -eq 0 ] && printf '%s' "$out" | grep -q '未指定' \
       && ! printf '%s' "$out" | grep -q 'keychain=identityMissing'; then
        ok "D① 未指定身份" "rc=${rc}；$(printf '%s' "$out" | tr '\n' ' ' | cut -c1-90)"
    else
        bad "D① 未指定身份" "rc=$rc out=$(printf '%s' "$out" | tr '\n' ' ' | cut -c1-120)"
    fi

    miss='___hermeslink_no_such_identity___'
    out="$("$BIN" --sign-preflight "$miss" </dev/null 2>&1)"; rc=$?
    if [ "$rc" -ne 0 ] && printf '%s' "$out" | grep -qF "$miss"; then
        ok "D② 不存在的身份必须红（反向自检）" "rc=${rc}；点名 $miss"
    else
        bad "D② 不存在的身份必须红（反向自检）" "rc=${rc}（期望≠0且点名）；out=$(printf '%s' "$out" | tr '\n' ' ' | cut -c1-120)"
    fi

    out="$("$BIN" --sign-preflight - </dev/null 2>&1)"; rc=$?
    [ "$rc" -eq 0 ] && ok "D③ 显式 ad-hoc" "rc=0" || bad "D③ 显式 ad-hoc" "rc=$rc"

    if command -v security >/dev/null 2>&1; then
        real="$(security find-identity -v -p codesigning 2>/dev/null \
                | sed -n 's/.*"\(Apple Development:[^"]*\)".*/\1/p' | head -1)"
        if [ -n "$real" ]; then
            out="$("$BIN" --sign-preflight "$real" </dev/null 2>&1)"; rc=$?
            [ "$rc" -eq 0 ] && ok "D④ 存在的身份" "rc=0（${real}）" \
                            || bad "D④ 存在的身份" "rc=${rc}（${real}）；$(printf '%s' "$out" | tr '\n' ' ' | cut -c1-120)"
        else
            printf 'SKIP  D④ 存在的身份 — 未测（钥匙串里没有可用身份，跳过）\n'
        fi
    else
        printf 'SKIP  D④ 存在的身份 — 未测（本机无 security，非 macOS）\n'
    fi
fi

echo "fails=$fails"
[ "$fails" -eq 0 ]
