#!/usr/bin/env bash
# Push the repo plugin to the four node hosts, and say which nodes still need a reload.
#
# Why: tools/sync-plugin.sh only touches THIS machine and check_plugin_drift_all.sh only reports.
# Measured 2026-11-11: the repo carried the #115 approval-card identity fix, the local copy was
# synced by hand, and m1/m4/devbox/node-3 were all still on the 11-09 build — a release that reached
# nobody. This script is the missing write half.
#
# "Is it current?" is a WHOLE-DIRECTORY fingerprint, not adapter.py's hash alone (M-449,
# 2026-11-26 实踩): bumping plugin.yaml's version changes the version every node reports while
# leaving adapter.py byte-identical, so an adapter-only check printed "files already current" and
# pushed nothing — the repo carried 0.7.100 and all four nodes stayed on 0.7.0. The definition
# lives in tools/plugin_dir_fingerprint.sh, so the repo, every node and check_plugin_drift_all.sh
# all compute the same string.
#
#   tools/deploy_plugin_all.sh                  # all four nodes
#   tools/deploy_plugin_all.sh m4               # one node
#   tools/deploy_plugin_all.sh --force          # copy even when the fingerprint already matches
#   tools/deploy_plugin_all.sh --dry-run        # show what would happen
#
# Each node's on-disk version string is printed next to the repo's, so a copy that landed is
# visible without a second trip.
#
# This script copies files only. Reloading a node is deliberately a separate, human step: a reload
# command written inside a script referenced from inside the gateway is refused by Hermes' terminal
# guard, which cannot tell a remote node's service from the gateway running it. So: copy here, read
# the per-node version, then have the node reloaded from a shell OUTSIDE the gateway (the nodes
# still pending are listed at the end). Files being current is NOT the same as the fix being live.
#
# ssh goes through ~/.ssh/config aliases (frp is the primary path). A node-side reload does not
# touch the emulators — verified 2026-11-11 with a qa lane running against m1/devbox.
set -uo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SRC="$REPO/plugin/hermeslink"
FP_SCRIPT="$REPO/tools/plugin_dir_fingerprint.sh"
REMOTE_PLUGIN='~/.hermes/plugins/hermeslink'
NODES=(m1 m4 devbox node-3)
DRY_RUN=0
FORCE=0
picked=()
PENDING=()

for arg in "$@"; do
    case "$arg" in
        --dry-run) DRY_RUN=1 ;;
        --force) FORCE=1 ;;
        -h|--help) sed -n '2,31p' "$0"; exit 0 ;;
        *) picked+=("$arg") ;;
    esac
done
[[ ${#picked[@]} -gt 0 ]] && NODES=("${picked[@]}")

WANT_FP=$(bash "$FP_SCRIPT" "$SRC")
WANT_VER=$(bash "$FP_SCRIPT" --version "$SRC")
echo "repo plugin: fingerprint=$WANT_FP  version=$WANT_VER"
[[ $DRY_RUN == 1 ]] && echo "(dry run: nothing is copied)"
[[ $FORCE == 1 && $DRY_RUN == 0 ]] && echo "(--force: files are copied even when the fingerprint already matches)"

# One round trip per node: run the shared fingerprint helper on the node, fed over stdin, with the
# node's own install dir as argv. Prints "<fingerprint> <version>" (or "missing unknown+nohash").
remote_state() {
    timeout 20 ssh -o BatchMode=yes -o ConnectTimeout=6 "$1" \
        "bash -s -- --both $REMOTE_PLUGIN" < "$FP_SCRIPT" 2>/dev/null | tr -d '\r'
}

rc=0
for node in "${NODES[@]}"; do
    printf '\n== %-5s ' "$node"
    os=$(timeout 15 ssh -o BatchMode=yes -o ConnectTimeout=6 "$node" 'uname -s' 2>/dev/null | tr -d '\r')
    if [[ -z "$os" ]]; then
        echo "unreachable — skipped"
        rc=1
        continue
    fi
    have_fp=""; have_ver=""
    read -r have_fp have_ver < <(remote_state "$node") || true
    [[ -z "$have_fp" ]] && have_fp="missing"
    [[ -z "$have_ver" ]] && have_ver="unknown+nohash"
    echo "$os  installed fp=$have_fp ver=$have_ver  want fp=$WANT_FP ver=$WANT_VER"

    if [[ $DRY_RUN == 1 ]]; then
        if [[ $have_fp == "$WANT_FP" && $FORCE == 0 ]]; then
            echo "   files already current"
        else
            echo "   would copy $SRC -> $REMOTE_PLUGIN (backup kept)"
        fi
        PENDING+=("$node ($os)")
        continue
    fi

    if [[ $have_fp == "$WANT_FP" && $FORCE == 0 ]]; then
        echo "   files already current (--force to copy anyway)"
        PENDING+=("$node ($os)")
        continue
    fi

    # Copy over ssh stdin: no rsync dependency, one round trip, backup before replacing.
    # __pycache__/*.pyc never travel (the fingerprint ignores them too), so a stale .pyc from the
    # repo can never shadow the freshly copied source on the node.
    if tar -C "$REPO/plugin" -cf - --exclude='__pycache__' --exclude='*.pyc' hermeslink \
        | timeout 120 ssh -o BatchMode=yes "$node" '
            set -e
            d="$HOME/.hermes/plugins"
            ts=$(date +%Y%m%d-%H%M%S)
            if [ -d "$d/hermeslink" ]; then mv "$d/hermeslink" "$d/hermeslink.bak-$ts"; fi
            mkdir -p "$d/hermeslink"
            tar -xf - -C "$d/hermeslink" --strip-components=1
            # keep only the two newest backups
            ls -1dt "$d"/hermeslink.bak-* 2>/dev/null | tail -n +3 | xargs -r rm -rf
        ' 2>&1 | tr -d '\r'
    then
        new_fp=""; new_ver=""
        read -r new_fp new_ver < <(remote_state "$node") || true
        echo "   copied -> installed fp=$new_fp ver=$new_ver"
        [[ "$new_fp" != "$WANT_FP" ]] && rc=1
    else
        echo "   COPY FAILED"
        rc=1
        continue
    fi
    PENDING+=("$node ($os)")
done

# Record the deployed batch (A-424): the gateway's `plugin_expected` must come from what was
# actually pushed, not from the live repo (a lane merge used to bump it and light up every node).
# The expected string is the same `<version>+<adapter hash>` the plugin reports at runtime. This
# marker is the single "expected" source the gateway reads. Skipped on --dry-run.
if [[ $DRY_RUN == 0 ]]; then
    MARKER="${HERMESLINK_PLUGIN_EXPECTED_FILE:-${HERMES_HOME:-$HOME/.hermes}/hermeslink-plugin-expected}"
    mkdir -p "$(dirname "$MARKER")" && printf '%s\n' "$WANT_VER" > "$MARKER"
    echo "expected: $WANT_VER -> $MARKER"
fi

printf '\n== disk state vs repo\n'
"$REPO/tools/check_plugin_drift_all.sh" || rc=1

if [[ ${#PENDING[@]} -gt 0 ]]; then
    printf '\n== 还需要各节点自行重载（必须在网关之外的 shell 里做）\n'
    printf '   节点不重载就仍跑旧插件 —— 只看磁盘指纹不能当「已部署」。待重载：\n'
    printf '     %s\n' "${PENDING[@]}"
    printf '   重载方式见 ops/docs 里的节点重启步骤（macOS 走 launchd，Linux 走 systemd --user）。\n'
fi
exit "$rc"
