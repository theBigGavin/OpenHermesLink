#!/usr/bin/env bash
# 迭代标记：设备门禁按"迭代"记账，不按天数。
#
#   tools/gate_iteration.sh show            # 当前迭代 id
#   tools/gate_iteration.sh new [label]     # 开工时换一次（label 可写版本/主题）
#
# 规则（与 tools/check_gate_freshness.py 配套）：
#   * 一个迭代内必须有一次完整、全绿的设备扫描；迭代内发多个版本都复用这一次读数；
#   * 换迭代后没有新扫描，`release.sh` 会拒绝发版 —— 这条线不许绕。
#
# 为什么不是"每次发版都跑全套"：一个下午的视觉微调要发 3–5 版，每版 45–90 分钟的门禁
# 会把迭代节奏烧光；但要防的事（一整个迭代没跑过全套就发）仍然是红的。
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
FILE="$ROOT/.hermes-gate-iteration"

case "${1:-show}" in
  show)
    if [ -f "$FILE" ]; then cat "$FILE"; else echo "(未设置——发版门禁会退回按天数判)"; fi
    ;;
  new)
    label="${2:-}"
    [ -z "$label" ] && label="$(cat "$ROOT/VERSION" 2>/dev/null || echo dev)"
    id="it-$(date +%Y%m%d-%H%M)-$label"
    printf '%s\n' "$id" > "$FILE"
    echo "$id"
    ;;
  *)
    echo "usage: $0 [show|new [label]]" >&2
    exit 2
    ;;
esac
