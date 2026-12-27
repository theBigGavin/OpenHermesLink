#!/usr/bin/env bash
# version_log_idempotent_test —— tools/version.sh `log` 的「同一 (VERSION,BUILD) 只许一行」自检（M-481）。
#
# 为什么要有它：`log` 原来只 append VERSION-LOG.tsv。回填历史、或对同一个 build 再跑一遍 `log`，
# 就会写出两行同号；版本门禁（tools/check_version_parity.py）的「构建号严格递增」随即看到同号
# →「构建号未递增」，把下一次发版窗口挡死（M-481 现场：`0.7.100 build 417 在 417 之后`）。
# 判据：同一 (VERSION,BUILD) 已有行时**就地更新**（时间/sha，保留人写的备注），不追加第二行；
# 历史里残留的同键重复行也一并收敛成一行。
#
# 被测树：REPO（默认=本脚本所在仓；工位自测/门禁可用 REPO=<树> 覆盖）。在**合成 git 仓**里跑
# 真 version.sh，绝不碰产品仓的 VERSION/BUILD/VERSION-LOG.tsv。
# 合成树自带 git 身份（host 的 git 身份在 hermeslink/.git/config 里，fresh `git init` 取不到）。
# 退出码：0=fails=0；1=有红（逐项列）。
set -uo pipefail
REPO=${REPO:-$(cd "$(dirname "$0")/.." && pwd)}
VS="$REPO/tools/version.sh"
if [ ! -f "$VS" ]; then
    echo "FAIL  script_present — 被测树里没有 $VS（REPO=$REPO）"
    echo "fails=1"; exit 1
fi
T="$(mktemp -d "${TMPDIR:-/tmp}/vlogidem.XXXXXX")" || { echo "FAIL  no_scratch — 建不出临时目录"; echo "fails=1"; exit 1; }
trap 'rm -rf "$T"' EXIT
# 别让 git 走出合成树去找祖先 .git。
export GIT_CEILING_DIRECTORIES="$T"
fails=0
ok()  { echo "PASS  $1 — $2"; }
bad() { echo "FAIL  $1 — $2"; fails=$((fails + 1)); }

# mk <dir> [version.sh 路径]：建带身份的 git 仓（VERSION 0.9.0 / BUILD 500 / 空 VERSION-LOG），
# 提交后回显首提交短 sha。
mk() {
    local d="$1" vs="${2:-$VS}"
    mkdir -p "$d/tools"
    cp "$vs" "$d/tools/version.sh"
    printf '0.9.0\n' >"$d/VERSION"
    printf '500\n' >"$d/BUILD"
    : >"$d/VERSION-LOG.tsv"
    ( cd "$d" && git init -q . && git config user.name lane && git config user.email lane@local \
      && git add -A && git commit -qm init && git rev-parse --short HEAD )
}
runlog() { ( cd "$1" && bash tools/version.sh log "${@:2}" 2>&1 ); }   # 回显 version.sh 输出，rc 交调用方

# ========== ① 同一 build 连调两次 → 只有一行，且 sha 更新为后一次 ==========
d="$T/case1"; mk "$d" >/dev/null
runlog "$d" firstsha >/dev/null
out="$(runlog "$d" secondsha)"; rc=$?
n="$(wc -l <"$d/VERSION-LOG.tsv" | tr -d ' ')"
same="$(grep -c $'^0.9.0\t500\t' "$d/VERSION-LOG.tsv")"
if [ "$rc" -eq 0 ] && [ "$n" = "1" ] && [ "$same" = "1" ] && grep -q $'\tsecondsha' "$d/VERSION-LOG.tsv"; then
    ok log_twice_one_row "rc=$rc；行数=$n；同键行=$same；sha 已更新为第二次的 secondsha"
else
    bad log_twice_one_row "rc=$rc；行数=$n；同键行=$same；$(printf '%s' "$out" | tr '\n' ' ')"
fi

# ========== ② 已记过同一 (VERSION,BUILD) → 就地更新、保留人写的备注，不追加 ==========
d="$T/case2"; mk "$d" >/dev/null
printf '0.9.0\t500\t2020-01-01T00:00:00+00:00\toldsha\t人写的备注\n' >"$d/VERSION-LOG.tsv"
( cd "$d" && git add -A && git commit -qm prelog )
out="$(runlog "$d" newsha)"; rc=$?
n="$(wc -l <"$d/VERSION-LOG.tsv" | tr -d ' ')"
if [ "$rc" -eq 0 ] && [ "$n" = "1" ] && grep -q $'\tnewsha\t人写的备注$' "$d/VERSION-LOG.tsv"; then
    ok log_updates_in_place "rc=$rc；行数=$n；sha→newsha、人写的备注保留"
else
    bad log_updates_in_place "rc=$rc；行数=$n；尾行='$(tail -1 "$d/VERSION-LOG.tsv")'；$(printf '%s' "$out" | tr '\n' ' ')"
fi

# ========== ③ 历史里已有同键重复行 → 一次 log 收敛成一行 ==========
d="$T/case3"; mk "$d" >/dev/null
printf '0.9.0\t500\t2020-01-01T00:00:00+00:00\ta\n0.9.0\t500\t2020-01-02T00:00:00+00:00\tb\n' >"$d/VERSION-LOG.tsv"
( cd "$d" && git add -A && git commit -qm dup )
out="$(runlog "$d" c)"; rc=$?
n="$(wc -l <"$d/VERSION-LOG.tsv" | tr -d ' ')"
if [ "$rc" -eq 0 ] && [ "$n" = "1" ]; then
    ok log_collapses_duplicates "rc=$rc；两行同键 → $n 行"
else
    bad log_collapses_duplicates "rc=$rc；行数=$n；$(printf '%s' "$out" | tr '\n' ' ')"
fi

# ========== ④ 能红：把「只 append」旧实现喂给 ② 的同一夹具，必须判出两行 ==========
p="$T/prefix/tools/version.sh"; mkdir -p "$T/prefix/tools"
cat >"$p" <<'SH'
#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
sha="${2:-unknown}"
printf '%s\t%s\t%s\t%s\n' "$(cat VERSION)" "$(cat BUILD)" "$(date -Iseconds)" "$sha" >> VERSION-LOG.tsv
tail -1 VERSION-LOG.tsv
SH
d="$T/case4"; mk "$d" "$p" >/dev/null
printf '0.9.0\t500\t2020-01-01T00:00:00+00:00\toldsha\t人写的备注\n' >"$d/VERSION-LOG.tsv"
( cd "$d" && git add -A && git commit -qm prelog )
out="$(runlog "$d" newsha)"; rc=$?
n="$(wc -l <"$d/VERSION-LOG.tsv" | tr -d ' ')"
if [ "$rc" -eq 0 ] && [ "$n" = "2" ]; then
    ok prefix_duplicates_same_build "旧实现把同一 (0.9.0,500) 写成 $n 行 —— 门禁会判「构建号未递增」，本判据对缺陷敏感"
else
    bad prefix_duplicates_same_build "旧实现行数=$n（期望 2）—— 判据对重复行不敏感 ✗"
fi

echo "fails=$fails"
[ "$fails" -eq 0 ] && exit 0 || exit 1
