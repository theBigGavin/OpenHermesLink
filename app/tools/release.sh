#!/usr/bin/env bash
# Build a release APK that installs *over* the previous one.
#
# Two things make an in-place upgrade work on Android, and both are checked here rather than
# remembered:
#   1. the signing certificate must be identical to the installed app's (Android refuses an
#      update signed by a different key — the only way out is uninstall, which loses settings);
#   2. versionCode must not go backwards.
# So the version is kept in one place (hermeslink.versionCode in local.properties), bumped on
# every build, and the APK is verified before it is announced.
#
#   app/tools/release.sh              # bump patch, build, verify
#   app/tools/release.sh 0.2.0        # set an explicit versionName (still bumps versionCode)
#
# Output: ~/hermeslink-release-<version>.apk plus its .sha256
set -euo pipefail

cd "$(dirname "$0")/.."
PROPS="local.properties"
export JAVA_HOME=${JAVA_HOME:-/usr/lib/jvm/java-17-openjdk-amd64}
export ANDROID_HOME=${ANDROID_HOME:-$HOME/android-sdk}
BT="$ANDROID_HOME/build-tools/37.0.0"
# GRADLE_OFFLINE=1 让 gradle 只吃本地缓存（本机到 maven 镜像不通，实测 rc=000）。
GRADLE_OFFLINE_FLAG=(); if [ -n "${GRADLE_OFFLINE:-}" ]; then GRADLE_OFFLINE_FLAG=(--offline); fi

prop() { grep -E "^$1=" "$PROPS" 2>/dev/null | cut -d= -f2- || true; }

# 版本号只有一处来源：仓库根的 VERSION / BUILD（见 tools/version.sh）。
# local.properties 里的值只作为下限参考，避免有人本地残留把号退回。
ROOT="$(cd .. && pwd)"   # 脚本已 cd 到 app/，仓库根就是上一级
NAME_FILE=$(cat "$ROOT/VERSION" 2>/dev/null || true)
CODE_FILE=$(cat "$ROOT/BUILD" 2>/dev/null || true)
CODE=${CODE_FILE:-$(prop hermeslink.versionCode)}
NAME=${NAME_FILE:-$(prop hermeslink.versionName)}
CODE=${CODE:-0}
# Never mint a versionCode that is not above every existing artefact: a stale local.properties
# produced 0.3.1 (212) after 0.4.1 (213) had already been built, and publishing that order is a
# silent downgrade. Take the max over the APKs on disk as the floor.
if [ -x "$BT/aapt2" ]; then
    for f in "$HOME"/hermeslink-release-[0-9]*.apk; do
        [ -f "$f" ] || continue
        # No `| head -1`: aapt2 writes a lot, the early consumer closes the pipe, and under
        # `pipefail` that turns into exit 141 — the whole script died silently before building
        # (measured twice: no artifact, no message, exit 141).
        info=$("$BT/aapt2" dump badging "$f" 2>/dev/null || true)
        c=$(printf '%s\n' "$info" | sed -n "s/.*versionCode='\([0-9]*\)'.*/\1/p")
        # if/fi, not `a && b`: under `set -e` a false last command kills the whole script (measured:
        # the guard silently exited before the build, leaving no artifact and no message).
        if [ -n "$c" ] && [ "$c" -gt "$CODE" ]; then CODE=$c; fi
    done
fi
NAME=${NAME:-0.0.0}
# 显式参数只允许覆盖产品版本；构建号永远来自 BUILD（两端共享，不能各写各的）。
[ $# -ge 1 ] && [ -n "${1:-}" ] && NAME="$1"
if [ -n "${CODE_FILE:-}" ] && [ "${CODE_FILE:-0}" -lt "$CODE" ]; then
  echo "!! BUILD(${CODE_FILE}) 低于既有 versionCode(${CODE})：先跑 tools/version.sh bump" >&2
  exit 1
fi

# --code N: use an explicit versionCode instead of the next one. Needed for channel pairs: the
# release build and its debug twin must carry the SAME code, because an app cannot request a
# downgrade (PackageInstaller.setRequestDowngrade is not in the public SDK), so a lower code is
# refused outright — the owner could not switch back without uninstalling.
FORCED_CODE=""
ARGS=()
while [[ $# -gt 0 ]]; do
    case "$1" in
        --code) FORCED_CODE="${2:-}"; shift 2 ;;
        *) ARGS+=("$1"); shift ;;
    esac
done
set -- "${ARGS[@]+"${ARGS[@]}"}"
# 统一规则后：BUILD 就是这次的构建号，不再 +1（+1 是"各自一套"时代的做法，
# 会让两端号段越走越远）。发了版之后由 tools/version.sh bump 统一加一。
if [[ -n "$FORCED_CODE" ]]; then
    CODE="$FORCED_CODE"
elif [ -n "$CODE_FILE" ]; then
    CODE="$CODE_FILE"
else
    CODE=$((CODE + 1))
fi
if [ "${1:-}" != "" ]; then
    NAME="$1"
elif [ -n "$NAME_FILE" ]; then
    NAME="$NAME_FILE"
else
    # 0.1.0 -> 0.1.1, 0.1.9 -> 0.1.10 (never wrap into a new minor on its own)
    NAME=$(printf '%s' "$NAME" | awk -F. '{printf "%s.%s.%d", $1, $2, $3 + 1}')
fi

# 发版前置：编译期证书 pin 必须等于现场叶子（见 tools/check_default_pin.py）；新鲜度**不由本脚本自己判**
# （见下）。都放在写 local.properties 之前：拒绝发版时不该留下任何副作用。
echo "== default pin =="
(cd "$ROOT" && python3 tools/check_default_pin.py) || {
    echo "!! 拒绝发版：DEFAULT_PIN 与服务端叶子证书不符。" >&2
    exit 1
}

# 发版新鲜度（M-917）：旧口径 tools/check_gate_freshness.py 判的是「本迭代必须有一次完整**全绿**设备
# 扫」，与 M-863 新口径冲突（M-863 起：冒烟集挡晋升、全量扫走夜间后台；全量扫的红只要**已登记处置**
# 即可，不必全绿）。所以本脚本：
#   · check_gate_freshness.py **只作参考读数** —— rc 只打印、不参与成败（不许拿它当闸，也不许用
#     `|| true` 静默吞，那样它看着像闸其实恒真，正是 M-863 要清的装饰门）；
#   · 真闸是治理仓 4/5 的**唯一真闸** ops/checks/full_sweep_accounted.sh（本迭代完整扫读数 + 逾期 +
#     红全部已登记处置）。它非 0（含 blocked）即拒绝发版；ALLOW_STALE_GATES 是已登记的放行口子
#     （coordinator-write-paths CWP-16），显式放行才留痕通过。位置在写 local.properties 之前。
echo "== gate freshness =="
ref_rc=0
REF_OUT="$(cd "$ROOT" && python3 tools/check_gate_freshness.py 2>&1)" || ref_rc=$?
printf '%s\n' "$REF_OUT" | tail -3
printf '   [参考读数·非门禁] 旧口径 check_gate_freshness.py rc=%s（真闸=ops/checks/full_sweep_accounted.sh）\n' "$ref_rc"

# 真闸定位与 HLOPS_BIN（本脚本尾部那个发版登记入口）同源：发版链跑在有治理仓的机器上；路径可用
# HERMESLINK_OPS_REPO 覆盖。治理仓不可达 = 无法核新鲜度（状态，不是门禁红），但 fail-closed：
# 要发版仍须显式 ALLOW_STALE_GATES 放行 —— 不该"没读数也放行"。
OPS_REPO="${HERMESLINK_OPS_REPO:-$HOME/hermes_space/hermeslink-infra}"
TRUE_GATE="$OPS_REPO/ops/checks/full_sweep_accounted.sh"
true_rc=0
if [ -f "$TRUE_GATE" ]; then
    TRUE_OUT="$(PRODUCT_REPO="$ROOT" bash "$TRUE_GATE" 2>&1)" || true_rc=$?
    printf '%s\n' "$TRUE_OUT" | tail -6
else
    # 治理仓不可达：无法核新鲜度（状态，不是门禁红）。rc=4 走下面的 fail-closed 放行口子。
    true_rc=4
    echo "   [状态] 找不到治理仓真闸：$TRUE_GATE（治理仓未就位？）—— 无法核本迭代完整扫读数" >&2
fi
if [ "$true_rc" -ne 0 ]; then
    if [ -n "${ALLOW_STALE_GATES:-}" ]; then
        echo "!! 已按 ALLOW_STALE_GATES=\"$ALLOW_STALE_GATES\" 放行（4/5 真闸 rc=$true_rc）—— 这一行会留在构建日志里" >&2
    else
        echo "!! 拒绝发版：4/5 真闸 full_sweep_accounted.sh 未过（rc=$true_rc）—— 本迭代缺完整扫读数 / 读数过期 / 有未登记的红。" >&2
        echo "!! 全量扫走夜间：bash $OPS_REPO/ops/nightly_sweep.sh；先看真闸读数再发，别重跑碰运气。" >&2
        exit 1
    fi
fi

python3 - "$PROPS" "$CODE" "$NAME" <<'PY'
import re, sys
path, code, name = sys.argv[1], sys.argv[2], sys.argv[3]
text = open(path).read()
def put(text, key, value):
    if re.search(rf'^{key}=.*$', text, re.M):
        return re.sub(rf'^{key}=.*$', f'{key}={value}', text, flags=re.M)
    return text + ('' if text.endswith('\n') else '\n') + f'{key}={value}\n'
text = put(text, 'hermeslink.versionCode', code)
text = put(text, 'hermeslink.versionName', name)
open(path, 'w').write(text)
PY

echo "== automated message gates =="
python3 tools/check_auto_message_gates.py . || {
    echo "!! an automated message sequence has no ceiling — refusing to build."
    echo "!! see AGENTS.md §1 铁律 12 and the header of tools/check_auto_message_gates.py"
    exit 1
}

# UI diagnostics build: same code, DebugHud enabled at compile time. Never published — the APK is
# named differently and publish.sh only knows the release artefact.
UI_DEBUG_FLAG=""
GRADLE_DEBUG=()
if [[ "${2:-}" == "--debug-ui" || "${1:-}" == "--debug-ui" ]]; then
    UI_DEBUG_FLAG="-debugui"
    GRADLE_DEBUG=(-PuiDebug=true)
    echo "!! UI DEBUG BUILD — do not ship this artefact"
fi

echo "== i18n =="
python3 tools/audit_state_keys.py . --strict || {
    echo "!! a state map is keyed by profile alone while its readers use (node, profile) — see tools/audit_state_keys.py"
    exit 1
}
python3 tools/check_interpolation.py . || {
    echo "!! a Kotlin template was written with a quoted-dollar escape — see tools/check_interpolation.py"
    exit 1
}
# 跨端词表：同一句界面文案在 Android 与 macOS 上必须一字不差（i18n/glossary.tsv 是真源）。
(cd .. && python3 tools/check_i18n_glossary.py) || {
    echo "!! 跨端文案与 i18n/glossary.tsv 不一致 —— 改文案或改词表，二者必须统一"
    exit 1
}

python3 tools/check_i18n.py . || {
    echo "!! a string has no Chinese translation — refusing to build."
    echo "!! add it to app/src/main/res/values-zh-rCN/strings.xml (tools/check_i18n.py lists the keys)"
    exit 1
}

# The security/defect scanner is part of the release path on purpose: a判据 that is not wired
# into what actually ships is a 文档门 (see the header of tools/audit_surfaces.py).
echo "== audit surfaces =="
# FileProvider 根目录门禁：写到哪个目录，XML 就得声明哪个（漏了 = 点安装就崩溃）。
python3 tools/check_provider_paths.py || {
    echo "!! FileProvider 声明与写入目录不一致 —— 见 app/src/main/res/xml/update_paths.xml"
    exit 1
}

# 间距字面量门禁：新增即失败（基线在 tools/spacing-baseline.json，收敛后 --update 下调）。
python3 tools/check_spacing_tokens.py || {
    echo "!! 有文件新增了间距字面量 —— 用 Ux.spaceXs/Sm/Md/Lg 或 heightIn(min = Ux.rowCompact)"
    exit 1
}

# 协议一致性门禁：三端（Kotlin/Swift/Python）对 protocol.json 的理解必须一致。
# 它防的是"某个端收不到/显示不全"这类只在单端出现的错 —— 契约改了一处、另外两端没跟上。
(cd .. && ./.venv/bin/python tools/check_protocol_parity.py) || {
    echo "!! 协议不一致 —— 改 protocol/protocol.json 后跑 tools/gen_protocol.py，或修 fixture"
    exit 1
}

python3 tools/audit_surfaces.py || {
    echo "!! a security/defect judgement did not pass — see the report above (tools/audit_surfaces.py)"
    exit 1
}

# 工作树必须干净：tag 标的是"产出现在这个 APK 的提交"，脏树上打 tag 会指到上一个提交，
# 事后按 tag 回查拿到的是不含这次改动的代码（2026-11-01 实测：v0.7.29+335 先指到 371499b，
# 与发布包差 15 个文件）。要发就先把改动提交；确实要临时出包请显式 ALLOW_DIRTY_RELEASE=1。
if [ -z "${ALLOW_DIRTY_RELEASE:-}" ] && [ -n "$(git -C "$ROOT" status --porcelain 2>/dev/null)" ]; then
    echo "!! 工作树有未提交改动，拒绝发版（tag 会指错提交）：" >&2
    git -C "$ROOT" status --porcelain | head -10 >&2
    echo "   先 commit，或用 ALLOW_DIRTY_RELEASE=1 明确放行（那一版不会有正确的 tag）" >&2
    exit 6
fi

# 契约的类型化解析也进发版门禁：`ProtocolFixtureTest` 与 `MessageFrameLiveShapeTest` 是"字段齐全却
# 整条回退"这类漂移唯一能提前红的地方 —— 2026-11-03 的实例是空文本被当成缺字段，线上每条纯媒体消息
# 都走逐键回退，而当时所有静态门禁全绿（drift 只在设备 logcat 里看得见）。38 秒，值得。
echo "== unit: shared (protocol / wire / markdown) =="
./gradlew :shared:test --console=plain --no-daemon -Dorg.gradle.jvmargs=-Xmx1200m "${GRADLE_OFFLINE_FLAG[@]}" -q || {
    echo "!! :shared:test 红 —— 契约或 wire 层有回归，先修再发版" >&2
    exit 7
}

echo "== building $NAME (versionCode $CODE) =="
# `--no-daemon`: the emulator used by the device gates holds ~3 GB, and a resident Gradle daemon
# gets OOM-killed mid-build ("daemon disappeared" — it reads as a compile error but nothing is
# wrong with the code). One JVM per build, capped, is what makes a release build reproducible on
# this box while the emulator is up.
./gradlew assembleRelease --console=plain --no-daemon \
    -Dorg.gradle.jvmargs=-Xmx1200m \
    -PversionCode="$CODE" -PversionName="$NAME" "${GRADLE_DEBUG[@]}" "${GRADLE_OFFLINE_FLAG[@]}" -q

APK="app/build/outputs/apk/release/app-release.apk"
OUT="$HOME/hermeslink-release$UI_DEBUG_FLAG-$NAME.apk"

"$BT/apksigner" verify --print-certs "$APK" >/tmp/hl-sign.txt 2>&1 || {
    echo "!! APK is not signed — an unsigned build cannot be installed over the old one"; exit 1; }
# No early exit inside a pipeline anywhere in this script: whoever exits first (grep -m1, awk
# `exit`, head) closes the pipe, the producer dies of SIGPIPE and `set -o pipefail` turns a
# successful build into exit 141. Capture the tool's full output, then filter it to the end.
CERTS=$("$BT/apksigner" verify --print-certs "$APK")
SIGNED_SHA=$(printf '%s\n' "$CERTS" | awk '/SHA-256 digest/{v=$NF} END{print v}')

echo "== signature =="
echo "sha-256: $SIGNED_SHA"
echo "install over the previous build requires this to match the app already on the phone"

cp "$APK" "$OUT"
( cd "$(dirname "$OUT")" && sha256sum "$(basename "$OUT")" > "$OUT.sha256" )

BADGING=$("$BT/aapt2" dump badging "$APK")
printf '%s\n' "$BADGING" | awk '/^package:/{if (!seen) {print "== " $0; seen=1}}' 
echo "== output =="
ls -la "$OUT" | awk '{printf "file: %s\nbytes: %s\n", $9, $5}'
cat "$OUT.sha256"

# 每次发布打一个 annotated tag：`v<版本>+<构建号>`。
# 为什么必须有：出问题时第一个要回答的是"这台 client / 这个包是哪次提交产生的"，
# 只靠 VERSION/BUILD 两个文件回答不了（它们会被下一次 bump 覆盖）。tag 只标记本次产出的提交，
# 已存在就跳过（重跑 release.sh 不该失败）。
TAG="v${NAME}+${CODE}"
if git -C "$ROOT" rev-parse -q --verify "refs/tags/$TAG" >/dev/null 2>&1; then
    echo "== tag == $TAG (already exists)"
elif git -C "$ROOT" tag -a "$TAG" -m "release ${NAME} (${CODE})" >/dev/null 2>&1; then
    echo "== tag == $TAG (created)"
else
    echo "!! tag $TAG not created (not a git repo?)"
fi

# 发版登记（2026-11-05）：**发出去不等于交付**。打包成功后在账上开一条 release，
# 把这次包含的 story 标成 awaiting_acceptance；owner 验收后才由 `ship --accept / --reject`
# 决定"放行"还是"退回 in_progress"。没有这一步，用户实测不符预期只能停在聊天里，账上永远是绿的。
# 登记失败不拦打包（包已经出来了），但必须喊出来——静默未登记等于发了一次没账的版。
HLOPS_BIN="$HOME/hermes_space/hermeslink-infra/ops/hlops"
if [ -x "$HLOPS_BIN" ]; then
    SHIP_STORIES="${SHIP_STORIES:-}"
    if [ -z "$SHIP_STORIES" ]; then
        SHIP_STORIES=$("$HLOPS_BIN" status --json 2>/dev/null | python3 -c '
import json, sys
try:
    d = json.load(sys.stdin)
except Exception:
    sys.exit(0)
print(" ".join(s["id"] for s in d.get("stories", []) if s.get("status") == "done"))
' 2>/dev/null)
    fi
    if [ -n "$SHIP_STORIES" ]; then
        ship_out=$("$HLOPS_BIN" ship --version "$NAME" --build "$CODE" --stories $SHIP_STORIES 2>&1)
        case "$ship_out" in
            *'"ok": true'*) echo "== 已登记待验收：$SHIP_STORIES" ;;
            *)  echo "!! 发版未登记（hlopd 不可用？）：$ship_out"
                echo "   手动补：$HLOPS_BIN ship --version $NAME --build $CODE --stories $SHIP_STORIES" ;;
        esac
    else
        echo "!! 账上没有 status=done 的 story，本次发版未登记（用 SHIP_STORIES='T-5 T-6' 指定）"
    fi
else
    echo "!! 找不到 $HLOPS_BIN，发版未登记"
fi
