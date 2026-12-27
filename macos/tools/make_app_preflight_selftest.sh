#!/usr/bin/env bash
# make_app_preflight_selftest —— make_app.sh 的前置检查门禁本体（#257）。
#
# 为什么有它：#257 里 make_app.sh 在 m4 上崩在 `SDK_SRC: unbound variable`，
# 且 ssh 非交互上下文拿不到 login keychain，「签名成功」这个读数根本拿不到。
# 该脚本自带夹具断言 make_app.sh 的**行为**：
#
#   A0 夹具(改前必红)：引用一个未解析的 SDK 变量，`set -u` 下确实 unbound —— 这就是改前症状。
#                       （m4 实测：bash 3.2(UTF-8) 把 `$SDK_SRC` 后紧跟的全角右括号首字节
#                        并进变量名 → `SDK_SRC<0xEF>` unbound。Linux bash 5.1 不再吞该字节，
#                        故夹具用「变量真的未设置」复现同一 unbound 症状，任何 bash 上都确定。）
#   A1 静态：make_app.sh 不得再有「$VAR 紧跟非 ASCII 字节」的危险邻接（改前 :70 命中）。
#   A2 动态：--preflight 在 `set -u` 下走「SDK 缺失」分支不 unbound 且 rc=0。
#   B1 --preflight 打印 SDK 路径 / 签名身份状态 / 非交互（ssh/CI）替代路径，rc=0。
#   C1 反向短路：把 SDK 变量短路成空 → 必须报**明确错误**（rc≠0）而不是 unbound。
#
# 门禁读数：bash macos/tools/make_app_preflight_selftest.sh → fails=0
# 反向读数：本脚本 A0 打印「改前必红」的 unbound 行，C1 打印反向短路的明确错误行。
set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
MAKE_APP="$HERE/make_app.sh"
fails=0
ok()  { printf 'PASS  %s — %s\n' "$1" "$2"; }
bad() { printf 'FAIL  %s — %s\n' "$1" "$2"; fails=$((fails+1)); }

[ -f "$MAKE_APP" ] || { printf 'FAIL  make_app_missing — 找不到 %s\n' "$MAKE_APP"; echo "fails=1"; exit 1; }

# ---- A0 夹具：改前症状（引用未解析的 SDK 变量 → set -u unbound）-------------------
ref="$( (set -u; unset SDK_SRC; printf '缺（%s）\n' "$SDK_SRC") 2>&1 )"
refrc=$?
if [ "$refrc" -ne 0 ] && printf '%s' "$ref" | grep -q 'unbound variable'; then
  ok "A0 夹具(改前必红)" "未设 SDK_SRC 时引用 → $(printf '%s' "$ref" | grep -o 'SDK_SRC: unbound variable')"
else
  bad "A0 夹具(改前必红)" "夹具没复现 unbound（rc=$refrc, out=${ref}）"
fi

# ---- A1 静态：不得再有「$VAR 紧跟非 ASCII 字节」------------------------------------
if python3 - "$MAKE_APP" <<'PY'
import re, sys, pathlib
t = pathlib.Path(sys.argv[1]).read_text(encoding='utf-8')
hits = []
for n, line in enumerate(t.splitlines(), 1):
    for m in re.finditer(r'\$[A-Za-z_][A-Za-z0-9_]*(?=[^\x00-\x7f])', line):
        hits.append(f"{n}: {line.strip()}")
if hits:
    print("\n".join(hits)); sys.exit(1)
PY
then
  ok "A1 静态无危险邻接" 'make_app.sh 无 $VAR<非ASCII>（改前 :70 命中）'
else
  bad "A1 静态无危险邻接" '仍存在 $VAR 紧邻非 ASCII 字节（见上）'
fi

# ---- A2 动态：--preflight 走「SDK 缺失」分支不 unbound ------------------------------
out="$(SDK_SRC="$HERE/__no_such_sdk__.js" bash "$MAKE_APP" --preflight </dev/null 2>&1)"; rc=$?
if [ "$rc" -eq 0 ] && ! printf '%s' "$out" | grep -q 'unbound variable' \
   && printf '%s' "$out" | grep -q '^SDK 状态: 缺失'; then
  ok "A2 set -u 不 unbound" "缺 SDK 分支 rc=0，无 unbound：$(printf '%s' "$out" | grep '^SDK 状态:')"
else
  bad "A2 set -u 不 unbound" "rc=${rc}；$(printf '%s' "$out" | grep -E 'unbound|^SDK 状态' | tr '\n' ' ')"
fi

# ---- B1 --preflight 读数（SDK 路径 / 身份状态 / 非交互替代路）------------------------
out="$(bash "$MAKE_APP" --preflight </dev/null 2>&1)"; rc=$?
sdk_line="$(printf '%s' "$out" | grep -m1 '^SDK 路径:')"
id_line="$(printf '%s' "$out" | grep -m1 '^身份状态:')"
ni_line="$(printf '%s' "$out" | grep -m1 '^上下文: 非交互')"
if [ "$rc" -eq 0 ] && [ -n "$sdk_line" ] && [ -n "$id_line" ] && [ -n "$ni_line" ]; then
  ok "B1 preflight 读数" "rc=0 | $sdk_line | $id_line | $ni_line"
else
  bad "B1 preflight 读数" "rc=$rc sdk='$sdk_line' id='$id_line' 非交互='$ni_line'"
fi

# ---- C1 反向短路：SDK 变量为空 → 明确错误，不是 unbound ------------------------------
out="$(SDK_SRC= bash "$MAKE_APP" --preflight </dev/null 2>&1)"; rc=$?
if [ "$rc" -ne 0 ] && printf '%s' "$out" | grep -q 'SDK_SRC 为空' \
   && ! printf '%s' "$out" | grep -q 'unbound variable'; then
  ok "C1 反向短路" "SDK_SRC 空 → rc=${rc}；$(printf '%s' "$out" | grep 'SDK_SRC 为空')"
else
  bad "C1 反向短路" "rc=${rc}；$(printf '%s' "$out" | grep -E 'unbound|SDK_SRC 为空' | tr '\n' ' ')"
fi

echo "fails=$fails"
[ "$fails" -eq 0 ]
