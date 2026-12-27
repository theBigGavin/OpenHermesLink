#!/usr/bin/env bash
# pixel_parity.sh —— Mac ↔ Android 像素几何门禁壳（M-1 / M-2m）。
#
# 它把 `pixel_probe.py`（四项真机几何读数）装成一条可以进门的比对：
#   1. 在本机（Linux，非沙箱）分别截两张图 —— Mac 走 `ssh m1` + `scp`，Android 走 `adb`；
#   2. 各跑一次 `pixel_probe.py`（mac --scale 1，android --density <density/160>）；
#   3. 四项（bubble_padding / composer_height / about_icon_box / about_icon_glyph）
#      差额 ≤2 记 PASS，>2 记 DIFF。
#
# 主题前置判据：Mac 主题读 `defaults read -g AppleInterfaceStyle`，Android 读 `cmd uimode
# night`，归一成 dark/light 后拼成 `theme_pair=dark/light` 打到**每一行**后面。两端主题不
# 一致时，凡是依赖主题色表才能定位的项（bubble_padding / composer_height）标 `not_comparable`
# ——它们用的 token 色值随主题换，跨主题比没有意义；about_icon_box / about_icon_glyph 用固定
# 产品色 #0E1A2B（主题无关），仍照常比。
#
# 退出码：0 = 可比项全在 ≤2 内；1 = 有可比项超出；2 = 缺测（任一侧取不到图、或探针返回 null）。
#   缺测优先级最高（2 盖过 1），因为少一项就不能给「两端一致」下结论。not_comparable 项不
#   参与 ≤2 判据，只在输出里标记，绝不静默当一致。
#
# `--self-test`：不碰设备，用脚本现场合成的图（暗色，几何已知 12/56/72/56）走一遍完整比较
#   逻辑，打印绿（exit 0）/ 红（exit 1）/ 缺测（exit 2）三段读数并各自给出退出码，最后按
#   「绿=0 红=1 缺测=2」核验比较与退出码是否一致。合成图写系统临时目录，不进仓库——本仓只
#   允许新增这一个文件（M-1/M-2m 收尾单的唯一交付物）。
#
# 依赖：python3 + pillow/numpy（走 `uv run --with pillow --with numpy python3`，见 README）。
set -uo pipefail

SELF_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROBE="$SELF_DIR/pixel_probe.py"

METRICS=(bubble_padding composer_height about_icon_box about_icon_glyph)
TOL="${TOL:-2}"

# python 携带 pillow+numpy（探针与合成图都靠它）。uv 不在则退回系统 python3。
if command -v uv >/dev/null 2>&1; then
    PY_UV=(uv run --with pillow --with numpy python3)
else
    PY_UV=(python3)
fi

MAC_SSH_HOST="${MAC_SSH_HOST:-m1}"
ADB_BIN="${ADB_BIN:-$HOME/android-sdk/platform-tools/adb}"
SSH_OPTS=(-o BatchMode=yes -o ConnectTimeout=8 -o ServerAliveInterval=30)

# --- 主题归一 -----------------------------------------------------------------
norm_mac_theme() { case "$(printf '%s' "$1" | tr 'A-Z' 'a-z')" in
    dark) printf 'dark';; light) printf 'light';; *) printf 'unknown';; esac; }
norm_android_theme() { case "$(printf '%s' "$1" | tr -d '\r' | tr 'A-Z' 'a-z')" in
    yes|true|dark|1) printf 'dark';; no|false|light|0) printf 'light';; *) printf 'unknown';; esac; }
probe_theme() { case "$1" in dark|light) printf '%s' "$1";; *) printf 'auto';; esac; }

probe() { "${PY_UV[@]}" "$PROBE" "$@"; }
adb_run() { ADB_SERVER_SOCKET=tcp:127.0.0.1:5037 "$ADB_BIN" "$@"; }

# --- 密度：override 优先，退回 physical（scale=density/160，别写死 496）--------
read_density() {
    local out d
    out="$(adb_run shell wm density 2>/dev/null | tr -d '\r')" || return 1
    d="$(printf '%s\n' "$out" | grep -oE 'Override density: [0-9]+' | grep -oE '[0-9]+' | head -1)"
    [ -n "$d" ] || d="$(printf '%s\n' "$out" | grep -oE 'Physical density: [0-9]+' | grep -oE '[0-9]+' | head -1)"
    [ -n "$d" ] || return 1
    printf '%s' "$d"
}

# --- 比对：读两份探针 JSON，按四项差额判 PASS/DIFF/MISSING/not_comparable ------
compare_pair() {
    local mac_json="$1" and_json="$2" mac_theme="$3" and_theme="$4"
    python3 - "$mac_json" "$and_json" "$mac_theme" "$and_theme" "$TOL" <<'PY'
import json, sys
mac = json.load(open(sys.argv[1]))
and_ = json.load(open(sys.argv[2]))
mac_theme, and_theme = sys.argv[3], sys.argv[4]
tol = float(sys.argv[5])
metrics = ["bubble_padding", "composer_height", "about_icon_box", "about_icon_glyph"]
theme_sensitive = {"bubble_padding", "composer_height"}
theme_pair = f"{mac_theme}/{and_theme}"
themes_match = mac_theme == and_theme and mac_theme in ("dark", "light")
mu, au = mac.get("unit", "pt"), and_.get("unit", "dp")
missing = diff = False
for m in metrics:
    mv, av = mac.get(m), and_.get(m)
    if mv is None or av is None:
        print(f"MISSING {m} theme_pair={theme_pair}")
        missing = True
        continue
    if not themes_match and m in theme_sensitive:
        print(f"not_comparable {m} mac={mv.get(mu)} and={av.get(au)} theme_pair={theme_pair}")
        continue
    d = round(mv.get(mu, 0.0) - av.get(au, 0.0), 2)
    if abs(d) <= tol:
        print(f"PASS {m} Δ={d:+.2f} mac={mv.get(mu)} and={av.get(au)} theme_pair={theme_pair}")
    else:
        print(f"DIFF {m} Δ={d:+.2f} mac={mv.get(mu)} and={av.get(au)} theme_pair={theme_pair}")
        diff = True
if missing:
    print("RESULT 缺测（有 null 项） exit=2")
    sys.exit(2)
if diff:
    print("RESULT 有超出 ±2 的项 exit=1")
    sys.exit(1)
print("RESULT 全在 ±2 内 exit=0")
sys.exit(0)
PY
}

# --- 主流程：截两张图 → 各跑探针 → 比对 ---------------------------------------
main() {
    tmp="$(mktemp -d "${TMPDIR:-/tmp}/pp_parity.XXXXXX")"
    trap 'rm -rf "$tmp"' EXIT

    # 1) Mac 截图 + 主题
    local mac_img="$tmp/mac.png" mac_theme_raw mac_theme
    if ! ssh "${SSH_OPTS[@]}" "$MAC_SSH_HOST" \
        'open -na ~/bin/HermesAgentTools.app --args shot /tmp/pp_mac.png'; then
        echo "缺测：mac 截图命令失败（ssh $MAC_SSH_HOST open）" >&2; exit 2
    fi
    sleep 3
    if ! scp "${SSH_OPTS[@]}" "$MAC_SSH_HOST:/tmp/pp_mac.png" "$mac_img" 2>/dev/null; then
        echo "缺测：scp 取 mac 截图失败" >&2; exit 2
    fi
    [ -s "$mac_img" ] || { echo "缺测：mac 截图为空" >&2; exit 2; }
    mac_theme_raw="$(ssh "${SSH_OPTS[@]}" "$MAC_SSH_HOST" \
        'defaults read -g AppleInterfaceStyle 2>/dev/null || echo Light' 2>/dev/null)"
    mac_theme="$(norm_mac_theme "$mac_theme_raw")"

    # 2) Android 截图 + 主题 + 密度
    local and_img="$tmp/and.png" and_theme_raw and_theme density
    if ! adb_run exec-out screencap -p > "$and_img" 2>/dev/null; then
        echo "缺测：adb screencap 失败" >&2; exit 2
    fi
    [ -s "$and_img" ] || { echo "缺测：android 截图为空" >&2; exit 2; }
    and_theme_raw="$(adb_run shell cmd uimode night 2>/dev/null | tr -d '\r')"
    and_theme="$(norm_android_theme "$and_theme_raw")"
    density="$(read_density)" || { echo "缺测：读不到 android density" >&2; exit 2; }

    # 3) 各跑一次探针
    local mac_json="$tmp/mac.json" and_json="$tmp/and.json"
    if ! probe --image "$mac_img" --platform mac --scale 1 \
        --theme "$(probe_theme "$mac_theme")" > "$mac_json" 2>"$tmp/mac.err"; then
        echo "缺测：mac 探针硬错误：$(cat "$tmp/mac.err")" >&2; exit 2
    fi
    if ! probe --image "$and_img" --platform android --density "$density" \
        --theme "$(probe_theme "$and_theme")" > "$and_json" 2>"$tmp/and.err"; then
        echo "缺测：android 探针硬错误：$(cat "$tmp/and.err")" >&2; exit 2
    fi

    # 4) 比对
    compare_pair "$mac_json" "$and_json" "$mac_theme" "$and_theme"
}

# --- 自检：合成图走完整比较逻辑，不碰设备 -------------------------------------
self_test() {
    tmp="$(mktemp -d "${TMPDIR:-/tmp}/pp_self.XXXXXX")"
    trap 'rm -rf "$tmp"' EXIT

    echo "== pixel_parity --self-test：合成图（暗色，几何 12/56/72/56）走完整比较逻辑 =="
    "${PY_UV[@]}" - "$tmp" <<'PY'
import os, sys
from PIL import Image, ImageDraw
out = sys.argv[1]

def combined(path, composer):
    W, H = 400, 320
    bg = (40, 44, 52)  # 暗色关于页底（与 #0E1A2B 接近，glyph 检测依赖这一接近性）
    img = Image.new("RGB", (W, H), bg)
    d = ImageDraw.Draw(img)
    box, glyph = 72, 56
    bx0, by0 = (W - box) // 2, 24
    d.rounded_rectangle([bx0, by0, bx0 + box - 1, by0 + box - 1], radius=18, fill=(0x0E, 0x1A, 0x2B))
    g0 = (box - glyph) // 2
    d.rectangle([bx0 + g0, by0 + g0, bx0 + g0 + glyph - 1, by0 + g0 + glyph - 1], fill=(255, 255, 255))
    pad = 12
    bxb, byb = 30, 100
    bw, bh = 220, 48
    d.rounded_rectangle([bxb, byb, bxb + bw - 1, byb + bh - 1], radius=12, fill=(0x2C, 0x4A, 0x24))
    d.rectangle([bxb + pad, byb + 10, bxb + pad + 140 - 1, byb + 10 + 16 - 1], fill=(0xE2, 0xE3, 0xE0))
    y0 = H - composer - 4
    d.rounded_rectangle([24, y0, W - 48 - 1, y0 + composer - 1], radius=8, fill=(0x11, 0x13, 0x11))
    img.save(os.path.join(out, path))

combined("mac.png", 56)
combined("and_good.png", 56)
combined("and_bad.png", 60)
Image.new("RGB", (400, 320), (128, 128, 128)).save(os.path.join(out, "blank.png"))
PY

    local mac_json="$tmp/mac.json" good_json="$tmp/good.json" \
          bad_json="$tmp/bad.json" blank_json="$tmp/blank.json"
    probe --image "$tmp/mac.png" --platform mac --scale 1 --theme dark > "$mac_json" 2>/dev/null \
        || { echo "self-test：合成图探针失败"; exit 2; }
    probe --image "$tmp/and_good.png" --platform android --density 160 --theme dark > "$good_json" 2>/dev/null \
        || { echo "self-test：合成图探针失败"; exit 2; }
    probe --image "$tmp/and_bad.png" --platform android --density 160 --theme dark > "$bad_json" 2>/dev/null \
        || { echo "self-test：合成图探针失败"; exit 2; }
    probe --image "$tmp/blank.png" --platform android --density 160 --theme dark > "$blank_json" 2>/dev/null \
        || { echo "self-test：合成图探针失败"; exit 2; }

    echo "--- 绿：两端几何一致（期望 exit=0）---"
    compare_pair "$mac_json" "$good_json" dark dark
    local green_rc=$?
    echo "--- 红：android composer 偏 4dp（期望 exit=1）---"
    compare_pair "$mac_json" "$bad_json" dark dark
    local red_rc=$?
    echo "--- 缺测：android 空图全 null（期望 exit=2）---"
    compare_pair "$mac_json" "$blank_json" dark dark
    local missing_rc=$?

    echo ""
    echo "self-test 汇总：green=$green_rc（期望 0） red=$red_rc（期望 1） missing=$missing_rc（期望 2）"
    if [ "$green_rc" -eq 0 ] && [ "$red_rc" -eq 1 ] && [ "$missing_rc" -eq 2 ]; then
        echo "self-test PASS"
        return 0
    fi
    echo "self-test FAIL（比较逻辑/退出码与期望不符）"
    return 1
}

usage() {
    cat <<'EOF'
用法：
  pixel_parity.sh              # 真机比对（mac 走 ssh m1 + scp，android 走 adb）
  pixel_parity.sh --self-test  # 合成图走完整比较逻辑，不碰设备
退出码：0 全在 ±2 内；1 有超出；2 缺测（取不到图或探针 null）。
EOF
}

case "${1:-}" in
    --self-test) self_test; exit $? ;;
    -h|--help) usage; exit 0 ;;
    *) main; exit $? ;;
esac
