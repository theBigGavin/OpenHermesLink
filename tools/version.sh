#!/usr/bin/env bash
# 版本号的唯一来源：仓库根目录的 VERSION（产品版本）与 BUILD（构建号）。
#
# 为什么要有这个：Android 用 0.4.x + versionCode 270，Mac 用 0.30.x + build 64 —— 同一个产品
# 两套编号，发布记录里"哪个更新"说不清，两端也无法对账。规则改成一套：
#
#   产品版本 VERSION：两端共享，语义化（0.5.0）
#   构建号   BUILD  ：两端共享，单调递增，一次发布只加一
#   平台差异只在打包方式（APK / dmg），不在数字上
#
# Android 的 versionCode 必须单调递增（否则系统拒绝覆盖安装），所以 BUILD 从 Android 的
# 既有 versionCode 继续往下走，Mac 的 CFBundleVersion 跟着同一串数字。
#
# 发布记录（`log`）：写 VERSION-LOG.tsv 后**提交**并让 `v<版本>+<构建号>` tag 指向它，
# 这样发版收尾不留脏树、tag 也不会与记录之间留空洞（M-480）。
#
# 同一 `(VERSION, BUILD)` 只许一行：已存在就**就地更新**（时间/sha/备注），不追加重复行。
# 回填历史或重跑 `log` 同一个 build 会写出两行同号，版本门禁的「构建号严格递增」判据随即
# 看到同号 →「构建号未递增」，把下一次发版窗口挡死（M-481）。
set -euo pipefail
cd "$(dirname "$0")/.."

# 插件版本串 = `<plugin.yaml 的 version>+<adapter 代码哈希>`（plugin/hermeslink/version.py）。
# 若 plugin.yaml 的 version 不跟产品 VERSION 走，客户端永远读到旧号（M-448：建仓起恒 0.7.0）。
# 抬版本这一步顺带把它写成 VERSION 的值，省得人记；文件不存在（如非插件仓）则跳过。
sync_plugin_version() {
  yaml="plugin/hermeslink/plugin.yaml"
  [ -f "$yaml" ] || return 0
  sed -i -E "s|^version:.*|version: $(cat VERSION)|" "$yaml"
}

cmd="${1:-get}"
case "$cmd" in
  get)
    printf 'version=%s build=%s\n' "$(cat VERSION)" "$(cat BUILD)"
    ;;
  bump)
    # 默认只加构建号（同一批次里再出一个包）；带参数则同时推进产品版本：
    #   bump           → 同批次再发一包（修 bug、补一个页面，不改变批次语义）
    #   bump patch     → 开新批次：修 bug / 加固
    #   bump minor     → 开新批次：有新能力（Android/Mac 任意一端）
    #   bump major     → 只有协议不兼容才用
    n=$(cat BUILD); n=$((n + 1)); printf '%s\n' "$n" > BUILD
    kind="${2:-}"
    v=$(cat VERSION)
    major=${v%%.*}; rest=${v#*.}; minor=${rest%%.*}; patch=${rest#*.}
    case "$kind" in
      patch) patch=$((patch + 1)) ;;                       # 0.5.0 → 0.5.1
      minor) minor=$((minor + 1)); patch=0 ;;              # 0.5.1 → 0.6.0
      major) major=$((major + 1)); minor=0; patch=0 ;;     # 0.6.4 → 1.0.0
      "") : ;;                                            # 版本不变
      # 0.x 阶段：补齐已有功能用 patch；minor 只给协议/产品形态变化。
      *) echo "usage: tools/version.sh bump [patch|minor|major]" >&2; exit 2 ;;
    esac
    printf '%s.%s.%s\n' "$major" "$minor" "$patch" > VERSION
    sync_plugin_version
    printf 'version=%s build=%s\n' "$(cat VERSION)" "$n"
    ;;
  log)
    # 记一条发布历史（供门禁判断"构建号单调、版本不回退"）。字段：版本 构建号 时间 sha [备注]
    #
    # 记完必须**提交**（并让 tag 覆盖这条记录）：只 append 不 commit 会把工作树留脏，
    # 下一次并主仓/发版被自己的脏树检查挡住（app/tools/release.sh 见未提交改动即 exit 6）；
    # tag 也会停在记录之前 —— checkout tag 拿不到这一行，事后回查发布记录是空的（M-480）。
    # 非 git 树（门禁的合成树）里照写、提交跳过，绝不因此判红。
    #
    # 同一 (VERSION, BUILD) 只许一行（M-481）：已经记过就**就地更新**（时间/sha，保留人写的
    # 备注），不再 append —— 回填历史或重跑 log 同一 build 写出两行同号，门禁的「构建号严格
    # 递增」会判「构建号未递增」，挡住下一次发版窗口。同键的重复行一并收敛成一行。
    sha="${2:-unknown}"
    ver="$(cat VERSION)"
    bld="$(cat BUILD)"
    ts="$(date -Iseconds)"
    [ -f VERSION-LOG.tsv ] || : > VERSION-LOG.tsv
    # 第一处同键行原地改（$3/$4 更新、$5 备注保留），其后的同键重复行删掉；没有则 append。
    awk -F'\t' -v OFS='\t' -v v="$ver" -v b="$bld" -v ts="$ts" -v s="$sha" '
        $1==v && $2==b { if (!seen) { $3=ts; $4=s; print; seen=1 } ; next }
        { print }
        END { if (!seen) print v, b, ts, s }
    ' VERSION-LOG.tsv > VERSION-LOG.tsv.tmp && mv VERSION-LOG.tsv.tmp VERSION-LOG.tsv
    awk -F'\t' -v v="$ver" -v b="$bld" '$1==v && $2==b { print; exit }' VERSION-LOG.tsv
    if git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
        # 只收版本账本相关文件：VERSION/BUILD 可能是本轮 bump 留下的，一并入账（已提交则是空操作）。
        git add VERSION-LOG.tsv
        for f in VERSION BUILD; do
            if git ls-files --error-unmatch "$f" >/dev/null 2>&1; then
                git add -- "$f"
            fi
        done
        # 提交失败时抓 git 的原样输出（含 pre-commit/commit-msg 钩子）—— 不要在失败时"猜"原因。
        # 实测（release-20261215-0145.log）：链经 systemd 起、无 lane attempt ⇒ 产品仓
        # pre-commit 的 R6b 拒提交（日志明写「没有活着的 lane attempt」），旧信息却断言
        # 「检查 git 身份/权限」，把人引去查一个不存在的配置；同类误诊 12-12/12-13 各来一次
        # （M-1046）。失败不拦发版收尾（包已出），但打的必须是**读数**不是假设。
        if git diff --cached --quiet; then
            echo "== 版本账本已是提交态，无需提交"
        elif commit_out="$(git commit -m "release: 记录 ${ver} (build ${bld})" 2>&1)"; then
            echo "== 已提交发布记录：$(git rev-parse --short HEAD)"
        else
            printf '%s\n' "$commit_out" >&2
            echo "!! 发布记录提交失败：工作树仍脏（下次发版会被脏树检查挡）—— 见上方 git/钩子的原样输出（常见：提交护栏拒绝，如 R6b 无活 lane attempt；非 git 身份/权限）" >&2
        fi
        # tag 与记录之间不留空洞：让 tag 指向含这条记录的提交。release.sh 先打的 tag 停在
        # 记录之前的提交上，这里原地上移；mac-only 发版没有 tag，则补一个。
        tag="v${ver}+${bld}"
        if git rev-parse -q --verify "refs/tags/$tag" >/dev/null 2>&1; then
            git tag -f -a "$tag" -m "release ${ver} (${bld})" >/dev/null 2>&1 &&
                echo "== tag == $tag（已上移到记录提交）" || echo "!! tag $tag 上移失败（继续，不拦）"
        else
            git tag -a "$tag" -m "release ${ver} (${bld})" >/dev/null 2>&1 &&
                echo "== tag == $tag (created)" || echo "!! tag $tag 未创建（继续，不拦）"
        fi
    fi
    ;;
  set)
    [ $# -ge 2 ] || { echo "usage: tools/version.sh set <x.y.z>" >&2; exit 2; }
    printf '%s\n' "$2" > VERSION
    sync_plugin_version
    printf 'version=%s build=%s\n' "$(cat VERSION)" "$(cat BUILD)"
    ;;
  *)
    echo "usage: tools/version.sh [get|bump [patch|minor|major]|set <x.y.z>|log <sha>]" >&2; exit 2
    ;;
esac
