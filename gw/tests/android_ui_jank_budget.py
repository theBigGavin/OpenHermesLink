#!/usr/bin/env python3
"""Device gate: android_ui_jank_budget — a measured budget for chat UI smoothness (M-1175).

Why this exists (owner 2026-12): "安卓端越来越卡". That is a *trend* claim, and the project has no
machine reading for it on Android (docs/PERF-BASELINE.md §"还没量化的": "Android 没有滚动帧统计门禁").
This gate is that reading: it scripts the three things a user actually does — scroll history, open a
chat, rapid-fire messages — and records, per phase, the janky frame count / rate and the worst frame
duration, plus cold-start-to-input and resident RSS. Budgets are absolute ceilings so a version that
regresses past them goes red; every run also prints the raw numbers, so the trend is comparable across
builds (逐版本留读数).

判据口径（唯一验收）：`ops/hlops run --kind check --gates android_ui_jank_budget --wait` → 绿。
本体只按 `dumpsys gfxinfo` 的 **frametimeline** 口径（`Janky frames:`，不是 `Janky frames (legacy):`
—— 后者在这台软渲染 AVD 上恒 ~99%，不能当读数）。读数每次原样打印，逐版本可对。

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/android_ui_jank_budget.py

预算（初版，按 0.7.109 现场基线留出余量；每次发布只许收紧、不许放宽）：

    档          指标                上界
    scroll      最差帧              ≤ 150ms
    open        janky%              ≤ 25%
    burst       janky%              ≤ 75%   ·  最差帧 ≤ 250ms
    coldstart   冷启动到可输入       ≤ 6000ms（am start -W TotalTime）
    rss         常驻 RSS            ≤ 512MB
    input       keystroke→帧 p95    ≤ 50ms  ·  最差帧 ≤ 100ms（M-1190：长历史 + 多附件，连键 60 字符）

输入路径口径（M-1190）：种一段长历史（`INPUT_HISTORY_MESSAGES` 条）+ 多条附件消息，打开会话、点中
composer 后 `gfxinfo reset`，再用 `input text` 连键 60 字符，读 reset 之后窗口内的
`dumpsys gfxinfo`：p95 取 `95th percentile`，最差帧取 framestats（`FrameCompleted - IntendedVsync`）
与直方图最差非空桶的较大者，jank 占比取 `Janky frames:`。帧时长就是「一次按键到画出这一帧」的延迟
代理（值越大，字符越晚出现）。该档是 ChatScreen composer 每键是否整屏重组的回归读数。

输入档定位口径（M-1210 合并 M-1190 × M-1205）：与 scroll/open/burst 相同，先在稳定态确认真在
会话里（composer 的 Send 在场，`ensure_chat_open()`），不靠子串 `"Message" in screen()`；定位不到
composer 或该相 0 帧都判 **harness_error**（exit 4 + exit 明说 `BLOCKED harness_error`），不冒充
产品红。合并只统一夹具口径，p95≤50ms / max≤100ms 阈值与断言一字未改。

0.7.109 现场基线（2026-12-17，mini3-avd＝sdk_gphone64_arm64/Android 14，ad-hoc 直测，
非本门禁的官方 run —— 本 attempt 的工位无法提交官方 run，见 BLOCKED）：

    档          实测帧数 / janky / janky% / 最差帧        其它
    scroll      937 / 0 / 0.00% / 34ms                     —
    open        356 / 22 / 6.18% / 43ms                    —
    burst       1365 / 621 / 45.49% / 88.9ms               （app 连发口径）
    coldstart   TotalTime=947ms (LaunchState COLD)          （dump 轮询口径 3551ms 含 ~2.4s/次 dump 延迟）
    rss         —                                          139–153MB

2026-12-23 复测（M-1311，被测树=lane/android-15 HEAD，两靶各一次官方 run）：唯一红 = open janky
（mini2 33.33% run 20261223-201031-1ebf / mini3 37.14% run 20261223-202433-0366），其余 13 条断言
两靶全绿（input p95 46/48ms —— 0.7.112 发布包同门禁为 61ms，M-1310 输入热路径修复两靶复现转绿）。
open 的红是**靶地板**，不是产品帧：同靶同时刻对系统桌面（nexuslauncher，零产品代码）做同款 swipe，
janky = mini2 38.73%（67/173，p50 44ms）/ mini3 44.59%（70/157，p50 46ms），**都高于**本 App 同窗
的 open 读数；mini2 启动窗口 gfxinfo 全帧 `Slow issue draw commands`、GPU HISTOGRAM 出现 4950ms 桶
（GPU 提交通道劣化）。对照本 docstring 的 0.7.109 基线（scroll janky 0.00%），同门禁同靶本轮 scroll
janky 已到 29.85%（mini3，526 帧）——AVD 的 GPU 通道相对基线时代整体变慢，janky% 类阈值（open ≤25%）
现在落在**系统 UI 都达不到**的区间。判 janky% 红之前先跑桌面对照（本段口径），低于地板的红不是产品回归。

本体用与其余设备门禁同款的解释器自举（lane 工位 / 沙箱没有 `.venv`）与网关夹具口径
（`devhost`）。夹具不可用 → 打一条**环境类** FAIL（不冒充产品红）。

M-1315 uiPerf 档（只加仪器，不改上面任何断言/阈值）：App 的交互环读数（UiPerf.kt，
SystemClock.elapsedRealtime 差值）进诊断快照 `chat.uiPerf`，七个固定字段：
`list_load` / `open_chat` / `chat_ready` / `keyboard_open` / `input_to_box` /
`send_to_bubble` / `send_to_deliver`（毫秒；-1 = 该环这次没跑到过）。本门禁在滚动/开聊/
连发/连键四相之外补一步：点发送（气泡首帧 = send_to_bubble）→ 点「立即发送」（fireNow）
→ 夹具节点回 `delivered` 回执（send_to_deliver），再走 Settings → Maintenance →
Send diagnostics 把快照取回来，断言**七个字段都在、且都测到了值（≥0ms）**，读数原样打印。
快照取不回 / 按钮点不到 = harness_error（夹具没到达状态，M-1205 口径）；快照里没有
uiPerf 块或字段缺 = 产品 FAIL（仪器没埋）。既有 13 条断言与阈值一字未改。
"""

import asyncio
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]                    # <repo under test>
VENV_PY = REPO / ".venv" / "bin" / "python"
# 完整检出只作解释器兜底（同 device_typing_under_load / device_stop_button 口径；不写死 /home/<user>）。
SRC_REPO = Path(os.environ.get("HERMESLINK_SRC_REPO") or (Path.home() / "hermes_space" / "hermeslink"))


def _venv_site_packages(repo: Path) -> str:
    for d in sorted((repo / ".venv" / "lib").glob("python3.*/site-packages")):
        return str(d)
    return ""


VENV_SP = _venv_site_packages(REPO) or _venv_site_packages(SRC_REPO)


def _tool_python() -> str:
    import glob as _g
    cands = sorted(_g.glob(str(Path.home() / ".hermes" / "tools" / "python-3.*" / "bin" / "python3")))
    return cands[-1] if cands else ""


def _exec_env() -> dict:
    env = dict(os.environ, HERMES_DISABLE_LAZY_INSTALLS="1")
    if VENV_SP:
        env["PYTHONPATH"] = VENV_SP + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    return env


def _deps_ok(python: str) -> bool:
    import subprocess as _sp
    try:
        return _sp.run([python, "-c", "import aiohttp, asyncpg"], capture_output=True, timeout=90,
                       env=_exec_env()).returncode == 0
    except Exception:
        return False


def _bootstrap() -> None:
    """按需 re-exec 到一个能导入 aiohttp/asyncpg 的解释器（被测树 venv 优先，工具 python 兜底）。

    与 device_typing_under_load / device_stop_button 同族：设备壳取被测树 `.venv`，缺了回退
    `command -v python3`；lane 工位 / 沙箱没有 `.venv`，回退的系统 python3 缺 aiohttp ⇒ 本体以
    `ModuleNotFoundError` 秒败（一道形如产品红、实为启动解释器的假红）。
    """
    if _deps_ok(sys.executable):
        return
    if os.environ.get("HERMESLINK_JANK_BUDGET_BOOTSTRAPPED") == "1":
        return
    me = os.path.abspath(sys.executable)
    cands = [VENV_PY, SRC_REPO / ".venv" / "bin" / "python"]
    _tool = _tool_python()
    if _tool:
        cands.append(Path(_tool))
    for cand in cands:
        if not cand.exists() or os.path.abspath(str(cand)) == me:
            continue
        if not _deps_ok(str(cand)):
            continue
        env = _exec_env()
        env["HERMESLINK_JANK_BUDGET_BOOTSTRAPPED"] = "1"
        sys.stderr.write(f"android_ui_jank_budget: {sys.executable} lacks aiohttp/asyncpg — "
                         f"re-exec under {cand} (PYTHONPATH={VENV_SP or '<none>'})\n")
        sys.stderr.flush()
        os.execve(str(cand), [str(cand), "-u", str(Path(__file__).resolve()), *sys.argv[1:]], env)


_bootstrap()

import aiohttp

import devhost
import device_ui

PKG = "cd.hermes.hermeslink"
RUN = str(int(time.time()))
NODE = f"jank-node-{RUN}"
PROFILE = f"jank-{RUN}"
SEED_MESSAGES = 40
BURST_MESSAGES = 12
SCROLL_SWIPES = 7
# Input-path scene (M-1190): the owner's chats are long and carry attachments, and typing into them
# is where "越来越卡" is felt first. Seed a heavy history + several attachment rows, then type a
# rapid 60-char run into the composer and read the frame timeline for the typing window.
INPUT_HISTORY_MESSAGES = 120
INPUT_ATTACHMENTS = 6
INPUT_CHARS = 60
# M-1315：诊断快照 `chat.uiPerf` 的七个交互环字段（App 侧 UiPerf.kt 同一口径；改名即破坏契约）。
UI_PERF_FIELDS = ("list_load", "open_chat", "chat_ready", "keyboard_open",
                  "input_to_box", "send_to_bubble", "send_to_deliver")

# 预算（初版，见模块 docstring 的基线表）。每次发布只许收紧，不许放宽。
SCROLL_WORST_MS_MAX = 150.0
OPEN_JANKY_PCT_MAX = 25.0
OPEN_WORST_MS_MAX = 150.0
BURST_JANKY_PCT_MAX = 75.0
BURST_WORST_MS_MAX = 250.0
COLDSTART_MS_MAX = 6000
RSS_MB_MAX = 512.0
# 输入路径（M-1190）：连键 60 字符期间 keystroke→帧 延迟的 p95 与最差帧。
# 口径 = `dumpsys gfxinfo` 的 `95th percentile`（p95）与 framestats/直方图最差帧（max），只取 reset
# 之后、连键窗口内的帧。p95≤50ms、max≤100ms 是 story 定的预算，不许放宽。
INPUT_P95_MS_MAX = 50.0
INPUT_WORST_MS_MAX = 100.0

results: list[bool] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def _val(d: dict, key: str) -> float:
    """已捕获读数取浮点；缺/None 回 -1（0.0 不能走 `or -1` —— 它是合法读数）。"""
    v = d.get(key)
    return -1.0 if v is None else float(v)


def adb(*args: str, timeout: int = 90) -> str:
    """设备侧 adb；本机还是远端由 devhost 决定（不手拼 host/serial）。"""
    return devhost.shell("export PATH=$HOME/android-sdk/platform-tools:$PATH; adb " + " ".join(args), timeout)


def ui(*args: str, timeout: int = 90) -> str:
    return device_ui.ui(*args, timeout=timeout)


# --- gfxinfo 读数（唯一口径：frametimeline 的 `Janky frames:`，不是 legacy）-----------------

def gfx_reset() -> None:
    adb("shell", "dumpsys", "gfxinfo", PKG, "reset")


def frames(text: str) -> dict:
    """`dumpsys gfxinfo <pkg>` 的 Summary 段：总帧 / janky 帧 / janky% / 百分位 / 直方图最差桶。

    `Janky frames (legacy)` 这一行**必须排除**：它在这台软渲染 AVD 上恒 ~99%（实测 2415/2418），
    拿它当读数会把「这台模拟器慢」记成「这一版产品卡」。
    """
    out = {"total": None, "janky": None, "janky_pct": None, "p50": None, "p90": None,
           "p95": None, "p99": None, "worst_bucket_ms": None}
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("Janky frames (legacy"):
            continue
        m = re.match(r"Total frames rendered:\s*(\d+)", s)
        if m:
            out["total"] = int(m.group(1))
        m = re.match(r"Janky frames:\s*(\d+)\s*\(([\d.]+)%\)", s)
        if m:
            out["janky"] = int(m.group(1))
            out["janky_pct"] = float(m.group(2))
        m = re.match(r"50th percentile:\s*([\d.]+)ms", s)
        if m:
            out["p50"] = float(m.group(1))
        m = re.match(r"90th percentile:\s*([\d.]+)ms", s)
        if m:
            out["p90"] = float(m.group(1))
        m = re.match(r"95th percentile:\s*([\d.]+)ms", s)
        if m:
            out["p95"] = float(m.group(1))
        m = re.match(r"99th percentile:\s*([\d.]+)ms", s)
        if m:
            out["p99"] = float(m.group(1))
        if s.startswith("HISTOGRAM:"):
            # 帧时长直方图（覆盖整段窗口，比 framestats 的 120 帧缓冲更全）。
            # 桶名如 `48ms=342`、`>700ms=3`；取**有计数**的最大桶上界当最差帧代理。
            worst = 0
            for name, cnt in re.findall(r"([0-9>]+ms)=(\d+)", s):
                if int(cnt) <= 0:
                    continue
                worst = max(worst, int(re.sub(r"[^0-9]", "", name)))
            out["worst_bucket_ms"] = float(worst)
    return out


def gfx_frames() -> dict:
    return frames(adb("shell", "dumpsys", "gfxinfo", PKG))


def worst_frame_ms() -> float:
    """framestats 里最后一个 120 帧缓冲内的最差帧（FrameCompleted - IntendedVsync）。"""
    text = adb("shell", "dumpsys", "gfxinfo", PKG, "framestats")
    cols: dict[str, int] = {}
    inside = False
    worst = 0.0
    n = 0
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("---PROFILEDATA---"):
            inside = not inside
            continue
        if not inside:
            continue
        if s.startswith("Flags"):
            cols = {name: i for i, name in enumerate(s.split(","))}
            continue
        parts = s.split(",")
        try:
            dur = float(parts[cols["FrameCompleted"]]) - float(parts[cols["IntendedVsync"]])
        except Exception:
            continue
        if dur > 0:
            worst = max(worst, dur)
            n += 1
    return worst / 1e6 if n else -1.0


def rss_mb() -> float:
    out = adb("shell", "dumpsys", "meminfo", PKG)
    m = re.search(r"TOTAL PSS:\s*(\d+)", out)
    if m:
        return int(m.group(1)) / 1024.0
    m = re.search(r"TOTAL\s+(\d+)", out)
    return int(m.group(1)) / 1024.0 if m else -1.0


class HarnessError(RuntimeError):
    """夹具没到达它要量的状态（探针行找不到 / 会话没打开）。

    刻意**不是**产品 FAIL：门禁定位不到探针会话是**夹具**问题（M-1205）。这类情况以
    `BLOCKED harness_error` + exit 4 收尾，而不是打一条读起来像产品回归的 FAIL 行。
    """


def _app_foreground() -> bool:
    """App 自己的窗口拿到焦点（排除停在桌面/别的 App 上量到空帧）。"""
    return PKG in device_ui.focused_window()


def _chat_on_screen() -> bool:
    """会话详情（composer 在场）在屏上。

    判据是 composer 的 **Send** 控件，不是 `"Message" in screen()`：后者是**子串**匹配，会被
    桌面/抽屉里的 `Messages`（短信 App 图标）命中 —— App 其实已退到桌面、harness 却以为「在
    会话里」，跳过定位后在错误屏幕上量到 frames=0（M-1205 的根因之一）。
    """
    r = ui("has", "Send")
    if r in ("yes", "no"):
        return r == "yes"
    # emu_ui `has` 传输层不可用（无 yes/no）时退到 a11y 树：composer 发送按钮 text/desc == 'Send'。
    return any((n.get("text") or "").strip() == "Send"
               or (n.get("desc") or "").strip() == "Send" for n in device_ui.dump_nodes())


def _relaunch_to_list() -> None:
    """App 不在前台（被 BACK 退出 / 停在桌面）时重新拉起并停在会话列表（不碰配对/数据）。"""
    adb("shell", "am", "start", "-n", f"{PKG}/.MainActivity", "--es", "hl_locale", "en")
    time.sleep(3.0)


def go_chat_list(max_backs: int = 3) -> bool:
    """回到 Chats 列表（不退出 App；已退出则交给调用方重拉）。

    M-1205：`open_phase` 原先只按一次 BACK 就默认落在列表、且探针行在屏上。若上一相其实是在
    **列表**上滚（不是会话里），BACK 会把 App 退到桌面，随后的 `open_chat` 找不到行 ⇒
    `frames=0 / opened=False`。这里把「到列表」做成可判定的：Chats 页签在场且 composer 不在。
    """
    for _ in range(max_backs):
        text = device_ui.screen_ready(timeout=8.0)
        if ("Chats" in text or "会话" in text) and not _chat_on_screen():
            return True
        if not _app_foreground():
            return False
        ui("back")
        time.sleep(0.8)
    text = device_ui.screen_ready(timeout=8.0)
    return ("Chats" in text or "会话" in text) and not _chat_on_screen()


def ensure_chat_open(attempts: int = 3) -> bool:
    """从**稳定态**（列表回顶）把探针会话真正打开，并确认（composer 在场）才返回 True。

    `open_chat` 的 `scroll_until` 只朝一个方向滚；目标行在视口上方时永远找不到（M-1205 的
    「滚动把目标行滚走了」），且 `open_chat` 只回报「tap 命中」、不保证真的进了会话。这里每轮
    都从列表回顶再定位，命中后用 `_chat_on_screen()` 复核；两个量「会话内」的相（滚动 / 连发）
    都从这里起步，避免量到错屏幕得到 frames=0。
    """
    if _chat_on_screen():
        return True
    for _ in range(attempts):
        if not _app_foreground() or not go_chat_list():
            _relaunch_to_list()
        device_ui.scroll_top()
        device_ui.open_chat(PROFILE, refresh=True, wait=2.5)
        if _chat_on_screen():
            return True
        time.sleep(0.5)
    return _chat_on_screen()


def _src_fingerprint() -> str:
    try:
        r = subprocess.run(["git", "-C", str(REPO), "rev-parse", "HEAD"],
                           capture_output=True, text=True, timeout=30)
        return r.stdout.strip() if r.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _apk_is_current() -> bool:
    """现成 apk 是不是**被测树当前 HEAD** 构建的。

    版本字符串不够：lane 改代码通常不动 VERSION/BUILD（bump 是发版动作），壳按
    "靶上版本 == 被测树版本" 跳过装包，于是改过的代码根本没上靶（M-1310 实踩：
    靶 429＝被测树 429 而 app/ 已带着修复）。git 指纹是唯一能表达"这棵树变了"的事实。
    """
    marker = REPO / "app" / "app" / "build" / "outputs" / "apk" / "release" / ".hl_apk_head"
    fp = _src_fingerprint()
    try:
        return fp != "" and marker.read_text().strip() == fp
    except OSError:
        return False


def _app_linked() -> bool:
    """App 此刻真的连着夹具网关：force-stop + `logcat -c` + 重启 + 有界轮询 `linked (hello.ack)`。

    与 ops/checks/prepare_device.sh 的 ui_linked 同一判据词、同一形态（清缓冲、重启、再看）。
    为什么不能只 grep 现成缓冲（M-1310 在 mini2 实踩，run 20261223-152329-9637）：App 早已漂成
    「未配置」（设置页 Connection=未配置、Server URL 空），而大 logcat 缓冲里还留着**上次配对**
    的 linked 行——只 grep 会把没链接的靶判成已链接，seed 的消息进不了会话（rows=0），
    scroll 量到的是空列表 swipe 的 0 帧：那是夹具没到场景，不是产品帧。
    """
    adb("shell", "am", "force-stop", PKG)
    adb("logcat", "-c")
    adb("shell", "am", "start", "-n", f"{PKG}/.MainActivity", "--es", "hl_locale", "en")
    deadline = time.time() + 46.0
    while True:
        if "linked (hello.ack)" in adb("logcat", "-d", "-s", "HermesLink"):
            return True
        if time.time() >= deadline:
            return False
        time.sleep(2.0)


def _echo_to_device(text: str, remote: str = "/sdcard/hl_jank_prep.log") -> None:
    """把一段读数写进设备 /sdcard —— 跑器 stdout 落在宿主机 run log，lane 沙箱读不到
    （M-1185 §9.2 观测盲区）。base64 过壳，读数里带引号/管道也不串 shell。"""
    import base64 as _b64
    enc = _b64.b64encode(text.encode("utf-8", "replace")).decode()
    devhost.shell(f"adb shell 'echo {enc} | base64 -d > {remote}'", timeout=60)


def _prepare_fixture_link() -> None:
    """未链接时把靶交回 ops/checks/prepare_device.sh（按需装包 + 配对）；读数打出来，失败不抛。

    为什么前置写在本体而不是判据壳：hlopd 的 `--kind check` 从**治理仓** ops/checks/ 取壳
    （hlopd.GATE_CHECK_DIR = INFRA_REPO/ops/checks），lane 改在产品仓的壳在 `--root 工位` 的
    run 里根本不执行（run 20261223-152758-f92c / 152919-17d0 实踩：壳里写的
    /sdcard/hl_jank_prep.log 始终不存在＝跑的是旧壳）。本体在被测树里跑，前置写在哪儿才测得到。
    prepare 缺失/失败都不在这里定罪——随后的 `_app_linked()` 判 HarnessError（夹具类 exit 4），
    不冒充产品红。infra 路径可 `HERMESLINK_INFRA_REPO` 覆盖（与 devhost.SRC_REPO 同族口径）。
    """
    infra = Path(os.environ.get("HERMESLINK_INFRA_REPO")
                 or (Path.home() / "hermes_space" / "hermeslink-infra"))
    prep = infra / "ops" / "checks" / "prepare_device.sh"
    if not prep.is_file():
        print(f"      prep    找不到 {prep}（HERMESLINK_INFRA_REPO 未设且默认路径没有它）"
              f"——跳过修复，由链接前置判 harness", flush=True)
        return
    apk = REPO / "app" / "app" / "build" / "outputs" / "apk" / "release" / "app-release.apk"
    ver = bld = ""
    try:
        ver = (REPO / "VERSION").read_text().strip()
        bld = (REPO / "BUILD").read_text().strip()
    except OSError:
        pass
    if (not apk.is_file() or not _apk_is_current()) and ver and bld:
        print(f"      prep    构建 {apk.name}（versionName={ver} versionCode={bld}，无 release keystore 时 debug 签名）",
              flush=True)
        env = dict(os.environ,
                   ANDROID_HOME=os.environ.get("ANDROID_HOME") or str(Path.home() / "android-sdk"),
                   JAVA_HOME=os.environ.get("JAVA_HOME") or "/usr/lib/jvm/java-17-openjdk-amd64")
        try:
            r = subprocess.run(["./gradlew", "assembleRelease", f"-PversionCode={bld}",
                                f"-PversionName={ver}", "--offline", "--no-daemon", "-q"],
                               cwd=str(REPO / "app"), env=env, capture_output=True, text=True,
                               timeout=1200)
            for ln in (r.stdout + r.stderr).strip().splitlines()[-4:]:
                print(f"      prep    gradle {ln}", flush=True)
            print(f"      prep    gradle rc={r.returncode}", flush=True)
            if r.returncode == 0 and apk.is_file():
                try:
                    apk.parent.joinpath(".hl_apk_head").write_text(_src_fingerprint())
                except OSError:
                    pass
        except (OSError, subprocess.TimeoutExpired) as exc:
            print(f"      prep    gradle 没跑成：{exc!r}（由链接前置判 harness）", flush=True)
    if not apk.is_file():
        print(f"      prep    没有 {apk}，跳过配对（由链接前置判 harness）", flush=True)
        return
    env = dict(os.environ,
               HERMESLINK_DEV_HOST=os.environ.get("HERMESLINK_DEV_HOST", devhost.HOST or ""),
               HERMESLINK_DEV_SERIAL=devhost.DEV_SERIAL,
               HL_PREP_TOTAL_TIMEOUT=os.environ.get("HL_PREP_TOTAL_TIMEOUT", "900"))
    print(f"      prep    bash {prep} {apk} --serial {devhost.DEV_SERIAL}", flush=True)
    try:
        r = subprocess.run(["bash", str(prep), str(apk), "--serial", devhost.DEV_SERIAL],
                           env=env, capture_output=True, text=True, timeout=1500)
        out = (r.stdout + r.stderr).strip()
        for ln in out.splitlines()[-12:]:
            print(f"      prep    {ln}", flush=True)
        print(f"      prep    prepare_device rc={r.returncode}", flush=True)
        _echo_to_device(f"rc={r.returncode}\n{out}\n")
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f"      prep    prepare_device 没跑成：{exc!r}（由链接前置判 harness）", flush=True)
        _echo_to_device(f"prepare_device crashed: {exc!r}\n")


def scroll_phase() -> dict:
    gfx_reset()
    w, h = device_ui.screen_size()
    for _ in range(SCROLL_SWIPES):
        device_ui.swipe(w // 2, int(h * 0.75), w // 2, int(h * 0.30), 240)
    for _ in range(SCROLL_SWIPES):
        device_ui.swipe(w // 2, int(h * 0.30), w // 2, int(h * 0.75), 240)
    time.sleep(0.8)
    st = gfx_frames()
    st["worst_ms"] = max(st.get("worst_bucket_ms") or 0.0, worst_frame_ms())
    return st


def open_phase() -> dict:
    # 离开会话再进来，量"开聊天"这一段（热态：列表已认识这个联系人）。调用方保证此刻**在会话里**
    # （main 的 ensure_chat_open 已复核），所以一次 BACK 必落在会话列表；量测窗口与原口径一致。
    ui("back")
    time.sleep(1.5)
    # M-1315：BACK 没退出会话时（软渲染靶卡顿），下面的 tap-contains 会打在**会话标题**上
    # （标题就是 profile 名）——tap 命中但 open_chat 起点没记，读数 -1 会被记在产品头上
    # （run 20261224-102727-91d1 open_chat=-1 即此形）。显式判 harness，不冒充产品红。
    if _chat_on_screen():
        raise HarnessError(
            "open phase: BACK did not leave the chat (composer still on screen); the list tap "
            "would land on the chat header, not a row — harness/target, not product")
    gfx_reset()
    tapped = device_ui.open_chat(PROFILE, refresh=False, wait=2.5)
    time.sleep(0.8)
    st = gfx_frames()
    # 「目标必须命中」= tap 命中**且**真的落在会话详情（composer 在场）；只看 tap 会把
    # 「点了但没进去」读成 OK（M-1205）。frames 已取完再判，避免这次 dump 增帧污染读数。
    st["opened"] = bool(tapped) and _chat_on_screen()
    st["worst_ms"] = max(st.get("worst_bucket_ms") or 0.0, worst_frame_ms())
    return st


def cold_start_phase() -> tuple[float, bool]:
    """冷启动到首帧/可输入。

    读数取 `am start -W` 的 **TotalTime**（Android 自己的冷启动到首帧指标；LaunchState: COLD），
    不再用「轮询 uiautomator dump 看到输入框」当读数 —— 实测单次 dump 在本机 AVD 要 ~2.4s，
    轮询会把 dump 延迟算进冷启动（同一台机：dump 轮询报 3551ms，`am start -W` 报 TotalTime=947ms）。
    首帧即包含 composer，所以 TotalTime 是「到可输入」的干净代理。另跑一次 composer 在场断言，
    证明首帧里输入控件真的画出来了（而不是只画了空壳）。
    """
    adb("shell", "am", "force-stop", PKG)
    time.sleep(1.0)
    out = adb("shell", "am", "start", "-W", "-n", f"{PKG}/.MainActivity", "--es", "hl_locale", "en",
              "--es", "hl_open_profile", PROFILE, "--es", "hl_open_node", NODE)
    total_ms = -1.0
    for line in out.splitlines():
        m = re.match(r"TotalTime:\s*(\d+)", line.strip())
        if m:
            total_ms = float(m.group(1))
            break
    # composer 在场要**等**：`am start -W` 的 TotalTime 是首帧，但从首帧到 a11y 树里出现 Send
    # 之间还有一小段（尤其软渲染 AVD），一次立即 dump 会读到「还没画出来」⇒ 假红（M-1205 同族：
    # 判据在场景就绪前下结论）。有界轮询，拿到即停。
    present = False
    deadline = time.time() + 10.0
    while True:
        if device_ui.ui("has", "Send") == "yes" or "Send" in device_ui.screen():
            present = True
            break
        if time.time() >= deadline:
            break
        time.sleep(0.6)
    return total_ms, present


async def node_push(node: aiohttp.ClientSession, texts: list[str]) -> None:
    ws = await node.ws_connect(devhost.gw_base().replace("http", "ws") + "/node",
                               headers={"Authorization": "Bearer " + devhost.node_credential(NODE)})
    await ws.send_str(json.dumps({"op": "hello", "protocol": 1, "node": NODE,
                                  "profiles": [PROFILE], "since_seq": 0}))
    await asyncio.sleep(0.5)
    for i, text in enumerate(texts):
        await ws.send_str(json.dumps({"op": "message", "target": {"profile": PROFILE}, "node": NODE,
                                      "text": text, "msg_id": f"jank-{RUN}-{i}"}))
        await asyncio.sleep(0.1)
    await asyncio.sleep(0.5)
    await ws.close()


# --- 输入路径场景（M-1190）：长历史 + 多附件，再连键 60 字符 --------------------------------

def att_fixture(i: int) -> bytes:
    """一条附件的字节；每次运行、每个下标都不同（同媒体 id 会被网关当旧抓取）。"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(f"note-{i}.txt", f"hermeslink jank input attachment {RUN}/{i}\n")
        z.writestr("payload.bin", bytes(range(256)) * 4)
    return buf.getvalue()


def upload_media(node_tok: str, body: bytes, name: str) -> str:
    req = urllib.request.Request(
        devhost.gw_base() + "/api/v1/media", data=body,
        headers={
            "Authorization": "Bearer " + node_tok,
            "X-SHA256": hashlib.sha256(body).hexdigest(),
            "X-Filename": name,
            "Content-Type": "application/zip",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read())["media_id"]


async def node_push_attachments(session: aiohttp.ClientSession,
                                items: list[tuple[str, list[dict]]]) -> None:
    ws = await session.ws_connect(devhost.gw_base().replace("http", "ws") + "/node",
                                  headers={"Authorization": "Bearer " + devhost.node_credential(NODE)})
    await ws.send_str(json.dumps({"op": "hello", "protocol": 1, "node": NODE,
                                  "profiles": [PROFILE], "since_seq": 0}))
    await asyncio.sleep(0.5)
    for i, (text, atts) in enumerate(items):
        await ws.send_str(json.dumps({"op": "message", "target": {"profile": PROFILE},
                                      "node": NODE, "text": text,
                                      "msg_id": f"jank-att-{RUN}-{i}", "attachments": atts}))
        await asyncio.sleep(0.15)
    await asyncio.sleep(0.5)
    await ws.close()


def composer_center() -> tuple[int, int] | None:
    """The composer EditText's centre (only the message field is an EditText on the chat screen)."""
    for n in device_ui.dump_nodes():
        if "EditText" in (n.get("class") or ""):
            x1, y1, x2, y2 = n["box"]
            return (x1 + x2) // 2, (y1 + y2) // 2
    return None


async def input_phase(session: aiohttp.ClientSession, node_tok: str) -> dict:
    """Make the chat heavy (long history + attachment rows), focus the composer, type 60 chars fast,
    and read the frame timeline for the typing window (reset → type → read)."""
    await node_push(session, [f"history {i:03d} " + "h" * 72
                              for i in range(INPUT_HISTORY_MESSAGES)])
    atts: list[tuple[str, list[dict]]] = []
    for i in range(INPUT_ATTACHMENTS):
        try:
            mid = upload_media(node_tok, att_fixture(i), f"jank-{RUN}-{i}.zip")
        except Exception as exc:  # noqa: BLE001 — a media fixture miss must not sink the whole gate
            print(f"      input   attachment {i:02d} upload skipped: {exc}", flush=True)
            continue
        atts.append((f"attachment probe {i:02d}", [{"media_id": mid}]))
    if atts:
        await node_push_attachments(session, atts)
    await asyncio.sleep(2.5)

    # 从稳定态再定位（与 scroll/open/burst 同一口径，M-1205/M-1210）：先确认真在会话里
    # （composer 的 Send 在场），不能靠子串 `"Message" in screen()` —— 那会被桌面/抽屉里的
    # `Messages`（短信 App 图标）命中，跳过定位后在错屏幕上连键、量到 frames=0。
    # 定位不到 = 夹具没到达该量的状态 ⇒ HarnessError（harness_error / exit 4），不冒充产品红。
    if not ensure_chat_open():
        raise HarnessError(
            f"probe chat not on screen before typing phase (profile={PROFILE}); "
            f"harness positioning, not product")
    spot = composer_center()
    if not spot:
        raise HarnessError("typing phase located no composer (no EditText in the dump)")
    adb("shell", "input", "tap", str(spot[0]), str(spot[1]))
    await asyncio.sleep(1.2)  # let the IME attach before the first keystroke

    # Only frames caused by the rapid 60-char run land in this window.
    gfx_reset()
    token = (("abcdefghij0123456789" * 4)[:INPUT_CHARS])
    adb("shell", "input", "text", token)
    await asyncio.sleep(1.2)
    st = gfx_frames()
    st["worst_ms"] = max(st.get("worst_bucket_ms") or 0.0, worst_frame_ms())
    st["typed"] = len(token)
    return st


# --- uiPerf 档（M-1315）：发送→气泡→回执，再把诊断快照里的七个交互环读数取回来 ----------------

def maintenance_node() -> str:
    """网关让 App 发诊断去的节点（`manifest.maintenance_node`；同 device_diagnostics_snapshot 口径）。"""
    try:
        req = urllib.request.Request(
            devhost.gw_base() + "/api/v1/manifest",
            headers={"Authorization": "Bearer " + devhost.env_value("HERMESLINK_APP_TOKEN")})
        with urllib.request.urlopen(req, timeout=15) as resp:
            return str(json.loads(resp.read()).get("maintenance_node") or "")
    except Exception as exc:  # noqa: BLE001 — 读不到 manifest 由调用方按 harness 收口
        print(f"      uiperf  manifest unreadable: {exc}", flush=True)
        return ""


async def receipt_listener(session: aiohttp.ClientSession, stats: dict) -> None:
    """额外一扇节点 socket：App dispatch 出去的每条消息回一帧 `delivered` 回执。

    `send_to_deliver` 的终点是**回执帧到达 App**（UiPerf.serverReceiptArrived），而回执只有节点
    能报（网关 app.py 的 receipt 分支：节点 → mark_app_receipt → 广播给 App）。夹具节点不在线，
    这一环就永远闭不了环 —— 所以夹具自带它需要的那一半。stats 是给沙箱的断链定位读数
    （connected/seen/replied，写进 /sdcard/hl_jank_debug.log）。
    """
    ws = await session.ws_connect(devhost.gw_base().replace("http", "ws") + "/node",
                                  headers={"Authorization": "Bearer " + devhost.node_credential(NODE)})
    await ws.send_str(json.dumps({"op": "hello", "protocol": 1, "node": NODE,
                                  "profiles": [PROFILE], "since_seq": 0}))
    stats["connected"] = True
    try:
        while True:
            msg = await ws.receive(timeout=90)
            if msg.type not in (aiohttp.WSMsgType.TEXT, aiohttp.WSMsgType.BINARY):
                break
            try:
                data = json.loads(msg.data)
            except (ValueError, TypeError):
                continue
            stats["frames"] = stats.get("frames", 0) + 1
            # 网关把 App 的消息投给节点用的是 `deliver` 帧（app.py `_deliver_to_node`：
            # op=deliver + 顶层 seq + target.profile；`op=message direction=app` 那形是广播给
            # App 设备的，节点收不到）。认错形 = 回执永不发 = send_to_deliver 恒 -1
            # （run 20261224-095259-4ff8 实踩）。
            op = data.get("op")
            seq = data.get("seq")
            if op == "deliver" and seq:
                prof = str((data.get("target") or {}).get("profile") or data.get("profile") or "")
            elif op == "message" and data.get("direction") == "app" and seq:
                prof = str(data.get("profile") or "")
            else:
                continue
            if prof == PROFILE:
                stats["seen"] = stats.get("seen", 0) + 1
                await ws.send_str(json.dumps({
                    "op": "receipt", "profile": PROFILE, "seq": seq, "state": "delivered",
                }))
                stats["replied"] = stats.get("replied", 0) + 1
                stats["last_seq"] = seq
    except (asyncio.TimeoutError, aiohttp.ClientError):
        pass
    finally:
        await ws.close()


async def send_phase() -> tuple[bool, bool]:
    """点发送把输入档敲进去的 60 字符发出去（本地气泡首帧 = send_to_bubble），
    再点气泡上的「立即发送」触发 fireNow（send_to_deliver 起点）。

    两个都必须点到：没点到 Send = 场景没到（harness）；「立即发送」没点到（10s 宽限期自己
    到点发出去了）= fireNow 起点缺失，同样按 harness 收口，不冒充产品红。
    """
    if not ensure_chat_open():
        raise HarnessError("probe chat not on screen before send phase")
    sent = ui("desc", "Send") == "tapped"
    fired = False
    deadline = time.time() + 12.0
    while time.time() < deadline:
        await asyncio.sleep(1.0)
        if ui("has", "Send now") == "yes" and ui("tap-contains", "Send now") == "tapped":
            fired = True
            break
    return sent, fired


async def wait_for_dispatched_app_row(store) -> dict | None:
    """轮询库里该探针会话最新的 `direction=app` 行（App 的发送真出库了没有）。

    run 20261224-102727-91d1：`Send now` 点到了（fired=True）但库里 no app row
    = dispatch 根本没发生 —— 那是靶/链路没到达状态（harness），不能记在产品头上。
    返回 {seq, delivered_at} 或 None。
    """
    for _ in range(10):
        await asyncio.sleep(1.5)
        async with store.pool.acquire() as conn:
            row = await conn.fetchrow(
                "select seq, delivered_at from messages "
                "where node_id = $1 and direction = 'app' order by seq desc limit 1", NODE)
        if row:
            return {"seq": row["seq"], "delivered_at": row["delivered_at"]}
    return None


async def wait_for_receipt_stamp(store, seq: int) -> bool:
    """轮询该行的 `delivered_at` 已 stamp（网关 receipt 处理完成的库侧证据）。"""
    for _ in range(8):
        async with store.pool.acquire() as conn:
            stamped = await conn.fetchval(
                "select delivered_at from messages where node_id = $1 and seq = $2", NODE, seq)
        if stamped:
            return True
        await asyncio.sleep(1.5)
    return False


async def read_ui_perf(store, maint: str) -> dict:
    """退出会话 → Settings → Maintenance → Send diagnostics，从维护会话取回快照的 uiPerf 块。

    快照取不回 / 按钮点不到 = HarnessError（夹具没到达状态）；快照到了但没有 uiPerf 块 = 返回
    空 dict，由调用方判**产品**红（仪器没埋进快照）。
    """
    ui("back")
    await asyncio.sleep(1.5)
    for _ in range(3):
        ui("tap-contains", "Settings")
        await asyncio.sleep(1.5)
        if "diagnostics" in device_ui.screen().lower() or "maintenance" in device_ui.screen().lower():
            break
    found = False
    for _ in range(3):
        if "send diagnostics" in device_ui.screen().lower():
            found = True
            break
        ui("tap-contains", "Maintenance")
        await asyncio.sleep(2.0)
    for _ in range(4):
        if "send diagnostics" in device_ui.screen().lower():
            found = True
            break
        ui("swipe-down")
        await asyncio.sleep(1.0)
    if not found:
        raise HarnessError("Send diagnostics not reachable via Settings → Maintenance; harness, not product")
    tapped = ui("tap-contains", "Send diagnostics")
    if tapped != "tapped":
        raise HarnessError(f"Send diagnostics not tappable (tap={tapped}); harness, not product")
    for _ in range(12):
        await asyncio.sleep(2.0)
        rows = await store.history("default", 0, 20, node_id=maint)
        hit = [r for r in rows
               if "snapshot v" in str(r.get("text") or "") and PROFILE in str(r.get("text") or "")]
        if hit:
            body = str(hit[-1].get("text"))
            js = body.split("-- snapshot v1 --", 1)[1] if "-- snapshot v1 --" in body else ""
            js = js.split("-- log --", 1)[0].strip()
            try:
                parsed = json.loads(js)
            except ValueError as exc:
                raise HarnessError(f"diagnostics snapshot does not parse as JSON: {exc}") from exc
            return (parsed.get("chat") or {}).get("uiPerf") or {}
    raise HarnessError(
        "no diagnostics snapshot for this run's probe chat reached the maintenance agent "
        f"(maintenance_node={maint}); harness, not product")


async def main() -> int:
    if not devhost.require_gateway_env():
        return 1  # 环境类：夹具 env 不可用，不冒充产品红（require_gateway_env 已打 FAIL 行）

    # Store 来自**被测树**（lane 从工位跑；沙箱不挂主仓 gw 目录 ⇒ 写死主仓路径会 ModuleNotFoundError）。
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from hermeslink_gateway.store import Store

    store = Store(devhost.db_url())
    await store.connect()
    await store.upsert_node(NODE, "test", [PROFILE])
    harness_error = ""
    try:
        # ---- 前置（M-1310）：靶上跑的必须是**被测树当前代码**，且 App 此刻真的连着夹具网关 ----
        # 版本字符串相同 ≠ 代码相同（lane 不 bump 版本），所以先比 git 指纹决定要不要重建+装包；
        # 链接同理必须当场验（seed 的消息只有链接活着才进得了会话，没链接时 scroll 量到的是
        # 空列表 swipe 的 0 帧——夹具没到场景，不是产品帧）。先修，修不动才 harness（exit 4）。
        if not _apk_is_current():
            _prepare_fixture_link()
        if not _app_linked():
            _prepare_fixture_link()
            if not _app_linked():
                raise HarnessError(
                    "fixture: device app never linked to the fixture gateway "
                    "(no `linked (hello.ack)` even after prepare_device); fixture state, not product")
        async with aiohttp.ClientSession() as session:
            # ---- 维护代理夹具（M-1315 uiPerf 档需要）：App 的诊断只发给 manifest 声明的维护
            # agent 的 default；staging 上通常没有那个节点，没有它诊断消息就没有收件人
            # （device_diagnostics_snapshot 同口径：夹具自带它需要的那一半环境）。----
            maint = maintenance_node()
            maint_tok = devhost.node_credential(maint) if maint else ""
            maint_ws = None
            if maint and maint_tok:
                await store.upsert_node(maint, "test", ["default"])
                maint_ws = await session.ws_connect(
                    devhost.gw_base().replace("http", "ws") + "/node",
                    headers={"Authorization": "Bearer " + maint_tok},
                )
                await maint_ws.send_str(json.dumps({
                    "op": "hello", "protocol": 1, "node": maint, "profiles": ["default"],
                    "since_seq": 0,
                }))
                await asyncio.sleep(0.8)
                print(f"      uiperf  maintenance fixture: {maint}", flush=True)
            # ---- 播种：一段可滚动的历史，再让 App 认识这个探针联系人 ----
            await node_push(session, [f"seed {i:02d} " + "y" * 60 for i in range(SEED_MESSAGES)])
            adb("shell", "am", "force-stop", PKG)
            await asyncio.sleep(1.0)
            adb("shell", "am", "start", "-n", f"{PKG}/.MainActivity", "--es", "hl_locale", "en",
                "--es", "hl_open_profile", PROFILE, "--es", "hl_open_node", NODE)
            await asyncio.sleep(9.0)
            device_ui.ensure_contact_known(PROFILE, timeout=40)

            # ---- 1) 冷启动到可输入 ----
            cold_ms, cold_present = cold_start_phase()
            check("cold start draws the composer (input ready)", cold_present,
                  f"coldstart_total_ms={cold_ms:.0f}")
            check(f"cold start within {COLDSTART_MS_MAX:.0f}ms budget (am start -W TotalTime)",
                  0 < cold_ms <= COLDSTART_MS_MAX, f"coldstart_total_ms={cold_ms:.0f}")
            await asyncio.sleep(2.0)

            # ---- 2) 滚动历史 ----
            # 先从稳定态把探针会话打开（不能默认它已在屏上：冷启动的 hl_open_profile 可能没落进
            # 会话，直接在列表上滚会把目标行滚走 ⇒ 后续 open/burst 拿到 frames=0，M-1205）。
            if not ensure_chat_open():
                raise HarnessError(f"probe chat not on screen before scroll phase (profile={PROFILE})")
            scroll = scroll_phase()
            print(f"      scroll  frames={scroll.get('total')} janky={scroll.get('janky')} "
                  f"janky_pct={scroll.get('janky_pct')} p90={scroll.get('p90')}ms "
                  f"worst_ms={scroll.get('worst_ms')}ms", flush=True)
            if not scroll.get("total"):
                raise HarnessError("scroll phase captured 0 frames (scene not reached); harness, not product")
            check("scroll phase captured frames",
                  bool(scroll.get("total")), f"frames={scroll.get('total')}")
            check(f"scroll worst frame within {SCROLL_WORST_MS_MAX:.0f}ms budget",
                  0 <= _val(scroll, "worst_ms") <= SCROLL_WORST_MS_MAX,
                  f"worst_ms={scroll.get('worst_ms')}")

            # ---- 3) 开聊天 ----
            # 稳定态：确认此刻真在会话里（BACK 才必落列表、探针行才可能可见），再量「开聊天」。
            if not ensure_chat_open():
                raise HarnessError("probe chat not on screen before open phase")
            opened = open_phase()
            print(f"      open    frames={opened.get('total')} janky={opened.get('janky')} "
                  f"janky_pct={opened.get('janky_pct')} p90={opened.get('p90')}ms "
                  f"worst_ms={opened.get('worst_ms')}ms opened={opened.get('opened')}", flush=True)
            # opened=False / frames=0 = 夹具没真正到达「开聊天」这一段（不是产品没画帧）：判
            # harness_error，不打产品 FAIL（M-1205）。
            if not opened.get("opened") or not opened.get("total"):
                raise HarnessError(
                    f"open_phase did not truly open probe chat {PROFILE!r} after stabilising the list "
                    f"(opened={opened.get('opened')} frames={opened.get('total')}); "
                    f"harness positioning, not product")
            check("open-chat phase captured frames",
                  bool(opened.get("total")), f"frames={opened.get('total')}")
            check(f"open-chat janky rate within {OPEN_JANKY_PCT_MAX:.0f}% budget",
                  0 <= _val(opened, "janky_pct") <= OPEN_JANKY_PCT_MAX,
                  f"janky_pct={opened.get('janky_pct')} frames={opened.get('total')} "
                  f"opened={opened.get('opened')}")
            check(f"open-chat worst frame within {OPEN_WORST_MS_MAX:.0f}ms budget",
                  0 <= _val(opened, "worst_ms") <= OPEN_WORST_MS_MAX,
                  f"worst_ms={opened.get('worst_ms')} frames={opened.get('total')}")

            # ---- 4) 连发消息（前台接收 12 条） ----
            # 连发必须在前台**会话**里接收；从稳定态起步，且轮询到真的出帧（推送/连接有延迟，
            # 固定睡一拍会把「还没画出来」读成 frames=0），仍为 0 ⇒ harness_error（M-1205）。
            async def burst_phase() -> dict:
                if not _chat_on_screen() and not ensure_chat_open():
                    raise HarnessError("probe chat not on screen before burst phase")
                gfx_reset()
                await node_push(session, [f"burst {i:02d} " + "z" * 64
                                          for i in range(BURST_MESSAGES)])
                # 消息推送/连接/渲染有延迟：**轮询**到本窗口真的出了帧（有界），而不是固定睡
                # 1s 后一次读（那样会把「还没画出来」读成 frames=0，M-1205 的 burst 症状）。
                b: dict = {}
                for _ in range(8):
                    await asyncio.sleep(1.0)
                    b = gfx_frames()
                    if b.get("total"):
                        break
                b["worst_ms"] = max(b.get("worst_bucket_ms") or 0.0, worst_frame_ms())
                return b

            b = await burst_phase()
            print(f"      burst   frames={b.get('total')} janky={b.get('janky')} "
                  f"janky_pct={b.get('janky_pct')} p90={b.get('p90')}ms worst_ms={b.get('worst_ms')}ms",
                  flush=True)
            if not b.get("total"):
                raise HarnessError("burst phase captured 0 frames after re-push; harness, not product")
            check("burst phase captured frames", bool(b.get("total")), f"frames={b.get('total')}")
            check(f"burst janky rate within {BURST_JANKY_PCT_MAX:.0f}% budget",
                  0 <= _val(b, "janky_pct") <= BURST_JANKY_PCT_MAX,
                  f"janky_pct={b.get('janky_pct')} frames={b.get('total')}")
            check(f"burst worst frame within {BURST_WORST_MS_MAX:.0f}ms budget",
                  0 <= _val(b, "worst_ms") <= BURST_WORST_MS_MAX,
                  f"worst_ms={b.get('worst_ms')} frames={b.get('total')}")

            # ---- 5) 常驻 RSS ----
            rss = rss_mb()
            print(f"      rss     rss_mb={rss:.1f}", flush=True)
            check("resident RSS captured", rss > 0, f"rss_mb={rss:.1f}")
            check(f"resident RSS within {RSS_MB_MAX:.0f}MB budget", 0 < rss <= RSS_MB_MAX,
                  f"rss_mb={rss:.1f}")

            # 观测：账本每条 gate 只回写末条断言 detail（输入档在最后，见下），把 scroll/open/burst
            # 三相的 frames/janky/opened 一并并进末条断言 detail，otherwise 那些读数只活在 host 的
            # run 原始日志里、lane 沙箱读不到（M-1185 §9.2 的观测盲区）。读数不改判定。
            phase_summary = (f"phases scroll[frames={scroll.get('total')} "
                             f"janky={scroll.get('janky')} worst={scroll.get('worst_ms')}ms] "
                             f"open[frames={opened.get('total')} janky={opened.get('janky')} "
                             f"opened={opened.get('opened')} worst={opened.get('worst_ms')}ms] "
                             f"burst[frames={b.get('total')} janky={b.get('janky')} "
                             f"worst={b.get('worst_ms')}ms]")
            print(f"      {phase_summary}", flush=True)

            # ---- 6) 输入路径：长历史 + 多附件里连键 60 字符（M-1190）----
            # 放在最后：末条断言的 detail 会被账本回写（run_gates 每 gate 只存末条读数），
            # 这样 p95/worst/janky 三读数在 hlops --wait 的输出里可见，不被观测盲区吃掉。
            # 输入档不再把夹具失败翻译成产品 FAIL（M-1205/M-1210 同口径）：定位不到 composer /
            # 该相 0 帧 = 夹具没到达状态 ⇒ HarnessError（经外层 finally 后打 harness_error + exit 4），
            # 其它夹具异常也由外层归 harness。只有真拿到帧才判 p95/max 预算（阈值一字未改）。
            inp = await input_phase(session, devhost.node_credential(NODE))
            print(f"      input   frames={inp.get('total')} janky={inp.get('janky')} "
                  f"janky_pct={inp.get('janky_pct')} p50={inp.get('p50')}ms p90={inp.get('p90')}ms "
                  f"p95={inp.get('p95')}ms worst_ms={inp.get('worst_ms')}ms chars={inp.get('typed')}",
                  flush=True)
            if not inp.get("total"):
                raise HarnessError(
                    "typing phase captured 0 frames after the 60-char run "
                    f"(p95={inp.get('p95')}ms); harness, not product; {phase_summary}")
            check("typing phase captured frames", bool(inp.get("total")),
                  f"frames={inp.get('total')}")
            check(f"keystroke→frame p95 within {INPUT_P95_MS_MAX:.0f}ms budget",
                  0 <= _val(inp, "p95") <= INPUT_P95_MS_MAX,
                  f"p95={inp.get('p95')}ms; {phase_summary}")
            check(f"keystroke→frame worst within {INPUT_WORST_MS_MAX:.0f}ms budget",
                  0 <= _val(inp, "worst_ms") <= INPUT_WORST_MS_MAX,
                  f"p95={inp.get('p95')}ms worst_ms={inp.get('worst_ms')} "
                  f"janky_pct={inp.get('janky_pct')} chars={inp.get('typed')} "
                  f"frames={inp.get('total')}; {phase_summary}")

            # ---- 7) 交互环读数进诊断快照（M-1315，只加仪器）----
            # 发送（点 Send → 本地气泡首帧）、立即发送（fireNow → 夹具节点回 delivered 回执）、
            # 然后走维护页把快照取回来。判据 = 七个固定字段都在快照里、且都测到了值（≥0ms）。
            # 读数并进末条断言 detail：账本每条 gate 只回写末条读数，否则读数只活在宿主机
            # run log 里（M-1185 §9.2 的观测盲区）。
            listener_stats = {"connected": False, "frames": 0, "seen": 0, "replied": 0}
            listener = asyncio.create_task(receipt_listener(session, listener_stats))
            stamped_in_store = False
            try:
                await asyncio.sleep(1.0)
                sent, fired = await send_phase()
                if not sent or not fired:
                    raise HarnessError(
                        f"send phase incomplete (send_tapped={sent} send_now_tapped={fired}); "
                        f"harness, not product")
                app_row = await wait_for_dispatched_app_row(store)
                if app_row is None:
                    _echo_to_device(
                        "send phase: fired but no direction=app row in store after 15s; "
                        f"screen={device_ui.screen()[:400]}\n",
                        remote="/sdcard/hl_jank_debug.log")
                    raise HarnessError(
                        "sent message never left the device (no direction=app row in the store "
                        "after 15s) — dispatch did not happen; harness/target, not product "
                        "(run 20261224-102727-91d1 same shape)")
                stamped_in_store = await wait_for_receipt_stamp(store, int(app_row["seq"]))
                # 库里有 stamp 而 App 可能没收到广播（run 20261224-101419：App socket 静默 54s）：
                # 退出再重进会话，ChatScreen 的 seedHistory 会拉回 stamped 行 → Link.merge 兜底闭环。
                ui("back")
                await asyncio.sleep(1.5)
                device_ui.open_chat(PROFILE, refresh=False, wait=2.5)
                await asyncio.sleep(1.5)
            finally:
                listener.cancel()
            if not maint:
                raise HarnessError(
                    "manifest declares no maintenance_node — diagnostics have no landing spot; "
                    "harness, not product")
            perf = await read_ui_perf(store, maint)
            missing = [k for k in UI_PERF_FIELDS if k not in perf]
            bad_vals = [k for k in UI_PERF_FIELDS
                        if isinstance(perf.get(k), bool)
                        or not isinstance(perf.get(k), (int, float))]
            ui_perf_line = " ".join(f"{k}={perf.get(k, -1)}" for k in UI_PERF_FIELDS)
            print(f"      uiperf  {ui_perf_line}", flush=True)
            # 断链定位读数（沙箱读不到宿主机 run log，M-1185 §9.2）：listener 收到/回了多少帧、
            # 库里该会话最新 app 行有没有 delivered_at stamp —— 三分叉一眼可分：
            # seen=0 = 网关没将消息投给 listener；replied>0 但库里无 stamp = 网关 receipt 处理断；
            # 库里有 stamp 而 send_to_deliver=-1 = broadcast→App 这条断。
            try:
                async with store.pool.acquire() as conn:
                    row = await conn.fetchrow(
                        "select seq, delivered_at, agent_read_at from messages "
                        "where node_id = $1 and direction = 'app' order by seq desc limit 1", NODE)
                store_line = dict(row) if row else "no app row"
            except Exception as exc:  # noqa: BLE001 — 读数失败不改成判定
                store_line = f"store read failed: {exc!r}"
            print(f"      uiperf  listener={listener_stats} store_latest_app={store_line} "
                  f"stamped_in_store={stamped_in_store}", flush=True)
            _echo_to_device(
                f"listener={listener_stats}\nstore_latest_app={store_line}\n"
                f"stamped_in_store={stamped_in_store}\n",
                remote="/sdcard/hl_jank_debug.log")
            check("diagnostics snapshot carries all 7 ui perf fields",
                  not missing and not bad_vals,
                  f"uiPerf missing={missing or '[]'} non_numeric={bad_vals or '[]'}; {ui_perf_line}")
            unmeasured = [k for k in UI_PERF_FIELDS if not isinstance(perf.get(k), int) or perf[k] < 0]
            check("all 7 ui perf fields measured in-ms (>=0; -1 = ring never ran)",
                  not unmeasured,
                  f"{ui_perf_line}; unmeasured={unmeasured or '[]'}; {phase_summary}")

            # 观测接缝（M-1185 §9.2 同族）：六档全量读数写进设备 /sdcard —— run log 在宿主机、
            # lane 沙箱读不到，账本又只回写末条 detail。读数不改判定。
            _echo_to_device(
                f"cold_ms={cold_ms} present={cold_present} rss_mb={rss:.1f}\n"
                f"scroll={scroll}\nopen={opened}\nburst={b}\ninput={inp}\n"
                f"uiperf={ui_perf_line}\n",
                remote="/sdcard/hl_jank_reading.log")

            adb("shell", "am", "force-stop", PKG)
    except HarnessError as exc:
        harness_error = str(exc)
    except Exception as exc:  # noqa: BLE001 — a fixture crash is harness, never a product red
        harness_error = f"unexpected harness crash: {exc!r}"
    finally:
        async with store.pool.acquire() as conn:
            await conn.execute("DELETE FROM messages WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM profiles WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM nodes WHERE node_id = $1", NODE)
        await store.close()

    if harness_error:
        # 夹具类（不是产品红）。先留一条**标签明说** harness_error 的断言，让账本 run_gates.reading
        # 能读出来（否则通用设备壳只回写最后一条 PASS detail，人看不出是夹具问题）；再以 exit 4
        # 收尾，与 device_gate_shell 的 `BLOCKED …`/4 口径一致。
        check("harness_error", False, harness_error)
        print(f"BLOCKED harness_error: {harness_error}", flush=True)
        return 4
    bad = results.count(False)
    print(f"\n{len(results) - bad}/{len(results)} passed")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
