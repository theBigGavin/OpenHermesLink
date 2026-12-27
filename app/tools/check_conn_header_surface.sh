#!/usr/bin/env bash
# 判据：连接面单一真源（A-272 / #272，Gate: conn_ui_single_source）。
#
# 背景：连接状态有两个来源会互相打脸 —— 标题胶囊（`Link.state`，活状态）与列表头那行
# 红字（`Link.reason`，粘性，只在握手成功时清空）。REST 超时之类的**非链路失败**也写进
# `reason`，于是「胶囊绿 + 红字红」长期挂在列表头上（owner 2026-11-15）。
#
# 两条断言：
#   1) 对话列表头（`ContactsScreen.kt`）不得再消费 `Link.reason` / `Failures.text` ——
#      状态只由胶囊表达。
#   2) `Link.reason` 是连接面的单一真源：只有**链路失败**写它、握手成功清空它；每个写点
#      必须在**同一行**带 `LINK-REASON:` 白名单标记。非链路失败（REST / 清单等）走
#      `Link.opFailures` 内联，不许再往 `reason` 里塞全局横幅。
#
# 两条断言各带反向自检：喂一份故意含缺陷的副本，必须变红；不变红说明判据失效。
#
# 用法：
#   app/tools/check_conn_header_surface.sh
#
# 退出码：全过 0，有 FAIL 1。
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
SRC="$ROOT/app/src/main/java/cd/hermes/hermeslink"
CONTACTS="$SRC/ContactsScreen.kt"

# 写点：对 Link.reason 的赋值（`reason.value = …` / `Link.reason.value = …`）。
WRITE_RE='(Link\.reason\.value|[^A-Za-z]reason\.value)[[:space:]]*='
# 白名单标记：写点同一行必须出现它，否则判红。
MARK='LINK-REASON:'
# 列表头消费点（读出来直接渲染）。
CONSUME_RE='Link\.reason|Failures\.text'

fail_count=0

# 断言 2 判定：扫一棵源码树的全部 .kt，逐个写点检查白名单标记。
# 反向自检也复用它（传临时树）。
judge_writes() {
    local dir="$1"
    local hits
    hits="$(grep -rnE --include='*.kt' "$WRITE_RE" "$dir" 2>/dev/null || true)"
    if [ -z "$hits" ]; then
        printf '    FAIL 扫描不到任何 Link.reason 写点（判据口径或目标树不对）\n'
        return 1
    fi
    local total=0 unmarked=0
    while IFS= read -r line; do
        [ -n "$line" ] || continue
        total=$((total + 1))
        if ! printf '%s\n' "$line" | grep -qF "$MARK"; then
            printf '    FAIL 白名单外的写点（连接面不是单一真源）: %s\n' "$line"
            unmarked=$((unmarked + 1))
        fi
    done <<< "$hits"
    if [ "$unmarked" -gt 0 ]; then
        return 1
    fi
    printf '    ok: %s 个写点全部带 %s 白名单标记\n' "$total" "$MARK"
    return 0
}

# 断言 1 判定：列表头不得出现消费点。反向自检也复用它。
judge_consume() {
    local file="$1"
    local hits
    hits="$(grep -nE "$CONSUME_RE" "$file" 2>/dev/null || true)"
    if [ -n "$hits" ]; then
        while IFS= read -r line; do
            printf '    命中: %s\n' "$line"
        done <<< "$hits"
        return 1
    fi
    printf '    ok: 列表头无 Link.reason / Failures.text 消费\n'
    return 0
}

echo "== 断言 1：列表头不消费连接错误文本（${CONTACTS#"$ROOT/"}）=="
if [ ! -f "$CONTACTS" ]; then
    printf '    FAIL 目标文件不存在：%s\n' "$CONTACTS"
    fail_count=$((fail_count + 1))
elif judge_consume "$CONTACTS"; then
    :
else
    printf '    FAIL 列表头重新引用了 Link.reason / Failures.text\n'
    fail_count=$((fail_count + 1))
fi

echo "== 断言 2：Link.reason 写点全部在白名单内（${SRC#"$ROOT/"}）=="
if [ ! -d "$SRC" ]; then
    printf '    FAIL 源码目录不存在：%s\n' "$SRC"
    fail_count=$((fail_count + 1))
elif judge_writes "$SRC"; then
    :
else
    printf '    FAIL 出现白名单外的 Link.reason 写点\n'
    fail_count=$((fail_count + 1))
fi

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

echo "== 反向自检 1：列表头重新读 reason 的副本必须 FAIL =="
SELF1="$TMP/ContactsScreen.with_defect.kt"
cp "$CONTACTS" "$SELF1" 2>/dev/null && printf '\n    val error by Link.reason\n' >> "$SELF1"
if judge_consume "$SELF1"; then
    printf '    FAIL 反向自检未变红：含缺陷副本被判通过，判据失效\n'
    fail_count=$((fail_count + 1))
else
    printf '    ok 反向自检：含缺陷副本如预期 FAIL（判据能红）\n'
fi

echo "== 反向自检 2：多一处无标记写点的副本必须 FAIL =="
SELF2="$TMP/src_defect"
cp -r "$SRC" "$SELF2"
printf '\n    reason.value = "selftest unmarked write"\n' >> "$SELF2/Link.kt"
if judge_writes "$SELF2"; then
    printf '    FAIL 反向自检未变红：多出的无标记写点被判通过，判据失效\n'
    fail_count=$((fail_count + 1))
else
    printf '    ok 反向自检：多出的无标记写点如预期 FAIL（判据能红）\n'
fi

echo "fails=$fail_count"
[ "$fail_count" -eq 0 ] && exit 0 || exit 1
