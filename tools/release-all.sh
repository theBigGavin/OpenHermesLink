#!/usr/bin/env bash
# 一轮发布：两端用同一套版本号一起出包、一起发布、最后对账。
#
#   tools/release-all.sh              # 用当前 VERSION/BUILD
#   tools/release-all.sh --bump       # 先把 BUILD 加一，再发这一轮
#   tools/release-all.sh --android    # 只发 Android（临时）
#   tools/release-all.sh --macos      # 只发 macOS（临时）
#   tools/release-all.sh --preflight-only   # 只跑前置检查（多端对齐门禁），不发版
#
# 为什么要有它：两端各自 release/publish 时，版本号会慢慢分叉（Android 0.4.x / Mac 0.30.x），
# 用户看到两个数字不知道是不是同一批。规则收敛到 VERSION + BUILD 之后，这里只负责按顺序跑：
#   version.sh（读/加一） → Android release+publish → macOS make_app+publish → 一致性门禁
set -euo pipefail
cd "$(dirname "$0")/.."

DO_BUMP=0
ONLY=""
PREFLIGHT_ONLY=0
for a in "$@"; do
    case "$a" in
        --bump) DO_BUMP=1 ;;
        --android) ONLY=android ;;
        --macos) ONLY=macos ;;
        --preflight-only) PREFLIGHT_ONLY=1 ;;
        *) echo "未知参数：$a" >&2; exit 2 ;;
    esac
done

# 多端特性对齐门禁：在动版本号/出包之前先跑。红就拒绝继续（exit 4），
# 不许先 bump 再发现缺口 —— 那样 VERSION 已经漂了，缺口却还在。
# `--preflight-only` 只跑这道前置检查，然后退出（不发版、不 bump），供门禁自检调用。
if ! python3 tools/check_feature_parity.py; then
    echo "== 多端特性对齐门禁未通过：拒绝发版（补 android/mac 锚点，或由 owner 签 waiver）" >&2
    exit 4
fi

# 版本一致性前置门禁：在 bump/出包/publish 之前跑。pre 只判「非本轮平台」的清单，
# 因为本轮平台自己的清单要 publish 之后才更新；both 时两端本轮都要 publish，pre 阶段
# 没有可判的清单，只判发布历史（构建号递增、版本不回退）。红就拒绝发版（exit 5，与特性
# 门禁的 4 区分）。若确有 owner 署名豁免（docs/VERSION-PARITY-WAIVER.tsv），这里会放行。
if ! python3 tools/check_version_parity.py --phase pre --releasing "${ONLY:-both}"; then
    echo "== 版本一致性前置门禁未通过：拒绝发版" >&2
    exit 5
fi
if [ "$PREFLIGHT_ONLY" = "1" ]; then
    echo "== preflight-only：两道前置检查通过，不发版"
    exit 0
fi

if [ "$DO_BUMP" = "1" ]; then
    ./tools/version.sh bump
fi
read -r VER BLD <<<"$(./tools/version.sh get | sed 's/version=//; s/ build=/ /')"
echo "== 本轮版本：$VER (build $BLD)"

if [ "$ONLY" != "macos" ]; then
    echo "== Android"
    ( cd app && ./tools/release.sh )
    ( cd app && ./tools/publish.sh )
fi

if [ "$ONLY" != "android" ]; then
    if [ "$(uname -s)" = "Darwin" ]; then
        echo "== macOS（本机构建）"
        ./macos/tools/publish_mac.sh "$VER" "$BLD" ""
    elif [ -f macos/tools/make_app.sh ]; then
        # 非 macOS：macOS 只能在 Mac 上编（Xcode 工具链）。发版链跑在 Linux 网关机上，
        # 自动驱动 m1 走完三段，不再以"提示人手工做"收场、也不静默跳过 mac 腿（否则 mac 端
        # 用户看到旧版本）：① ssh m1 构建 dmg ② scp 回传 ③ SKIP_BUILD=1 用预置 dmg 发布。
        # ssh 别名 m1 见 ops/docs/env-facts.md#1；m1 上的副本见 docs/MACHINE-LAYOUT.md
        # （~/hermes_space/hermeslink，rsync 快照）。MAC_REMOTE_DIR 与
        # ops/checks/markdown_parity_android.sh 同口径（远端仓库根，可用环境变量覆盖）。
        # 任一步失败即非 0 退出并保留原样读数。
        MAC_REMOTE_DIR="${MAC_REMOTE_DIR:-/Users/gavin/hermes_space/hermeslink}"
        echo "== macOS（在 m1 上构建）"
        echo "-- [1/3] ssh m1 构建 dmg"
        ssh m1 "cd '$MAC_REMOTE_DIR/macos' && ./tools/make_app.sh $VER $BLD" \
            || { rc=$?; echo "!! mac 腿第 1 步失败：ssh m1 构建 dmg（rc=$rc），原样读数见上" >&2; exit "$rc"; }
        echo "-- [2/3] scp 回传 dmg"
        mkdir -p macos/build
        scp "m1:$MAC_REMOTE_DIR/macos/build/HermesLink-$VER-$BLD.dmg" macos/build/ \
            || { rc=$?; echo "!! mac 腿第 2 步失败：scp 回传 dmg（rc=$rc），原样读数见上" >&2; exit "$rc"; }
        echo "-- [3/3] SKIP_BUILD=1 用预置 dmg 发布"
        SKIP_BUILD=1 ./macos/tools/publish_mac.sh "$VER" "$BLD" ""
    else
        # 本树不含 mac 构建脚本（rsync 快照 / 合成夹具）：交给 publish_mac.sh 自己按非 macOS
        # 处理 —— 它内含同一套 m1 驱动（直接调用会 ssh 构建 + 回传），不把"手工三段"留给使用者。
        echo "== macOS"
        ./macos/tools/publish_mac.sh "$VER" "$BLD" ""
    fi
fi

echo "== 一致性门禁"
python3 tools/check_version_parity.py --phase post
python3 tools/check_design_tokens.py
python3 tools/check_file_sizes.py
# 记一条历史：门禁靠它判断"构建号单调、版本不回退"。
./tools/version.sh log "$(git rev-parse --short HEAD 2>/dev/null || echo unknown)"
