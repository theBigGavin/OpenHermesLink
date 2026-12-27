#!/usr/bin/env bash
# 5 台 node 的插件是否与仓库一致（只读：只算指纹，不复制、不重启）。
#
# 为什么需要：`hermeslink-plugin-drift.timer` 调的是 `tools/sync-plugin.sh`，它只比对本机
# （$HOME/.hermes/plugins/hermeslink）。远端节点漂移因此完全不可见 —— 2026-11-01 实测
# node-3 的插件落后 4 天、devbox 落后一档，而本机每小时都打印 "plugin in sync"。
#
# 比的是**整目录指纹**（tools/plugin_dir_fingerprint.sh），不是 adapter.py 一个文件（M-449，
# 2026-11-26 实踩）：改 plugin.yaml 版本号不动 adapter.py，只比 adapter 会把"版本号没下发"
# 判成"一致"。指纹定义只此一份，deploy 脚本与远端节点算出的串因此可比。
#
#   tools/check_plugin_drift_all.sh          # 打印表（含各机版本串），有漂移时 exit 1
#
# 注意：这里比的是**磁盘上的文件**，不是正在跑的进程。文件已同步但没重启的节点，
# 运行中的插件仍是旧的 —— 用 `curl /api/v1/nodes` 看 plugin_version 才是"跑的是哪一版".
#
# ssh 入口一律用 ~/.ssh/config 里的别名（frp 是主路径；tailscale 只是备份，且 m1 的 tailnet
# 实测打洞失败、走 DERP 450–593ms，用 IP 查会稳定报 unreachable —— 2026-11-05 实测）。
# 不可达的节点记 unknown（不算漂移，但会打印）。
set -uo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
FP_SCRIPT="$REPO/tools/plugin_dir_fingerprint.sh"
REMOTE_PLUGIN='~/.hermes/plugins/hermeslink'
WANT=$(bash "$FP_SCRIPT" "$REPO/plugin/hermeslink")
WANT_VER=$(bash "$FP_SCRIPT" --version "$REPO/plugin/hermeslink")
echo "repo: fp=$WANT ver=$WANT_VER"

check() {
    local name=$1 host=$2 got fp ver
    got=$(timeout 20 ssh -o BatchMode=yes -o ConnectTimeout=5 "$host" \
          "bash -s -- --both $REMOTE_PLUGIN" < "$FP_SCRIPT" 2>/dev/null | tr -d '\r')
    if [ -z "$got" ]; then
        printf '%-6s %-14s unreachable\n' "$name" "-"
        return 0
    fi
    fp=${got%% *}; ver=${got##* }
    # 状态词留在行尾：ops 的 tools/patrol.sh 用 `grep -c ' ok$'` / `grep 'DRIFT'` 读本表，
    # 版本串插在中间即可，改口径时别把状态从行尾挪走（否则 patrol 的「几台一致」恒读 0）。
    if [ "$fp" = "$WANT" ]; then
        printf '%-6s %-14s ver=%-22s ok\n' "$name" "$fp" "$ver"
    else
        printf '%-6s %-14s ver=%-22s DRIFT\n' "$name" "$fp" "$ver"
        drift=1
    fi
}

drift=0
# 本机不走 ssh：直接读安装副本（沙箱里可能没有，记 unknown 不算漂移）
if [ -d "$HOME/.hermes/plugins/hermeslink" ]; then
    local_both=$(bash "$FP_SCRIPT" --both "$HOME/.hermes/plugins/hermeslink")
    lfp=${local_both%% *}; lver=${local_both##* }
    if [ "$lfp" = "$WANT" ]; then printf '%-6s %-14s ver=%-22s ok\n' "本地" "$lfp" "$lver"
    else printf '%-6s %-14s ver=%-22s DRIFT\n' "本地" "$lfp" "$lver"; drift=1; fi
else
    printf '%-6s %-14s unknown（本机无安装副本）\n' "本地" "-"
fi

check m1   m1
check m4   m4
check devbox devbox
check node-3  node-3

exit "$drift"
