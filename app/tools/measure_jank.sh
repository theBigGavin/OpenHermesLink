#!/usr/bin/env bash
# 量聊天列表的滚动卡顿率（真机或可加速的模拟器上跑）。
#
# 为什么需要它：2026-10-30 owner 说"Android 也卡了"，而这台模拟器是**软件渲染**
# （EGL_emulation 实测 500ms/帧 ≈ 2fps），在它上面量出来的数字没有意义。
# 真机（或开 GPU 的 AVD）上跑这个脚本才有参考价值。
#
# 用法：
#   app/tools/measure_jank.sh                 # 默认量 cd.hermes.hermeslink
#   app/tools/measure_jank.sh --swipes 12     # 上滑次数
#
# 判据：`dumpsys gfxinfo <pkg> framestats` 里 frame duration > 16.7ms 的占比。
# 输出一行 janky_pct，可与优化前的数字直接对比。
set -euo pipefail

PKG="${PKG:-cd.hermes.hermeslink}"
SWIPES=8
while [ $# -gt 0 ]; do
  case "$1" in
    --swipes) SWIPES="$2"; shift 2 ;;
    *) echo "未知参数：$1" >&2; exit 2 ;;
  esac
done

ADB="${ADB:-$HOME/android-sdk/platform-tools/adb}"
[ -x "$ADB" ] || ADB=adb
command -v "$ADB" >/dev/null || { echo "找不到 adb（设 ADB=…）" >&2; exit 2; }

# 软件渲染的模拟器上数字无意义，先探一下
if "$ADB" shell getprop ro.kernel.qemu 2>/dev/null | grep -q 1; then
  echo "注意：目标是模拟器；若 EGL_emulation 报 500ms/帧，这里的数字不代表真机手感。" >&2
fi

"$ADB" shell dumpsys gfxinfo "$PKG" reset >/dev/null 2>&1 || true

# 从屏幕中间往上滑，模拟"翻看历史"
for _ in $(seq 1 "$SWIPES"); do
  "$ADB" shell input swipe 540 1600 540 600 220
  sleep 0.35
done
sleep 1.5

"$ADB" shell dumpsys gfxinfo "$PKG" framestats 2>/dev/null | python3 -c '
import sys, re
rows = []
in_frames = False
cols = {}
for line in sys.stdin:
    line = line.strip()
    if line.startswith("---PROFILEDATA---"):
        in_frames = not in_frames
        continue
    if not in_frames or not line or line.startswith("Flags"):
        if line.startswith("Flags"):
            cols = {name: i for i, name in enumerate(line.split(","))}
        continue
    parts = line.split(",")
    try:
        dur = float(parts[cols.get("FrameCompleted", -1)]) - float(parts[cols.get("IntendedVsync", -1)])
    except Exception:
        continue
    if dur > 0:
        rows.append(dur)
if not rows:
    print("janky_pct=nil (没有帧数据：App 是否在前台？是否真的滚动了？)")
    raise SystemExit(1)
janky = sum(1 for d in rows if d > 16.7e6) / len(rows) * 100
rows.sort()
p50 = rows[len(rows)//2] / 1e6
p90 = rows[int(len(rows)*0.9)] / 1e6
print(f"frames={len(rows)} janky_pct={janky:.1f} p50={p50:.1f}ms p90={p90:.1f}ms")
'
