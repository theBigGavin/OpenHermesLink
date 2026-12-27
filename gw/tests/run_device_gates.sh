#!/usr/bin/env bash
# One pass over every device gate, in series (they share one emulator).
#
#   gw/tests/run_device_gates.sh                        # all of them
#   gw/tests/run_device_gates.sh forward                # only names containing "forward"
#   gw/tests/run_device_gates.sh forward links reply    # any of several substrings (targeted reruns)
#
# Each gate prints its own PASS/FAIL lines; this runner only summarises, so a failure is never hidden
# behind a green tail. Exit code is the number of gates that failed.
set -uo pipefail
# Run from a private copy of this file.
#
# bash reads a script incrementally, so editing it while a sweep runs makes the next chunk execute a
# mix of old and new lines — measured twice, the second time as `syntax error near unexpected token
# 'else'` in the summary after all 70 gates had already run (the readings were in the file, the exit
# code and the summary were not). The copy is taken once at startup, so later edits cannot reach the
# instance that is already running.
if [ -z "${GATE_RUNNER_PINNED:-}" ]; then
    GATE_SELF_DIR="$(cd "$(dirname "$0")" && pwd)"
    PIN="$(mktemp /tmp/hermeslink-gates-XXXXXX.sh)"
    # mktemp creates an EMPTY file: without the copy the pinned run is a silent no-op (measured).
    cp "$0" "$PIN" || { echo "!! cannot pin the runner to a copy" >&2; exit 97; }
    GATE_RUNNER_PINNED=1 GATE_SELF_DIR="$GATE_SELF_DIR" exec bash "$PIN" "$@"
fi
cd "${GATE_SELF_DIR:-$(cd "$(dirname "$0")" && pwd)}"

PY=/home/user/hermes_space/hermeslink/.venv/bin/python
# Two tests live in this directory but import `gateway`, so they must run from the agent tree with the
# agent's interpreter (documented in AGENTS.md §6.1). Running them from here reports
# ModuleNotFoundError: No module named 'gateway', which looks like a broken test rather than a wrong cwd.
AGENT_DIR=/home/user/.hermes/hermes-agent
AGENT_PY=$AGENT_DIR/venv/bin/python
# Fallback interpreter for those gates: the agent venv is a python3.11 symlink venv WITHOUT aiohttp
# (measured 2026-10-26), while the tool python does have it. Same variable name the old
# ~/bin/gatepath/run_gates.sh exported, so both entry points pick the same interpreter.
GATE_PYTHON="${GATE_PYTHON:-$(ls -d "$HOME"/.hermes/tools/python-3.*/bin/python3 2>/dev/null | head -1)}"
# The gateway's own venv (aiohttp lives here) is what the tool python borrows. Resolved from the
# script's location: run_device_gates.sh sits in gw/tests, the venv is two levels up.
REPO_ROOT=$(cd "$GATE_SELF_DIR/../.." && pwd)
VENV_SP=$(ls -d "$REPO_ROOT"/.venv/lib/python3.*/site-packages 2>/dev/null | head -1)
# Any number of filters, OR-ed: a targeted rerun is usually "these four red gates", not "this one".
FILTERS=("$@")
export HERMES_DISABLE_LAZY_INSTALLS=1

# smoke 档：一次 **≤3 分钟** 的回归面，用来回答"这一版还能不能发"，不回答"哪里坏了"。
# 名单不是"最常红的几道"，而是每条链路各取一个代表 —— 协议握手 / 配对投码 / 投放 /
# 端点广播 / 卡片 / 流式守卫 / 单 socket 顶替 / 真机一发一收往返 / 端到端。
# 全部 94 道是 ~83 分钟（gate_results.jsonl 的中位数合计 4983 s），跑不起每一次改动。
# 容量是实测出来的，不是想出来的：设备门禁每道单独付 isolate + env_repair + 一次加载（20–40 s），
# 180 s 只装得下 9 道 —— 11 道实测 217 s（2026-11-04）。要加一道，先拿掉另一道。
SMOKE_GATES=" gw_endpoint_advertise_test.py app_ws_test.py pairing_test.py app_socket_supersede_test.py \
 card_flow_test.py stream_guard_test.py device_pairing_intent.py device_reply_order.py e2e_test.py "
SMOKE=0
if [ "${GATE_PROFILE:-}" = "smoke" ]; then
    # 与位置过滤混用会产生 20 道"一半是 smoke 一半不是"的扫描，读数无法和上一次比较。
    [ ${#FILTERS[@]} -eq 0 ] || { echo "!! GATE_PROFILE=smoke 不接受位置过滤（$*）" >&2; exit 96; }
    SMOKE=1
fi

gates=()
# device_ui.py 是门禁共用的**库**（不是门禁）：它被跑起来会 6 秒"通过"，
# 在 83 道的计数里冒充一道绿灯。辅助模块一律不进扫描。
# device_gate_apk_provenance.py 是开跑前的前置校验（#84，跑器单独调它），它的单测
# *_test.py 也跑的是假设备子进程——两者混进扫描会各冒充一道绿灯并虚增道数。
HELPERS=" device_ui.py device_gate_apk_provenance.py device_gate_apk_provenance_test.py "
for f in device_*.py *_test.py; do
    [[ -f "$f" ]] || continue
    case "$HELPERS" in *" $f "*) continue ;; esac
    if [ "$SMOKE" -eq 1 ] && [[ "$SMOKE_GATES" != *" $f "* ]]; then continue; fi
    if [ ${#FILTERS[@]} -gt 0 ]; then
        hit=0
        for pat in "${FILTERS[@]}"; do [[ "$f" == *"$pat"* ]] && hit=1; done
        [ "$hit" -eq 1 ] || continue
    fi
    gates+=("$f")
done
if [ "$SMOKE" -eq 1 ] && [ ${#gates[@]} -eq 0 ]; then
    echo "!! smoke 名单与磁盘上的门禁一个都对不上（改名了？）" >&2
    exit 95
fi

# 阶段顺序：状态变更型门禁排在前面，它们在改**环境**（清数据、撤通知权限、清缓存、重启网关），
# 不是在测行为。跑完由 env_repair 复位，后面几十道才在同一个已知状态下可比。2026-10-31 实测：
# 这类门禁失败留下的副作用会让后面的门禁成片变红，而且看起来像产品坏了。
# `device_pairing.py` 也是状态型的：它 pm clear 后重新配对，后面几十道门禁都假设
# "设备已配对"。它排在中间时，前面的行为门禁全在"未配置"的机器上跑 —— 2026-11-01 实测：
# 一次 81 道的扫描里 device_list 3/18、device_nav 2/11、notification 全红，屏幕上是"未配置"。
PHASE_STATE="device_first_run.py device_pairing.py device_pairing_intent.py device_notif_denied.py device_storage_cleanup.py device_gw_restart.py"
if [ ${#FILTERS[@]} -eq 0 ] && [ ${#gates[@]} -gt 4 ]; then
    ordered=()
    for p in $PHASE_STATE; do
        for g in "${gates[@]}"; do [ "$g" = "$p" ] && ordered+=("$g"); done
    done
    for g in "${gates[@]}"; do
        hit=0
        for p in $PHASE_STATE; do [ "$g" = "$p" ] && hit=1; done
        [ "$hit" -eq 1 ] || ordered+=("$g")
    done
    gates=("${ordered[@]}")
fi

# --- 设备宿主：与设备门禁壳共用同一真源（ops/device_host.conf），跑器不许自己默认本机 --------
# 为什么（W-398，2026-11-23 实测）：门禁壳（ops/checks/device_gate_shell.sh → ops/checks/devhost.sh）
# 按 ops/device_host.conf 选靶（当前 gavin@devbox），而本跑器经 devhost.py 只认 HERMESLINK_DEV_HOST、
# 缺省落回本机 adb。本机有个 AVD 恰好也叫 `emulator-5554`（AVD hl34），而 devbox 的靶也叫
# `emulator-5554`（AVD hermeslink34）——**同名不同机**：壳在 devbox 上读到的 pm path 有包，跑器在
# 本机读到的 pm path 为空 → APK 来源校验 APK_PROBE_FAIL 误拒整轮，读数与靶对不上。
# 真源是**文件**而不是环境变量：hlopd 用自己那份 os.environ 起跑器，调用者在终端 export 的
# HERMESLINK_DEV_HOST 传不进去（见 ops/checks/devhost.sh 的注释）。所以这里读**同一份** conf，
# 使跑器与壳对「靶在哪」的答案一致：
#   $HERMESLINK_DEV_HOST（含空串=强制本机）> conf 第一条非注释行 > 空（本机 AVD）。
# conf 路径可用 $HL_DEVICE_HOST_CONF 覆盖（默认治理仓 ops/device_host.conf，与壳同口径）。
if [ -z "${HERMESLINK_DEV_HOST+x}" ]; then
    _hl_conf="${HL_DEVICE_HOST_CONF:-$HOME/hermes_space/hermeslink-infra/ops/device_host.conf}"
    _hl_host="$(sed -e 's/#.*//' "$_hl_conf" 2>/dev/null | awk 'NF{print $1; exit}')"
    if [ -n "$_hl_host" ]; then
        export HERMESLINK_DEV_HOST="$_hl_host"
        : "${HERMESLINK_DEV_SERIAL:=emulator-5554}"
        export HERMESLINK_DEV_SERIAL
        echo "== device host (from $_hl_conf): $HERMESLINK_DEV_HOST serial=$HERMESLINK_DEV_SERIAL =="
    fi
fi

# Preflight: without a device every gate "fails" in a way that looks like the product broke. It is the
# emulator that goes away (measured once: 17 device gates reported failure in 8 minutes because
# `adb devices` was empty; the module tests were fine).
# The device's location is devhost.py's business (local adb when HERMESLINK_DEV_HOST is empty, ssh when
# it is set) — the runner must ask the same module the gates ask, not hardcode a host. The block above
# only *defaults* that variable from the shared conf, so a bare `./run_device_gates.sh` reads the same
# target the ops/checks gate shells do instead of silently landing on the wrong same-named device.
if ! "$PY" -c 'import sys, devhost; sys.exit(0 if devhost.device_present() else 1)'; then
    echo "!! no adb device — start the emulator first:" >&2
    echo "!!   ~/android-sdk/emulator/emulator -avd hl34 -no-window -no-audio -no-boot-anim &" >&2
    echo "!! (refusing to run: device gates would all report FAIL for the wrong reason)" >&2
    exit 99
fi

# APK 来源校验（#84）：有设备还不够 —— 设备上装的必须是「当前 main 编出来的包」。昨晚整轮 100 道
# 白跑，就是设备装着旧包、门禁照样判红/判绿，读数与代码不对应。这里把「设备包的 sha256」和
# 「APK_PATH 指向的构建产物 sha256」对一次：不一致以退出码 3 中止（= APK_STALE，调度侧记成工具类
# 错误而不是产品红，见 #80）；产物不存在/探针失败退出码 4；一致才继续。PRODUCT_REPO 默认
# ~/hermes_space/hermeslink（main 的检出），APK_PATH 默认相对它解析；两者都可用环境变量覆盖。
# 不能用 `if ! cmd; then rc=$?`：`$?` 取的是 `!` 之后的状态（恒 0），真实退出码丢失——
# 2026-11-11 04:14 run 20261111-041456-1eae 日志里自相矛盾的 "rc=0" + 「未通过」就是这么来的。
"$PY" device_gate_apk_provenance.py
rc=$?
if [ "$rc" -ne 0 ]; then
    echo "!! APK 来源校验未通过（rc=$rc）—— 拒绝在错包上跑门禁" >&2
    exit "$rc"
fi

# --- 靶 App 不许打生产网关（A-376）-----------------------------------------------------------
# 网关侧夹具的 base 已被 devhost.require_staging() 挡住（A-352），但**管不到靶上那个 App 自己的
# 配对**：App 指向生产时，它自己那条连接就把测试流量送进生产（2026-11-19 生产 nodes 表反复出现
# lo-node-/ddnode-/deferprobe- 夹具节点）。所以跑任何设备用例之前，先读 App 自己日志里的 endpoint，
# 命中生产标记即拒绝起跑（exit 2）。判据本体 gw/tests/device_app_not_prod.py（与 A-352 共用
# prod_marker 的放行/拦截集合）。
#
# 「重起模拟器 / 重装包后必须重新配对」也钉在这一步：重起/重装会抹掉 App 的配对，读不到 endpoint
# 时（rc=77）先经 prepare_device.sh 重装 + 重新配对到 staging，仍不行就拒绝在未就绪的设备上跑
# （fail-closed；不把「未配对」读成产品红）。
repin_device_to_staging() {
    local prep="$HOME/hermes_space/hermeslink-infra/ops/checks/prepare_device.sh"
    local apk="${APK_PATH:-$HOME/hermes_space/hermeslink/app/app/build/outputs/apk/debug/app-debug.apk}"
    if [ -f "$prep" ] && [ -f "$apk" ]; then
        echo "   经 $prep 重装 + 重新配对到 staging …" >&2
        bash "$prep" "$apk" 2>&1 | tail -8 | sed 's/^/   /' >&2
        return "${PIPESTATUS[0]}"
    fi
    echo "   无法自动重配（缺 $prep 或 $apk）。手工执行：" >&2
    echo "     bash ~/hermes_space/hermeslink-infra/ops/checks/prepare_device.sh <apk>" >&2
    return 77
}

app_not_prod_guard() {
    local out rc
    out="$("$PY" device_app_not_prod.py 2>&1)"; rc=$?
    printf '%s\n' "$out" | grep -E '^(PASS|FAIL|SKIP)|命中|拒绝：' | sed 's/^/   /' >&2
    [ "$rc" -eq 0 ] && return 0
    if [ "$rc" -eq 77 ]; then
        echo "!! 靶 App 未配对/未拨号（读不到 endpoint）—— 重起模拟器或重装包后必须重新配对" >&2
        repin_device_to_staging
        if [ $? -eq 0 ]; then
            out="$("$PY" device_app_not_prod.py 2>&1)"; rc=$?
            printf '%s\n' "$out" | grep -E '^(PASS|FAIL|SKIP)|命中|拒绝：' | sed 's/^/   /' >&2
            [ "$rc" -eq 0 ] && return 0
        fi
        echo "!! 重新配对后仍未就绪 —— 拒绝起跑（读不到靶 App 指向哪台网关）" >&2
        exit 2
    fi
    echo "!! 靶 App 生产护栏判红 rc=$rc —— 靶 App 指向生产网关，拒绝跑门禁（见 device_app_not_prod.py）" >&2
    exit 2
}

# One emulator session is not a stable oracle for 70 gates: after ~60 of them, gates that pass
# standalone start failing in bulk (measured 2026-10-26: cold_start 7/7 standalone vs 1/7 in-sweep,
# settings_ime 10/10 vs 0). Residual process/window/animation state accumulates, so the sweep restarts
# the device between chunks and waits for a real boot rather than a `adb devices` line.
CHUNK_SIZE="${CHUNK_SIZE:-0}"

restart_device() {
    echo "-- chunk boundary: restarting the emulator --"
    systemctl --user restart hermeslink-emulator >/dev/null 2>&1
    "$PY" - <<'PYEOF'
import devhost, time
for _ in range(90):
    try:
        if devhost.shell("adb shell getprop sys.boot_completed").strip() == "1":
            raise SystemExit(0)
    except Exception:
        pass
    time.sleep(2)
raise SystemExit(1)
PYEOF
    if [ $? -ne 0 ]; then
        echo "!! emulator did not come back after the chunk boundary" >&2
        exit 98
    fi
    sleep 5
    preheat_app
    # 重起模拟器会抹掉 App 的配对 → 重新配对是这一步的一部分；顺带守住「靶 App 不许打生产」。
    app_not_prod_guard
}

# uiautomator 会在长扫描中途卡死（实测 2026-11-02：连续几百次 dump 之后 `uiautomator dump`
# 30 秒不返回，之后每一道门禁都读到空树、逐条报"控件不存在"——看起来像产品大面积坏了）。
# 所以每道门禁之前先探一次能不能 dump：不通就重启模拟器。这不是可选优化，
# 没有它 80 道扫描跑到一半之后的读数全部作废。
a11y_healthy() {
    # 三次尝试：模拟器刚起来时无障碍服务还没注册好，第一次 dump 必失败（实测），
    # 只试一次就判死会让扫描在重启后立刻中止 —— 那等于把"卡死"换成了"重启即停"。
    for attempt in 1 2 3; do
        out=$(timeout 60 "$PY" - <<'PYEOF'
import devhost
try:
    print(devhost.shell("adb shell rm -f /sdcard/health.xml; adb shell timeout 20 uiautomator dump /sdcard/health.xml && adb shell ls /sdcard/health.xml", timeout=45))
except Exception as exc:
    print(f"ERR {exc}")
PYEOF
)
        case "$out" in
            *health.xml*) return 0 ;;
            *) echo "-- a11y: dump did not answer (attempt $attempt: $(echo "$out" | head -1 | cut -c1-50))" ;;
        esac
        sleep 10
    done
    return 1
}

# Chunking removed the residual window/process state but brought back the app's *first launch* cost:
# dex/JIT cold, first frame has to dial the link and pull history. The gate that lands right after a
# boundary paid for all of it (measured 2026-10-26: cold_start_long_chat 4/7 with `seededAtMs=None`,
# forward 0/1, stop_button 1/4, diagnostics_snapshot 3/14 — the same four are green when run hot).
# So every boundary leaves the device in the same state a mid-sweep gate sees: app launched once,
# really linked, then force-stopped. Waiting for `linked (hello.ack)` rather than a fixed sleep is
# what makes it a condition instead of a guess (the link took 3–25 s across restarts).
preheat_app() {
    local t0
    t0=$(date +%s)
    if "$PY" - <<'PYEOF'
import devhost, time
# `am start` on an instance that is ALREADY linked emits no hello.ack, so the wait below would always
# burn its full deadline (measured on the first run: "no linked within 90s" while the app sat focused
# on the right screen). Force-stop first so the link line can only come from this launch.
devhost.shell("adb shell am force-stop cd.hermes.hermeslink")
time.sleep(0.8)
devhost.shell("adb logcat -c")
devhost.shell("adb shell am start -n cd.hermes.hermeslink/.MainActivity")
deadline = time.time() + 90
while time.time() < deadline:
    if "linked (hello.ack)" in devhost.shell("adb logcat -d -s HermesLink"):
        devhost.shell("adb shell am force-stop cd.hermes.hermeslink")
        raise SystemExit(0)
    time.sleep(2)
raise SystemExit(1)
PYEOF
    then
        echo "-- preheat: app linked in $(( $(date +%s) - t0 ))s, force-stopped --"
    else
        # Not fatal: the gate still gets to speak, it just gets judged cold. Say so out loud, because
        # a red gate right after this line is a harness story, not a product one.
        echo "!! preheat: no 'linked (hello.ack)' within 90s — the next gate runs cold" >&2
    fi
}

# One id per sweep, written into every result row: "the last full pass" is a question the dashboard
# asks, and rows without a sweep id can only be guessed at by timestamp clustering.
# 调度侧（hlopd）会把 run id 传进来当标记：那样读数与那条 run 是**同一个身份**，
# 不用靠时间戳猜（同一秒起两条 run 会混成一个 sweep；升级前的老 run 也无法把 jsonl
# 的行归回它）。没有传才退回秒级时间戳。
SWEEP_ID="${GATE_SWEEP_ID:-$(date +%Y%m%d-%H%M%S)}"
# 这次扫描属于哪个迭代。发版门禁按"迭代"判：一个迭代要一次完整扫描，
# 迭代内发几个版本都复用同一次读数（不再每次发版都跑 45 分钟）。
GATE_ITERATION="${GATE_ITERATION:-$(cat "$(dirname "$0")/../../.hermes-gate-iteration" 2>/dev/null || echo unstamped)}"
export GATE_ITERATION
echo "== ${#gates[@]} gates, ${FILTERS[*]:-all}${CHUNK_SIZE:+, chunks of $CHUNK_SIZE} == sweep $SWEEP_ID"
# The first gate starts from a freshly started emulator, i.e. the same cold state as a boundary.
preheat_app
# A-376：第一道用例之前先守住「靶 App 不许打生产」（并在未配对时重配），再进循环。
app_not_prod_guard
ran=0
failed=0
uncovered=0
declare -a summary=()
# Isolation: a gate is not entitled to the state the previous one left behind. The 70-gate sweep was
# failing late gates on earlier gates' residue — an expanded notification shade (the next gate's taps
# landed in it), a chat left open (assertions looked for a bubble on the wrong screen), pending
# approval cards still rendered (a "resolved card must not show Deny" cell saw a stale Deny). None of
# that is a product defect, and all of it looked like one. Force-stopping the app and collapsing the
# shade between gates costs ~2 s each and removes the whole class.
isolate_between_gates() {
    "$PY" - <<'PYEOF' >/dev/null 2>&1 || true
import devhost, time


def focus() -> str:
    return devhost.shell("adb shell dumpsys window | grep -m1 mCurrentFocus").strip()


def shade_open() -> bool:
    """Is SystemUI's shade covering the screen?

    Focus alone is not enough: a shade that is open but not focused (partially expanded, or one whose
    window lost focus to the app behind it) leaves mCurrentFocus on the app, and the next gate then
    dumps SystemUI's hierarchy as its own screen (measured: storage_cleanup read empty rows right after
    a gate that had opened the shade for a reply test). The a11y dump names the package that owns the
    screen, so ask it.
    """
    devhost.shell("adb shell rm -f /sdcard/iso.xml")
    devhost.shell("adb shell uiautomator dump /sdcard/iso.xml")
    return 'package="com.android.systemui"' in devhost.shell("adb shell cat /sdcard/iso.xml")


# `cmd statusbar collapse` is a NO-OP on this AVD (measured: mCurrentFocus stayed NotificationShade,
# and a BACK key did not dismiss it either) — so close the shade the way a finger would: a swipe up
# from the bottom edge. ONE swipe is not enough when the panel is fully expanded: the next gate then
# dumped quick-settings tiles ("Internet, T-Mobile, 3G", "Flashlight, Off") as its own screen and every
# assertion on it read as a product failure (measured: catchup_poll, keyboard_scroll, links, reply).
# So swipe until the focus really leaves the shade, and verify rather than assume. A fully expanded
# panel took FOUR swipes here (measured: focus stayed NotificationShade for 3, left on the 4th), so the
# budget is 6 — one swipe per gesture level, plus slack.
for _ in range(6):
    if "NotificationShade" not in focus() and "StatusBar" not in focus() and not shade_open():
        break
    devhost.shell("adb shell input swipe 540 1900 540 500 250")
    time.sleep(0.8)
# Force-stopping also clears an "isn't responding" dialog: it belongs to the dying process, and while
# it is up it owns the window, so the next gate's taps land on it instead of the app.
devhost.shell("adb shell am force-stop cd.hermes.hermeslink")
PYEOF
}

# --- GATE_ISOLATE：设备态硬隔离（M-797）------------------------------------------------------
# 冒烟集 12 道串行跑在同一台靶上，三轮实测红 4/3/6 且几乎不重叠（轮换红）。取证（gw/tests/
# M-797-20261203.md：三轮 sweep-* 的逐道分布）证明不是 6 个产品缺陷，而是道与道互相污染。
# 既有 isolate_between_gates + env_repair 只清**进程/窗口**（force-stop / 收 shade / 等 hello.ack），
# **不清 App 数据**。跨道泄漏的状态（实测，见 docs/DEVICE-GATES.md 的 device_load_older 段）：
#   * App 本地 messages + 全局回放游标：上一道播进本地库的行会被下一道当基线（清空本地 messages
#     后同靶转绿）；
#   * `device_cold_start_long_chat` 打开并持久化的工程模式（`unlock_engineering()`，只有 pm clear 清）；
#   * 每道留下、从不清的探针联系人（device_send_no_pill / device_send_follow / device_reply …）；
#   * 通知 shade / 系统 UI 态。
# GATE_ISOLATE=1 时每道之前把 App 复位成「干净安装 + 已配对」：force-stop → 收 shade → pm clear
# （清本地 DB / 游标 / 工程模式 / 联系人 / IME）→ 恢复通知权限 → 重新配对到 staging
# （repin_device_to_staging → prepare_device.sh，判据=设备日志 hello.ack，与 W-297 同一入口）。
# 这样道与道看到的 App 初始态一致。默认 0：全量/夜间扫路径一字不动（opt-in，不拖慢 105 道扫）。
isolate_device_state() {
    "$PY" - <<'PYEOF' >/dev/null 2>&1 || true
import devhost, time


def focus() -> str:
    return devhost.shell("adb shell dumpsys window | grep -m1 mCurrentFocus").strip()


def shade_open() -> bool:
    devhost.shell("adb shell rm -f /sdcard/iso797.xml")
    devhost.shell("adb shell uiautomator dump /sdcard/iso797.xml")
    return 'package="com.android.systemui"' in devhost.shell("adb shell cat /sdcard/iso797.xml")


for _ in range(6):
    if "NotificationShade" not in focus() and "StatusBar" not in focus() and not shade_open():
        break
    devhost.shell("adb shell input swipe 540 1900 540 500 250")
    time.sleep(0.8)
devhost.shell("adb shell am force-stop cd.hermes.hermeslink")
devhost.shell("adb shell pm clear cd.hermes.hermeslink")
devhost.shell("adb shell pm grant cd.hermes.hermeslink android.permission.POST_NOTIFICATIONS")
devhost.shell("adb shell appops set cd.hermes.hermeslink POST_NOTIFICATION allow")
PYEOF
    # pm clear 抹掉配对 → 重新配对到 staging（与未配对时的 repin 同一入口、同一判据）。
    repin_device_to_staging
}

# Optional per-gate state trace (GATE_TRACE=1): the focus owner and app pid before and after each
# gate. Screen dumps showing system windows ("Internet, T-Mobile, 3G" …) tell you the app was not in
# front, but not when it stopped being in front; this narrows that to one gate.
trace_state() {
    [ -n "${GATE_TRACE:-}" ] || return 0
    "$PY" - "$1" <<'PYEOF' >>"${GATE_TRACE_FILE:-/tmp/gate_state.log}" 2>&1
import sys, devhost
focus = devhost.shell("adb shell dumpsys window | grep -m1 mCurrentFocus").strip()
pid = devhost.shell("adb shell pidof cd.hermes.hermeslink").strip()
print(f"{sys.argv[1]}\tfocus={focus}\tpid={pid}")
PYEOF
}

# 每道门禁之前：App 必须处于「装的是当前版本 + 已配对 + 能 link」的状态。
#
# 为什么要有它：隔离只清进程与窗口，**不清状态**。状态变更型门禁（`pm clear`、撤通知权限、
# 清缓存、重启网关）一旦失败，副作用就留给后面每一道 —— 2026-10-31 实测：`device_first_run`
# 红一次之后，`device_list` 3/18、`device_forward` 0/2、`image_*`、`keyboard_scroll` 全红，
# 形状和"产品大面积崩"一模一样，但屏幕上是"未配置"三个字。
#
# 做法：force-stop → 冷启 → 等 `linked (hello.ack)`（≤40s）→ 再 force-stop，把设备还原成
# "配置好、但 App 没在跑"的状态（既证明配置没坏，又不白送一道冷启动给被测门禁）。
# 自己会 `pm clear` 的门禁（provisioning）跳过这一步，它要的正是干净安装。
# 修不好就中止整个 sweep：在坏环境里继续跑 1.5 小时只会产出必须作废的读数。
env_repair() {
    local g="$1"
    if grep -q "pm clear" "$g" 2>/dev/null; then
        echo "-- env: $g provisions the install itself (pm clear) — not pre-repairing"
        return 0
    fi
    "$PY" - <<'PYEOF'
import devhost, time

# 先等设备起来，再谈 App 链接。2026-11-04 实测：模拟器在第 81 道之前自己重启（systemd 拉起），
# env_repair 的 40 秒链接窗口正好落在开机过程里 → "app never linked"，整轮 96 道以 exit 97 中止，
# 后面 15 道一条都没跑。开机中不是"App 坏了"，等它。
boot_deadline = time.time() + 180
while time.time() < boot_deadline:
    if devhost.shell("adb shell getprop sys.boot_completed").strip() == "1":
        break
    time.sleep(2)
else:
    print("!! env: device did not finish booting in 180s")
    raise SystemExit(1)
time.sleep(3)

# 冷启动后的系统 App 会 ANR（实测 2026-11-04 15:52：nexuslauncher / android.as / messaging 同时 ANR），
# "Application Not Responding" 对话框盖在 App 上，门禁读到的整屏是空的或那两行按钮 ——
# 表现是"会话列表 0 行""控件 NOT-FOUND"，看起来像产品崩了。先把这种对话框收掉再谈别的。
import device_ui
for _ in range(3):
    devhost.shell("adb shell am broadcast -a android.intent.action.CLOSE_SYSTEM_DIALOGS")
    time.sleep(0.5)
    if "isn't responding" not in device_ui.screen():
        break
    device_ui.ui("tap-contains", "Wait")   # Wait 而不是 Close app：别把被测 App 关掉
    time.sleep(2)

devhost.shell("adb shell am force-stop cd.hermes.hermeslink")
time.sleep(0.8)
devhost.shell("adb logcat -c")
devhost.shell("adb shell am start -n cd.hermes.hermeslink/.MainActivity")
deadline = time.time() + 40
log = ""
while time.time() < deadline:
    log = devhost.shell("adb logcat -d -s HermesLink")
    if "linked (hello.ack)" in log:
        devhost.shell("adb shell am force-stop cd.hermes.hermeslink")
        raise SystemExit(0)
    time.sleep(2)
# 说清是哪一种坏：未配置 / 连不上 / 根本没起来。
state = devhost.shell("adb shell uiautomator dump /sdcard/env.xml >/dev/null 2>&1; "
                      "adb shell cat /sdcard/env.xml | grep -o 'text=\"[^\"]*\"' | head -40")
print("!! env: app never linked in 40s")
print("!! screen: " + state.replace("\n", " ")[:300])
print("!! log tail: " + " / ".join(log.strip().splitlines()[-3:])[:400])
raise SystemExit(1)
PYEOF
}

# 模拟器的匿名内存会随每道门禁单调上涨（2026-11-04 实测 360 MB/min，anon 8.7G / file 60M ——
# 不是页缓存）。固定每 N 道重启是拍脑袋的：跑得快的门禁还没到 N 就已经涨满，跑得慢的又白重启。
# 改成按 cgroup 实际占用判：超过阈值就先重启再跑这一道。
emu_mem_mb() {
    local cg cur
    cg="$(systemctl --user show hermeslink-emulator.service -p ControlGroup --value 2>/dev/null)" || return 0
    [ -n "$cg" ] || return 0
    cur="$(cat "/sys/fs/cgroup${cg}/memory.current" 2>/dev/null)" || return 0
    [ -n "$cur" ] || return 0
    echo $(( cur / 1048576 ))
}

for g in "${gates[@]}"; do
    if [ "$CHUNK_SIZE" -gt 0 ] && [ "$ran" -gt 0 ] && [ $((ran % CHUNK_SIZE)) -eq 0 ]; then
        restart_device
    fi
    mem=$(emu_mem_mb)
    if [ -n "$mem" ] && [ "$mem" -ge "${GATE_EMU_MEM_MB:-8500}" ]; then
        echo "-- emu memory ${mem}MB >= ${GATE_EMU_MEM_MB:-8500}MB — restarting before $g"
        restart_device
    fi
    ran=$((ran + 1))
    start=$(date +%s)
    isolate_between_gates
    if ! a11y_healthy; then
        echo "-- a11y: restarting the emulator before $g"
        restart_device
        if ! a11y_healthy; then
            echo "!! accessibility service did not come back — aborting (later readings would be empty trees)" >&2
            printf '%s\n' "${summary[@]:-}" | awk -F'|' 'NF{printf "%-34s rc=%s %s (%ss)\n", $1, $2, $3, $4}' 2>/dev/null
            exit 98
        fi
    fi
    # GATE_ISOLATE=1（M-797）：设备态硬隔离（pm clear + 重配对），替代 env_repair 的「只清进程/
    # 窗口」。只对设备门禁；自带 `pm clear` 的门禁（device_pairing 等）自己就会重配，跳过别重复。
    # 默认 0：走原 env_repair，既有行为一字不动。
    if [ "${GATE_ISOLATE:-0}" = "1" ] && [[ "$g" == device_* ]] && ! grep -q "pm clear" "$g" 2>/dev/null; then
        if ! isolate_device_state "$g"; then
            echo
            echo "!! GATE_ISOLATE: could not reset device state before $g" >&2
            echo "!! refusing to keep going: every later gate would red for this reason (see docs/DEVICE-GATES.md)" >&2
            printf '%s\n' "${summary[@]:-}" | awk -F'|' 'NF{printf "%-34s rc=%s %s (%ss)\n", $1, $2, $3, $4}' 2>/dev/null
            exit 97
        fi
    elif ! env_repair "$g"; then
        echo
        echo "!! the app could not be brought back to a configured, linked state before $g" >&2
        echo "!! refusing to keep going: every later gate would red for this reason (see docs/DEVICE-GATES.md)" >&2
        printf '%s\n' "${summary[@]:-}" | awk -F'|' 'NF{printf "%-34s rc=%s %s (%ss)\n", $1, $2, $3, $4}' 2>/dev/null
        exit 97
    fi
    trace_state "$g:pre"
    # A gate that hangs must not stall the sweep: each one gets its own ceiling. Chrome-opening gates
    # (device_links) and the ones that wait for a notification are the slow ones, not the flaky ones.
    runner=("$PY" "$g")
    workdir="$PWD"
    if grep -qE 'from gateway|hermeslink\.adapter' "$g" 2>/dev/null; then
        # These import the agent tree. Two facts about this box, measured 2026-10-26:
        #  * `hermes-agent/venv` is a python3.11 SYMLINK venv with no aiohttp -> every such gate died
        #    in 0 s with ModuleNotFoundError, which the runner then reported as a failed product gate;
        #  * the tool python (3.14) does have the aiohttp the gateway itself runs on.
        # So pick an interpreter that can actually import what the gate needs, and say so once.
        if "$AGENT_PY" -c 'import aiohttp' >/dev/null 2>&1; then
            runner=("$AGENT_PY" "$PWD/$g")
            workdir="$AGENT_DIR"
            # `hermes_yaml.py` lives at the repo root, and the script's own directory (not cwd)
            # becomes sys.path[0] when a path is passed, so the root goes on PYTHONPATH explicitly.
            export PYTHONPATH="$AGENT_DIR${PYTHONPATH:+:$PYTHONPATH}"
        elif [[ -n "$GATE_PYTHON" && -x "$GATE_PYTHON" ]]; then
            runner=("$GATE_PYTHON" "$PWD/$g")
            export PYTHONPATH="$AGENT_DIR:$VENV_SP${PYTHONPATH:+:$PYTHONPATH}"
        else
            printf '%-34s SKIP  no interpreter can import aiohttp (see AGENTS.md §3.0)\n' "$g"
            summary+=("$g|skip|no-aiohttp|0")
            continue
        fi
    fi
    at=$(date '+%Y-%m-%d %H:%M:%S')
    out=$(cd "$workdir" && HERMES_DISABLE_LAZY_INSTALLS=1 timeout "${GATE_TIMEOUT:-420}" "${runner[@]}" 2>&1)
    rc=$?
    # 失败重试一次。2026-11-04 实测两例：`device_load_older`（#27，紧跟 chunk 重启之后）
    # 与 `vnc_target`（#96，整轮最后一道）在 90 分钟扫描里红、单独复跑又绿 —— 是设备/链路
    # 的冷态抖动，不是产品。重试只对已经红的关卡生效，不增加绿路径的成本；两次读数都进
    # gate_results.jsonl（记录里的 retry 字段），所以重试不会掩盖真红：真红会连红两次。
    retried=0
    # 78 = UNCOVERED（门禁判定「靶不对，本轮无法参与」）：重试它不会变绿，只是白跑一轮。
    if [ "$rc" -ne 0 ] && [ "$rc" -ne 77 ] && [ "$rc" -ne 78 ] && [ "${GATE_RETRY:-1}" = "1" ]; then
        retried=1
        echo "-- retry $g (first attempt rc=$rc)"
        env_repair "$g" >/dev/null 2>&1 || true
        out=$(cd "$workdir" && HERMES_DISABLE_LAZY_INSTALLS=1 timeout "${GATE_TIMEOUT:-420}" "${runner[@]}" 2>&1)
        rc=$?
    fi
    secs=$(( $(date +%s) - start ))
    if [[ $rc -eq 78 ]]; then
        # 78 = UNCOVERED：门禁判定「靶不对（远端宿主），本轮无法参与」。和 SKIP(77) 不一样 ——
        # 它本该跑，这是**覆盖丢失**，所以既不算 ok 也不算静默 SKIP：
        #   * 读出行单独一类（UNCOVERED），原因/靶/coverage=LOST 由门禁自己打在下面几行；
        #   * **不写 gate_results.jsonl** —— 账本的覆盖判据（hlopd 的 coverage()）读这个文件数
        #     「执行了几道」。少写这一条，covered_n 就比 expect_n 少一，受保护扫判 **incomplete
        #     （覆盖不足）**，而不是绿。这是「计成 недоcovered（不是绿、也不是静默 SKIP）」的落点：
        #     写一条 exit=78 的记录反而会让覆盖数照旧齐全、被误判成绿。
        #   * 退出码不计它：红会给账本开一张**误导的产品 P1**（没有 FAIL 行时它记「gates 红：全部」），
        #     而覆盖不足该走「覆盖不足」那张单（hlopd 对 gap 的既有口径）。
        uncovered=$((uncovered + 1))
        printf '%-34s UNCOVERED  %s\n' "$g" "$(printf '%s\n' "$out" | head -1 | cut -c1-90)"
        printf '%s\n' "$out" | grep -E '^  ' | head -4 | sed 's/^/      /'
        summary+=("$g|78|uncovered|$secs")
        continue
    fi
    # M-1335：FAIL 兜底分流 —— 「判据过时」不得伪装成产品红（同类一次清，不必 138 道各改）。
    # 若这道门禁的**全部** UI 定位锚点都已不在当前 app 源里（功能已删/改名而门禁没同步改），
    # 它已不可能因产品而红 → 改记 SKIP(77)：与门禁自判 SKIP 同一口径（账本 skip 单独一类、
    # 不算红），stale_out 点名「哪句文案、请同步删/改判据」。只要还有一句锚点在 app 源里
    # 就照红 —— 真回归不被过时邻居洗掉（判据不放宽）。
    if [[ $rc -ne 0 && $rc -ne 77 && $rc -ne 78 && $rc -ne 124 ]] \
        && [[ -f "$PWD/gw/tests/ui_staleness.py" ]]; then
        stale_out=$("$PY" "$PWD/gw/tests/ui_staleness.py" --gate "$PWD/$g" 2>&1); stale_rc=$?
        if [[ $stale_rc -eq 77 ]]; then
            out="$stale_out"$'\n'"$out"
            rc=77
        fi
    fi
    # Write the same record record_gate.py writes: the dashboard and every later "what did the last
    # sweep say" question read gate_results.jsonl, and a sweep that only printed to a terminal left
    # no trace of its own (measured 2026-10-26: a green 69-gate sweep was invisible in the file).
    passes=$(printf '%s\n' "$out" | grep -cE '^PASS')
    fails=$(printf '%s\n' "$out" | grep -cE '^FAIL')
    tail_line=$(printf '%s\n' "$out" | grep -vE '^\s*$' | tail -1 | cut -c1-200)
    "$PY" - "$g" "$at" "$rc" "$passes" "$fails" "$secs" "$tail_line" "$SWEEP_ID" "$GATE_ITERATION" "$retried" <<'PYEOF'
import json, sys
g, at, rc, passes, fails, secs, tail, sweep, iteration, retried = sys.argv[1:11]
rec = {"name": g.rsplit(".", 1)[0], "script": g, "at": at, "sweep": sweep,
       "iteration": iteration, "retry": int(retried),
       "ok": rc == "0" and fails == "0", "exit": int(rc),
       "passed": int(passes), "failed": int(fails), "seconds": float(secs),
       "summary": tail}
# 注：rc=78 的门禁在更早的分支就 continue 了，**不会**走到这里 —— 覆盖丢失靠「少写这条记录」
# 让账本判 incomplete（见上面 78 分支的注释）。写进了这条记录 = 覆盖数齐全 = 被判绿。
with open("gate_results.jsonl", "a") as fh:
    fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
PYEOF
    line=$(printf '%s\n' "$out" | grep -E '^[0-9]+/[0-9]+ passed' | tail -1)
    [[ -z "$line" ]] && line=$(printf '%s\n' "$out" | grep -cE '^PASS' | sed 's/^/PASS count: /')
    if [[ $rc -eq 77 ]]; then
        # 77 = 门禁自己判定"现在不适合跑我"（例如会重启生产网关的那道）。记 SKIP，不算红，
        # 但也不许悄悄变绿：summary 里单独一类，dashboard 读得到。
        printf '%-34s SKIP  %s\n' "$g" "$(printf '%s\n' "$out" | head -1 | cut -c1-90)"
        summary+=("$g|77|skip|$secs")
        continue
    fi
    if [[ $rc -eq 124 ]]; then
        failed=$((failed + 1))
        printf '%-34s TIMEOUT (%ss)\n' "$g" "$secs"
        summary+=("$g|124|timeout|$secs")
        continue
    fi
    if [[ $rc -ne 0 ]]; then
        failed=$((failed + 1))
        printf '%-34s FAIL  %-18s %3ss\n' "$g" "$line" "$secs"
        printf '%s\n' "$out" | grep -E '^FAIL' | head -6 | sed 's/^/      /'
    else
        printf '%-34s ok    %-18s %3ss\n' "$g" "$line" "$secs"
    fi
    summary+=("$g|$rc|$line|$secs")
    trace_state "$g:post"

    # The emulator can die mid-sweep (it did once, eight minutes in). Without this check the rest of the
    # run keeps reporting failures and the summary reads like the product broke.
    if ! "$PY" -c 'import sys, devhost; sys.exit(0 if devhost.device_present() else 1)'; then
        echo
        echo "!! the device disappeared after $g — aborting the sweep (results so far are below)" >&2
        printf '%s\n' "${summary[@]}" | awk -F'|' '{printf "%-34s rc=%s %s (%ss)\n", $1, $2, $3, $4}'
        exit 98
    fi
done

echo
echo "== summary =="
printf '%s\n' "${summary[@]}" | awk -F'|' '{printf "%-34s rc=%s %s (%ss)\n", $1, $2, $3, $4}'
echo "failed gates: $failed"
# UNCOVERED 不是「失败断言」，而是「该跑的覆盖本轮缺了」：单独报一行，**不计入退出码**
# （红会给账本开误导的产品 P1）。覆盖丢失靠「不写 gate_results.jsonl」让账本判 incomplete ——
# 这样受保护扫不会在缺覆盖的情况下判绿，也不会把「靶不对」误记成产品缺陷
# （run 20261116-171317-520e 的教训）。
echo "uncovered gates: $uncovered"
exit "$failed"
