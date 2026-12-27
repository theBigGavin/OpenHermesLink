#!/usr/bin/env python3
"""设备门禁的传输层：**设备在哪台机器上**。

以前 35 个门禁各自写一份 `HOST = "<user>@<tailscale-ip>"` 并 ssh 过去执行 adb。那台机器（devbox）
自 2026-10-25 13:08 起 tailnet 掉线；本机在 2026-10-26 04:11 拿到 `/dev/kvm` 后，模拟器 `hl34`
直接跑在本机（boot≈40s，`adb devices` 有 `emulator-5554`）。所以「设备在哪」是**一个环境事实**，
不是 35 份常量——改一处，全部门禁跟着走。真源是 `ops/device_host.conf`（见 `_default_device_host()`），
本模块是唯一读它的传输层，调用者不必各自兜底。

    HERMESLINK_DEV_HOST=                # 显式空串=强制本机（$HOME/android-sdk/platform-tools/adb）
    HERMESLINK_DEV_HOST=gavin@1.2.3.4   # 远端：命令经 ssh 在那边执行；远端目录布局要与本机一致
    （两者都没设）                       # ops/checks/target_registry.tsv priority 最小的靶（与
                                        # ops/dev.sh / env_facts.sh:ef_host 同源）；表缺才回
                                        # ops/device_host.conf 第一条非注释行；空=本机 AVD
    HERMESLINK_DEV_SERIAL=emulator-5554 # 设备序列号：宿主上同时挂着多台设备（真机 + 模拟器）时，
                                        # 不带 -s/ANDROID_SERIAL 的 adb 直接 "more than one
                                        # device/emulator" 且 stdout 为空，整轮门禁读不到界面
                                        # （2026-11-11 实测 m1：真机 + emulator-5554 并存，
                                        # uiautomator dump 返回空 → "<no parseable dump>"）。

远端模式保留，是为了将来换宿主时不用再改代码：远端只需要有同样的 `~/android-sdk` 与 `/tmp/emu_ui.py`。
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

def _shard_target_host():
    """跑器给的**池清单**（`HL_DEVICE_SHARD_TARGETS`，`--dev-targets` 透传）里第一台的宿主。

    返回 `None` = 没指定 / 没命中（调用方回落到 conf）；返回 `""` = 命中且是**本机**靶
    （`<local>`，与 `HERMESLINK_DEV_HOST=""` 同义）—— 两者必须分得开，否则「命中本机」会被
    误当成「没命中」再回落到 conf 的默认远端靶。

    为什么要有这一层（M-811 的续，2026-12-12 实测）：`device_typewriter` /
    `device_typing_under_load` / `device_unread_pill` / `device_withdraw_image` 等用的 ops 壳是
    通用 M-440 模板，**没有** source `device_gate_shell.sh`，于是 `device_gate_resolve` 的池选择
    （`hlops run --dev-targets` / `--dev-pool` 透传的 `HL_DEVICE_SHARD_TARGETS` / `HL_DEVICE_POOL`）
    到不了本体：走 `device_gate_main` 的门禁跑在**池选靶**，这 4 道却经本模块兜底读
    `ops/device_host.conf` 默认靶 —— 同一条 `--kind check` run 里读数、断言打在不同设备上
    （现场：`HL_DEVICE_SHARD_TARGETS=mini2-avd` 时本模块仍回 `gavin@m1`）。
    这里把跑器给的池清单也当兜底真源：命中即按 `ops/checks/target_registry.tsv` 的 id→host 解析；
    未指定 / 读不到 / `<local>`（本机）一律回落到 conf（老行为不变）。
    """
    ids = os.environ.get("HL_DEVICE_SHARD_TARGETS", "").strip()
    if not ids:
        return None
    first = ids.split(",")[0].strip()
    if not first:
        return None
    reg = Path(os.environ.get(
        "HL_TARGET_REGISTRY",
        str(Path.home() / "hermes_space" / "hermeslink-infra" / "ops" / "checks"
            / "target_registry.tsv")))
    try:
        for line in reg.read_text().splitlines():
            if not line or line.startswith("#"):
                continue
            cols = line.split("\t")
            if len(cols) >= 3 and cols[0].strip() == first:
                host = cols[1].strip()
                return "" if host in ("<local>", "-") else host
    except OSError:
        pass
    return None


def _registry_rows_by_priority() -> list[tuple[int, str, str, str]]:
    """注册表数据行 `(priority, id, host, serial)` 按 priority 升序（缺/坏 priority 记 999）。

    与 `ops/lib/env_facts.sh` 的 `ef_registry_rows_pri` 同一口径（priority = 第 10 列，1 最高）。
    这是「设备靶在哪」的**默认**真源 —— `ops/device_host.conf` 自述只是**兜底值**，正常路径由
    `ops/dev.sh`（与 `ef_target_row ""`）按本表 priority 挑靶。本模块过去只看 conf 那一行，
    于是同一台机器上「env_facts 挑 mini2、devhost 回 gavin@m1」两个默认各说各话。
    """
    reg = Path(os.environ.get(
        "HL_TARGET_REGISTRY",
        str(Path.home() / "hermes_space" / "hermeslink-infra" / "ops" / "checks"
            / "target_registry.tsv")))
    rows: list[tuple[int, str, str, str]] = []
    try:
        for line in reg.read_text().splitlines():
            if not line or line.startswith("#"):
                continue
            cols = line.split("\t")
            if len(cols) < 3 or not cols[0].strip() or not cols[2].strip():
                continue
            try:
                pri = int(cols[9]) if len(cols) > 9 and cols[9].strip() else 999
            except ValueError:
                pri = 999
            rows.append((pri, cols[0].strip(), cols[1].strip(), cols[2].strip()))
    except OSError:
        return []
    return sorted(rows, key=lambda r: r[0])


def _registry_default() -> tuple[str, str] | None:
    """注册表里 priority 最小的一条 `(host, serial)`；`<local>`/`-` → host=""（本机）；无表 → None。

    这是 `ops/dev.sh` 与 `ops/lib/env_facts.sh` 的 `ef_host`/`ef_target_row ""` 用的**同一个默认**。
    修前本模块只读 `ops/device_host.conf`，两台各挑一台（2026-12-12 实测：`env_facts.sh host`
    返回 `mini2`（靶 App 0.7.102），本模块回 `gavin@m1`（靶 App **0.1.0** 桩）⇒ device_stop_button
    等 M-440 模板壳的门禁打在一台**没装真 App** 的靶上，逐条报成产品红）。conf 仍是兜底（表缺时用）。
    """
    rows = _registry_rows_by_priority()
    if not rows:
        return None
    _pri, _id, host, serial = rows[0]
    return ("" if host in ("<local>", "-") else host), serial


def _default_device_host() -> str:
    """设备宿主：显式 $HERMESLINK_DEV_HOST（含空串=强制本机）> 跑器池清单
    （`HL_DEVICE_SHARD_TARGETS`）> 注册表 priority 最小的靶（`ef_host`/`dev.sh` 的同一默认）
    > ops/device_host.conf 第一条非注释行 > 空（本机 AVD）。

    这**不是**第二份真源：任何经本模块驱动设备的入口，都必须对「靶在哪」给出**同一个答案**
    （W-398：跑器/入口壳必须问门禁问的同一个模块，不许各带一份默认）。默认的真源是注册表
    `ops/checks/target_registry.tsv` 的 priority 列（与 `ops/dev.sh`、`ef_host` 同源）；
    `ops/device_host.conf` 只是它缺行时的**兜底值**（该文件自己这么写）。`HL_DEVICE_HOST_CONF`
    覆盖 conf 路径，`HL_TARGET_REGISTRY` 覆盖注册表路径。

    为什么兜底收到**这一层**（M-811，2026-12-08 实测）：治理仓事故恢复（cd91244）重生成的一批
    `ops/checks/device_*.sh` 用了通用 M-440 模板，**没有** source device_gate_shell.sh、也没把靶
    兜进环境变量；于是 hlopd `--kind check` 跑这些门禁时本模块 `HOST=""` → 静默落回本机 adb →
    本机没有设备 → 导入期的 `_check_serial_once()` 秒级抛 ToolError → 门禁 `fails=1`（读数像产品红，
    实为「靶在哪」没解析出来）。同批 device_catchup_poll / device_chat_dates / device_choice_card /
    device_client_at_order / device_composer_typing / device_keyboard_scroll … 全是这个形状（1–3s、
    `fails=1`、无靶标注）。显式设空串仍=强制本机（保留让 adb 自己报错）。
    """
    if "HERMESLINK_DEV_HOST" in os.environ:
        return os.environ["HERMESLINK_DEV_HOST"].strip()
    shard = _shard_target_host()
    if shard is not None:
        return shard
    reg = _registry_default()
    if reg is not None:
        return reg[0]
    conf = Path(os.environ.get(
        "HL_DEVICE_HOST_CONF",
        str(Path.home() / "hermes_space" / "hermeslink-infra" / "ops" / "device_host.conf")))
    try:
        for line in conf.read_text().splitlines():
            s = line.split("#", 1)[0].strip()
            if s:
                return s.split()[0]
    except OSError:
        pass
    return ""


HOST = _default_device_host()
# 与 HOST 取**同一台**靶的 serial（同一份注册表 priority 默认）。分开取会让 host 换成 mini2、
# serial 还指着别的串 → `adb -s <错串>` 静默失败/报 ToolError，读起来又像产品红。
_REGISTRY_DEFAULT = _registry_default()


def _default_serial() -> str:
    """默认设备序列号：显式 HERMESLINK_DEV_SERIAL/ANDROID_SERIAL > 注册表 priority 最小那条的 serial
    > "emulator-5554"。与 `_default_device_host()` 同源，保证 host/serial 是同一台靶。"""
    for key in ("HERMESLINK_DEV_SERIAL", "ANDROID_SERIAL"):
        v = os.environ.get(key, "").strip()
        if v:
            return v
    if _REGISTRY_DEFAULT is not None:
        return _REGISTRY_DEFAULT[1]
    return "emulator-5554"


# 远端宿主上可能同时插着真机与模拟器（m1 实测：`320525051836` + `emulator-5554`）。不指定设备时
# adb 报 "more than one device/emulator"，被 shell() 吞成空串，下游读成"设备掉线/属性读不到"——
# 正是那类假红。所以远端每条命令都先选设备。显式设空串表示不注入（保留让 adb 自己报错的行为）。
REMOTE_SERIAL = _default_serial()
REMOTE_SERIAL_EXPORT = f"export ANDROID_SERIAL={REMOTE_SERIAL}; " if REMOTE_SERIAL else ""

# 设备侧命令大多自己会 `export PATH=$HOME/android-sdk/platform-tools:$PATH`，但有一批（例如
# `cd /tmp && python3 emu_ui.py …`）不会 —— emu_ui.py 内部还要调 adb。所以本机模式下由这里垫一层。
# 必须用 Python 展开 `~`：`export PATH="~/x:$PATH"` 在双引号里**不**做波浪号展开，PATH 就成了
# 字面量 `~/x`，adb 照样找不到（实测：device_settings_ime 因此 screen=[]）。
ADB_BIN = os.path.expanduser(os.environ.get("HERMESLINK_ADB_DIR", "~/android-sdk/platform-tools"))
EMU_BIN = os.path.expanduser(os.environ.get("HERMESLINK_EMULATOR_DIR", "~/android-sdk/emulator"))
PATH_EXPORT = f'export PATH="{ADB_BIN}:{EMU_BIN}:$PATH"; '
# 远端（HERMESLINK_DEV_HOST 非空）怎么找 adb：**不硬编码「远端 SDK 在哪」、也不依赖远端非交互
# shell 的 PATH** —— macOS 上 adb 在 ~/Library/Android/sdk/platform-tools，而非交互 ssh 的 PATH
# 里没有它（M-485 现场：裸 `adb devices` 恒空 → 跑器判「没设备」拒跑，同刻 prepare_device 说就绪）。
# 口径与治理侧唯一入口 `ops/lib/env_facts.sh` 的 `ef_adb_remote` **同一份规则**（能取到就真读它，
# 取不到用同一份内联规则兜底）。M-841 把候选表收敛成**唯一一份**：文档 SDK 布局 → brew/USR
# 常见位置 → PATH，都没有回 NOADB（fail-visible，不回退裸 adb 假装能用）：
#     A=""; for c in "$HOME/android-sdk/platform-tools/adb" "$HOME/hl/android-sdk/platform-tools/adb" "$HOME/Library/Android/sdk/platform-tools/adb" /opt/homebrew/bin/adb /usr/local/bin/adb; do [ -x "$c" ] && { A="$c"; break; }; done; [ -n "$A" ] || A=$(command -v adb 2>/dev/null); [ -n "$A" ] || { echo NOADB; exit 9; }
# 然后在**远端 shell 里**把 A 所在目录补进 PATH 再调 adb（A 取不到时该片段自己 echo NOADB 且 exit 9）。
_ENV_FACTS_SH = Path.home() / "hermes_space" / "hermeslink-infra" / "ops" / "lib" / "env_facts.sh"
# 与 ops/lib/env_facts.sh 的 ef_adb_remote **逐字相同**（单测断言相等）：只需在治理仓不可用时兜底。
_ADB_REMOTE_FALLBACK = (
    'A=""; for c in "$HOME/android-sdk/platform-tools/adb" "$HOME/hl/android-sdk/platform-tools/adb" '
    '"$HOME/Library/Android/sdk/platform-tools/adb" /opt/homebrew/bin/adb /usr/local/bin/adb; '
    'do [ -x "$c" ] && { A="$c"; break; }; done; '
    '[ -n "$A" ] || A=$(command -v adb 2>/dev/null); '
    '[ -n "$A" ] || { echo NOADB; exit 9; }'
)


def _warn_on_fallback_drift(rule: str) -> None:
    """唯一入口能读到就顺手核对内联副本：漂了就吼一行（只吼不拦，用哪条规则不变）。

    为什么钉在这里：`_ADB_REMOTE_FALLBACK` 是 `ef_adb_remote` 的手抄副本，**过去只有
    `devhost_test` 一道窄门禁比对两者** —— 副本漂移后，其它设备门禁照用唯一入口（线上无害），
    却要等那道门禁恰好跑到才暴露。这里在**每次解析**时核一下，把漂移提前打进**任何** import
    devhost 的门禁日志；相比从前只增加一行可判读数，不改返回哪条规则、不加退出码、不动判据。
    """
    if rule != _ADB_REMOTE_FALLBACK:
        print(f"[devhost] adb 兜底副本漂移：env_facts={rule!r} fallback={_ADB_REMOTE_FALLBACK!r}"
              " — 唯一入口与内联副本不一致，devhost_test 会红；把 _ADB_REMOTE_FALLBACK 同步过来。",
              file=sys.stderr)


def _remote_adb_rule() -> str:
    """远端解析 adb 的 shell 片段：优先读唯一入口 env_facts.sh，取不到用同一份内联规则。"""
    try:
        out = subprocess.run(["bash", str(_ENV_FACTS_SH), "adb-remote"],
                             capture_output=True, text=True, timeout=10)
        rule = (out.stdout or "").strip()
        if out.returncode == 0 and rule:
            _warn_on_fallback_drift(rule)
            return rule
    except (OSError, subprocess.SubprocessError):
        pass
    return _ADB_REMOTE_FALLBACK


REMOTE_PATH_EXPORT = (
    _remote_adb_rule() + '; [ -n "$A" ] && ADB_DIR=$(dirname "$A") '
    '|| ADB_DIR=$HOME/Library/Android/sdk/platform-tools; '
    'export PATH="$ADB_DIR:$HOME/Library/Android/sdk/platform-tools:$HOME/android-sdk/platform-tools:'
    '/opt/homebrew/bin:/usr/local/bin:$PATH"; '
)

# 设备序列号：宿主上多台设备并存时 adb 拒绝猜测（"more than one device/emulator"，空 stdout）。
# 走 ANDROID_SERIAL 环境变量而不是逐处加 `-s`：几十处调用点不用动，且 export 与 PATH 垫层
# 拼在同一条 shell 前缀里，本机/远端两条路径形状一致。
DEV_SERIAL = _default_serial()
SERIAL_EXPORT = f'export ANDROID_SERIAL="{DEV_SERIAL}"; '


class ToolError(RuntimeError):
    """传输层/夹具故障（不是被测产品的断言失败）。门禁不捕获它 → 非零退出，红在"环境不对"。"""


_serial_checked = False
_checking = False


def _check_serial_once() -> None:
    """DEV_SERIAL 必须真的在 `adb devices` 里，否则直接报错，绝不静默落到另一台设备上。

    静默退回首台设备的后果是"对着真机跑模拟器判据"（2026-11-11 m1 的原始故障形状）。
    校验只做一次（每条 adb 前多一次往返不值），且校验命令本身 unset ANDROID_SERIAL：
    `adb devices` 的列表输出不应受被测变量影响。
    """
    global _serial_checked, _checking
    if _serial_checked or _checking or not DEV_SERIAL:
        return
    _checking = True
    try:
        out = run("unset ANDROID_SERIAL; adb devices", timeout=20).stdout
    finally:
        _checking = False
        _serial_checked = True
    online = [ln.split("\t")[0] for ln in out.splitlines() if ln.strip().endswith("\tdevice")]
    if DEV_SERIAL in online:
        return
    if not online:
        raise ToolError(f"adb devices 没有任何在线设备（ANDROID_SERIAL={DEV_SERIAL} 更无从谈起）；"
                        "先确认设备宿主与 adb 传输层")
    raise ToolError(f"ANDROID_SERIAL={DEV_SERIAL} 不在 adb devices 里；当前在线设备: "
                    f"{', '.join(online)}。设 HERMESLINK_DEV_SERIAL 指向正确的那台，"
                    "不要让它静默落到别的设备上")


def sync_ui_driver() -> None:
    """Keep `/tmp/emu_ui.py` identical to `app/tools/emu_ui.py`.

    Gates run `cd /tmp && python3 emu_ui.py …`, and `/tmp` outlives sessions — so editing the repo
    copy changed nothing until the stale one was replaced. Measured 2026-10-26: a brand-new
    `tap-row-right` command answered "not-found", and a new `swipe-down` scrolled the wrong way,
    both of which read as "the widget is not on screen". Syncing here means every gate gets the
    current driver without each script remembering to.
    """
    src = Path(__file__).resolve().parents[2] / "app" / "tools" / "emu_ui.py"
    dst = Path("/tmp/emu_ui.py")
    try:
        if src.is_file() and (not dst.exists() or dst.read_bytes() != src.read_bytes()):
            shutil.copy2(src, dst)
    except OSError:
        pass  # a read-only /tmp is not worth failing a gate over
    # 远端模式：驱动器必须在**设备那台机器**的 /tmp 里（门禁在那里执行 `cd /tmp && python3 emu_ui.py`）。
    # 只拷本地等于没拷 —— 远端会继续用一份旧驱动器，症状是"新命令 not-found"。
    if HOST:
        try:
            proc = subprocess.run(["scp", "-q", str(src), f"{HOST}:/tmp/emu_ui.py"], timeout=20)
        except (OSError, subprocess.SubprocessError) as exc:
            print(f"ui-driver sync failed: {exc}", file=sys.stderr)
        else:
            if proc.returncode != 0:
                print(f"ui-driver sync failed: scp exited {proc.returncode}", file=sys.stderr)


sync_ui_driver()


def run(cmd: str, timeout: int = 120, text: bool = True,
        check_serial: bool = True) -> subprocess.CompletedProcess:
    """同 shell()，但返回 CompletedProcess（调用点要继续用 `.stdout` 时用它）。

    `text=False` 用于二进制（例如 `cat /tmp/ime.png` 取 PNG）。超时返回 rc=124 + 空 stdout，
    不抛异常——门禁的失败应该在断言里说出来，而不是变成 traceback。

    `check_serial=False` 供**前置判断**用（`device_present()`）：它只问「宿主上有没有设备」，
    与被测串无关，不该因为「串不是 emulator-5554」就抛错。
    """
    if check_serial:
        _check_serial_once()
    if HOST:
        # 远端同样要垫 PATH：远端 SDK 位置**不写死**，按唯一入口的规则在远端 shell 里解析
        # （见 REMOTE_PATH_EXPORT，macOS adb 在 ~/Library/Android/sdk/platform-tools，不在非交互
        # shell 的 PATH 里）。ANDROID_SERIAL 也必须在**远端** export：只在本地设变量对 ssh 里
        # 执行的 adb 毫无作用。
        argv = ["ssh", "-o", "BatchMode=yes", HOST, REMOTE_PATH_EXPORT + SERIAL_EXPORT + cmd]
    else:
        # `bash -c` 而不是 `-lc`：登录 shell 会去读 profile，把每条 adb 命令都拖慢几百毫秒。
        argv = ["bash", "-c", PATH_EXPORT + SERIAL_EXPORT + cmd]
    try:
        return subprocess.run(argv, capture_output=True, text=text, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        empty = "" if text else b""
        return subprocess.CompletedProcess(argv, 124, stdout=empty, stderr=empty)


def shell(cmd: str, timeout: int = 120) -> str:
    """在设备所在的那台机器上跑一条命令，只要 stdout（timeout 时返回空串，不抛）。"""
    return run(cmd, timeout).stdout


def push(local: str, remote: str) -> bool:
    """Put a file where the device host can read it.

    Remotely that is an `scp`; locally the file is already on this box, so it is a copy (or a no-op
    when the two paths are the same). Gates that used to hardcode `scp … {HOST}:…` broke exactly
    here when HOST became empty — `scp` then got the path `:/tmp/x` and exited 1.
    """
    return _copy(local, remote) if not HOST else _scp(local, f"{HOST}:{remote}")


def pull(remote: str, local: str) -> bool:
    """Bring a file the device host wrote back to this box (a copy when both are local)."""
    return _copy(remote, local) if not HOST else _scp(f"{HOST}:{remote}", local)


def _scp(src: str, dst: str) -> bool:
    return subprocess.run(["scp", "-q", src, dst], timeout=120).returncode == 0


def _copy(src: str, dst: str) -> bool:
    try:
        if os.path.abspath(src) != os.path.abspath(dst):
            Path(dst).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)
        return True
    except OSError:
        return False


def target_kind(serial: str = "", host: str | None = None) -> str:
    """靶型 `kind`（注册表 target_registry.tsv 的 kind 列：`avd` | `real`；读不到/歧义 → ""）。

    注册表是靶机身份的**唯一真源**（表头 Z-292）：出口护栏、读数标靶、这里问的是同一张表——
    门禁本体不许自造第二份「是不是真机」。反查口径同表头 #338：host 非空 → serial+host 精确
    匹配；host 为空 → 仅 serial 唯一时反查，多条（两台 AVD 共用 emulator-5554）= 歧义，
    **不许静默取第一条**。默认问 DEV_SERIAL + HOST，与 shell()/adb 实际打到的是同一台靶。
    用途（M-1334）：需要 adb root / 切网的门禁按靶型门控——kind=real 的真机靶（zte-real 还是
    m1 唯一网络出口，事故 #21）走 SKIP(77)，不碰网络面。
    """
    ser = (serial or DEV_SERIAL).strip()
    hst = (HOST if host is None else host).strip()
    if not ser:
        return ""
    reg = Path(os.environ.get(
        "HL_TARGET_REGISTRY",
        str(Path.home() / "hermes_space" / "hermeslink-infra" / "ops" / "checks"
            / "target_registry.tsv")))
    hits: list[str] = []
    try:
        for line in reg.read_text().splitlines():
            if not line or line.startswith("#"):
                continue
            cols = line.split("\t")
            if len(cols) < 5:
                continue
            rhost, rserial, kind = cols[1].strip(), cols[2].strip(), cols[4].strip()
            if (rserial == ser) and (rhost == hst if hst else True):
                hits.append(kind)
    except OSError:
        return ""
    return hits[0] if len(hits) == 1 else ""


def device_present() -> bool:
    """`adb devices` 里是否有已授权的设备（门禁跑之前的前置判断）。

    只问「有没有设备」，**与被测串无关**：走 `check_serial=False`，不触发 `_check_serial_once()`
    —— 否则「宿主上只有另一台设备」会被前置判断读成「没设备」。取不到 adb（`PATH` 里没有、也没
    解析出 SDK 目录）时 `adb devices` 输出为空 → 如实返回 False，不抛 traceback（前置契约是 bool）。
    """
    out = run("adb devices", timeout=20, check_serial=False).stdout
    return any(line.strip().endswith("\tdevice") for line in out.splitlines())


def app_installed(pkg: str = "cd.hermes.hermeslink") -> bool:
    """设备的 APK 是不是**真的还在**（不是只剩一条过期包记录）。

    `pm path` 是「APK 在哪」的直接答案；包记录可以在 APK 被删之后继续存在。2026-11-18 实测
    devbox：`dumpsys package` 仍列出 `Package [cd.hermes.hermeslink]`（versionCode/timeStamp 齐全），
    但 `/data/app/…/base.apk` 已不存在、`pm path` 为空、`am start` 报 "Activity class … does not
    exist"。这时 `adb get-state`/`getprop` 照常回答，靶存活探针判不出问题 —— 只能靠 `pm path`。

    重试一次：设备忙时单次空答案不足以判「App 没了」。
    """
    out = shell(f"adb shell pm path {pkg}", timeout=20).strip()
    if out.startswith("package:"):
        return True
    time.sleep(1.0)
    return shell(f"adb shell pm path {pkg}", timeout=20).strip().startswith("package:")


def require_app_installed(pkg: str = "cd.hermes.hermeslink") -> bool:
    """App 没装上时打一条**环境类** FAIL 并返回 False；装好了返回 True。

    为什么放在门禁本体而不是只放在跑器：`--kind check` 的设备 run 直接从
    `ops/checks/device_*.sh` 进到本体 `gw/tests/<gate>.py`，**绕过** guarded 入口的装包 /
    env_repair。靶丢了 APK 时存活探针（`adb get-state`/`getprop`）照样通过，于是门禁对着空屏扫
    40–150 s，逐条报出看起来像产品缺陷的 FAIL。2026-11-18 实测：#335/#336/#337/#341 是 devbox 上
    同一次 APK 丢失（`pm path` 空 + `am start` "does not exist"），却被开成四条产品 P1。

    消息里带 "no such file or directory"，hlopd 的工具类分类器（`classify_tool_error`）据此把整条
    红 run 归到 `tool:environment`（一张 P2），不再逐条开产品单。
    """
    if app_installed(pkg):
        return True
    print(f"FAIL  device target has the app installed — {pkg} 未安装：`pm path {pkg}` 没有返回 APK"
          f"（base.apk missing — no such file or directory）。这是**靶/环境**故障，不是产品缺陷；"
          f"先重装包（gw/tests/release_build_install.py 或 ops/checks/prepare_device.sh）再判本门禁。",
          flush=True)
    return False


def adb_root(retries: int = 3) -> bool:
    """Make adbd run as root and **verify** it (`adb shell id -u` == 0).

    `adb root` restarts adbd, and a command sent while it restarts is silently dropped
    (`device_notification_quiet.py:122` measured exactly this). Fixtures that plant or clear
    app-private files therefore used to fire `adb root` + a fixed `time.sleep(1.5)` + the mutating
    command — fire-and-forget (A-503): a dropped command then surfaced as a *product* failure.
    Verify by identity (not by scraping the banner, which also prints when already root) and retry
    the whole thing; the caller decides what a `False` return means.
    """
    for _ in range(max(1, retries)):
        shell("adb root")
        if shell("adb shell id -u").strip() == "0":
            return True
        time.sleep(1.5)
    return shell("adb shell id -u").strip() == "0"


def device_cmd(dev_argv: str) -> str:
    """Run one command **on the device** (not on the device host), correctly quoted.

    The gate does not talk to the device directly: `shell()` runs on the device host (local `bash -c`
    or a remote `ssh <alias> …`), and only then does `adb shell` hand the command to the device. So an
    unquoted `*`, `|`, `;` or `>` in `dev_argv` is expanded/interpreted by the **host** shell first.
    On devbox/m1 the host shell is zsh, which aborts the whole command on an unmatched glob
    (`zsh: no matches found: /data/data/…/*`) — and since `shell()` keeps only stdout, the failure is
    invisible. The `rm` then silently no-ops and a leftover reads as a *product* failure (A-503).

    `shlex.quote` wraps `dev_argv` as ONE host-shell word, so the host passes it through verbatim and
    the device shell does the expansion — which is the only shell that can see `/data/data/…`.
    """
    return "adb shell " + shlex.quote(dev_argv)


def file_count(dev_dir: str) -> int:
    """How many regular FILES are under a device directory (0 = empty, -1 = unreadable).

    Count files, not `du -sk`: an EMPTY directory still owns blocks, so `du -sk` reads 8 KiB on the
    devbox emulator (measured 2026-11-23) — that is not "empty" (A-390). The `find | wc` pipe belongs on
    the device (see `device_cmd`): host-side piping would still count lines, but hides device errors.
    """
    out = shell(device_cmd(f"find {dev_dir} -type f | wc -l"))
    m = re.search(r"(\d+)", out or "")
    return int(m.group(1)) if m else -1


def clear_dir(dev_dir: str, retries: int = 4) -> int:
    """Empty a device directory **and verify it**, returning the remaining file count.

    `rm -rf <dir>/*` is fire-and-forget: (a) the glob is expanded by the **device host** shell, not
    the device (see `device_cmd`) — on zsh that aborts the command and the rm never runs; (b) even
    when it runs, a command sent while adbd restarts is dropped. Either way the dir stays non-empty
    and the leftover then reads as a product failure (A-503, the named defect). So: wait for root
    (`adb_root`), run the rm with a device-side glob (`device_cmd`), then count files until 0,
    bounded. The caller reports a non-zero return as an environment/fixture failure, not a product one.
    """
    adb_root()
    for _ in range(max(1, retries)):
        if file_count(dev_dir) == 0:
            return 0
        shell(device_cmd(f"rm -rf {dev_dir}/*"))
        time.sleep(0.3)
    return file_count(dev_dir)


def require_gateway_env() -> bool:
    """网关夹具 env 不可用时打一条**环境类** FAIL 并返回 False；可用返回 True。

    与 `require_app_installed()` 同一族：设备门禁本体读不到网关 env（app token / DB）就
    一定建不起夹具。旧行为要么在 import 期 traceback（`device_image_failed` 的
    `MEDIA_DIR = media_dir()`），要么打一句 `!! …missing` 后 exit 1 —— 两者都产不出可判读数，
    hlopd 只能兜底记 `fails=1`，读起来像产品红。这里提前打一条带「环境」「no such file or
    directory」的 FAIL，让 hlopd 的 classify_tool_error 归到 tool:environment（P2），不再逐条
    开产品 P1。正常宿主上 env 文件可读 → 直接 True，行为不变。
    """
    env_file = gw_env_file()
    missing = [k for k in ("HERMESLINK_APP_TOKEN", "HERMESLINK_DB_URL") if not env_value(k)]
    if missing:
        print(f"FAIL  the gateway fixture env is available — 环境未配置：{env_file} 不可读，"
              f"进程环境里也缺 {', '.join(missing)}（no such file or directory）。这是**夹具/环境**"
              f"故障，不是产品缺陷；先备好 {env_file}（见 infra runbook/staging.md）再判本门禁。",
              flush=True)
        return False
    return True


# --- 节点凭据：门禁自己 mint，不再借用共享 token ---------------------------------------
#
# 2026-10-31 实测：网关开了 `HERMESLINK_NODE_TOKEN_STRICT=1`（机队全部换成按节点凭据），
# 共享 `HERMESLINK_NODE_TOKEN` 被 gateway 直接拒（日志 "shared node token refused"），
# 而 `gw/tests` 里有 51 个脚本还在读它 —— 于是它们不是断言失败，是 handshake 401 后
# 0 条 PASS 早崩（`PASS count: 0` 就是这个样子）。用这个函数替掉那处读取：
#
#     node_tok = devhost.node_credential(NODE)          # NODE 是本次的一次性节点名
#
# 凭据形如 `nk.<node_id>.<secret>`，secret 只返回一次，网关只存 sha256。app token 从
# `~/.hermes/hermeslink-gw.env` 读（与门禁读其余配置同一个来源），也可以显式传。
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")


def _app_token() -> str:
    """App token：先环境变量，再网关 env 文件。"""
    tok = os.environ.get("HERMESLINK_APP_TOKEN", "").strip()
    if tok:
        return tok
    try:
        for line in ENV_FILE.read_text().splitlines():
            if line.startswith("HERMESLINK_APP_TOKEN="):
                return line.split("=", 1)[1].strip()
    except OSError:
        pass
    return ""


# --- 网关的公开地址：按被测网关的端口取，不写死 ---------------------------------------
# 2026-11-04 实测：device_first_run / device_pairing 把生产的 https://gateway.example.com 写死，
# 配对码却从 staging 的 env mint —— 设备拿着 staging 的码去问生产，redeem 找不到码，两道门禁红，
# env_repair 接着把整场 96 道扫描中止（exit 97）。地址与凭据必须来自同一个网关，所以这里按
# `HERMESLINK_GW_BASE` 的端口选 env 文件；取不到就抛，不拿一个「看起来对」的默认值兜底。
GW_ENVS = {
    9890: Path.home() / ".hermes" / "hermeslink-gw-staging.env",
    8890: Path.home() / ".hermes" / "hermeslink-gw.env",
}

# --- 生产网关硬护栏（2026-11-18 事故）----------------------------------------------------
# 事故：2026-11-18 上午，**生产网关**（127.0.0.1:8890，库 hermeslink）的 nodes 表被注册了 60 个
# 测试节点（node_id=lo-node-<epoch>、agent_version=test，每约 10 分钟一个）。根因是夹具 base 的
# **默认值曾经就是生产**，而且只把默认值改成 staging 挡不住 —— `HERMESLINK_GW_BASE` 环境变量
# 照样能把它指回生产。所以在这里设一道**硬护栏**：解析出的 base 命中生产标记就报错退出，除非
# 显式设 `HERMESLINK_ALLOW_PROD_TESTS=1`（豁免时错误信息里写明「你正在打生产」）。
#
#   放行：staging（默认 http://127.0.0.1:9890、staging.example.com …）
#   拦截：端口 8890（prod loopback）、50191/50192/50193（prod 直连腿与中继）、
#         主机 gateway.example.com / gw.example.com / 中继 203.0.113.10
PROD_PORTS = frozenset({8890, 50191, 50192, 50193})
PROD_HOSTS = frozenset({"gateway.example.com", "gw.example.com", "203.0.113.10"})
# 主机优先（#297 跨仓依赖）：staging 直连腿的端口与 prod 共享（50191），若先按端口判会被当成生产。
# 这些**主机名**点名的就是 staging，即便端口落在 prod 段也放行。
STAGING_HOSTS = frozenset({"staging.example.com"})
STAGING_DEFAULT = "http://127.0.0.1:9890"


def prod_marker(base: str) -> str:
    """base 命中生产标记时返回标记（''=不是生产）。主机优先于端口，不做字符串包含猜测。"""
    if not base:
        return ""
    from urllib.parse import urlsplit

    u = urlsplit(base if "://" in base else "//" + base, scheme="http")
    host = (u.hostname or "").lower()
    if host in PROD_HOSTS:
        return f"主机 {host}"
    # 主机优先：staging 直连腿与 prod 共享端口 50191，主机名说了算 —— 放行再判端口。
    if host in STAGING_HOSTS:
        return ""
    if u.port in PROD_PORTS:
        return f"端口 {u.port}"
    return ""


def require_staging(base: str) -> str:
    """硬护栏：base 指向生产 → 报错退出（除非 HERMESLINK_ALLOW_PROD_TESTS=1）；返回 base。

    唯一入口：`gw_base()` 与 `node_credential()` 都走这里，夹具不许各写各的生产判断。
    """
    mark = prod_marker(base)
    if mark and os.environ.get("HERMESLINK_ALLOW_PROD_TESTS", "").strip() != "1":
        print(
            f"[gw/tests] 拒绝：夹具指向**生产**网关 base={base!r}（命中 {mark}）。\n"
            f"           gw/tests 的夹具只许打 staging（默认 {STAGING_DEFAULT}）。\n"
            "           你正在打生产 —— 非要做必须显式设 HERMESLINK_ALLOW_PROD_TESTS=1，后果自负。\n"
            "           改回 staging：unset HERMESLINK_GW_BASE（或用 9890 的 base）。",
            file=sys.stderr,
        )
        raise SystemExit(2)
    return base


_announced_gateway = False


def announce_gateway(base: str) -> None:
    """夹具注册/上报节点前，把它**打的是哪个网关**记进读数（下次一眼看到泄漏源）。只打一次。"""
    global _announced_gateway
    if not _announced_gateway:
        _announced_gateway = True
        print(f"[gw/tests] fixture gateway = {base}", file=sys.stderr)


def gw_base() -> str:
    base = require_staging(os.environ.get("HERMESLINK_GW_BASE", STAGING_DEFAULT)).rstrip("/")
    announce_gateway(base)
    return base


# 导入即拦：任何夹具只要 `import devhost` 就会在最前面挡住生产 base，早于它后面的
# `import aiohttp` / `import device_ui`。放在函数定义之后、模块其余代码之前执行。
require_staging(os.environ.get("HERMESLINK_GW_BASE", "").strip())


# --- 靶 App 的当前网关：设备门禁的硬护栏（A-376 / 2026-11-19）---------------------------
# 事故：2026-11-18~19，**生产**网关的 nodes 表反复出现夹具节点（名字随机、agent_version=test，
# 如 lo-node-/ddnode-/deferprobe-），与「设备判据正在跑」同步。网关侧夹具的 base 已被
# require_staging() 挡住（A-352），但**靶上那个 App 自己的配对**不受它管：App 指向生产时，它
# 自己那条连接（以及经它走的 UI 动作）就把测试流量送进生产，绕过所有网关侧护栏。所以每跑设备
# 判据之前，先把「靶 App 当前拨的网关」读出来，命中生产标记即拒绝 —— 与 require_staging() 共用
# 同一套放行/拦截集合（prod_marker），不新造第二份判断。
#
# 读数来源：App 自己打进 logcat 的 endpoint 行（pair_device.py 同一口径）：
#   endpoint chosen: <url> (direct=…) / endpoint cached: <url> … / endpoint kept: <url> …
# 这台设备上 App 的配对存在 EncryptedSharedPreferences（hermeslink_secure.xml，读不出明文），
# 所以「它在拨谁」只能从 App 自己的日志读；不去解密、更不落明文。
APP_PKG = "cd.hermes.hermeslink"
_APP_ENDPOINT_RE = re.compile(r"endpoint (?:chosen|cached|kept|dial\w*):\s*(\S+)")


def app_endpoint() -> str:
    """靶 App 当前指向的网关（logcat 里**最新**一条 endpoint 行）；读不到返回 ''。"""
    out = shell("adb logcat -d -s HermesLink:V", timeout=45)
    hits = _APP_ENDPOINT_RE.findall(out or "")
    return hits[-1] if hits else ""


def require_app_not_prod(base: str = "") -> str:
    """硬护栏：靶 App 当前指向生产 → 报错退出（除非 HERMESLINK_ALLOW_PROD_TESTS=1）。

    与 require_staging() 共用 `prod_marker()`（同一套放行/拦截集合，别重打字面值）。
    base 为空时去设备读（app_endpoint()）。返回读到的 base（''=读不到，交给调用方决定）。
    """
    ep = (base or app_endpoint()).strip()
    if not ep:
        print("[gw/tests] 靶 App 的 endpoint 读不到（logcat 里没有 endpoint 行）——"
              "没法断言它不指向生产，交给调用方处理。", file=sys.stderr)
        return ""
    mark = prod_marker(ep)
    if mark and os.environ.get("HERMESLINK_ALLOW_PROD_TESTS", "").strip() != "1":
        print(
            f"[gw/tests] 拒绝：靶 App 指向**生产**网关 endpoint={ep!r}（命中 {mark}）。\n"
            f"          设备判据只许在 App 指向 staging 时跑（默认 {STAGING_DEFAULT}）。\n"
            "          你正在拿生产当设备靶 —— 先重装 + 重新配对到 staging 再跑：\n"
            "          bash ~/hermes_space/hermeslink-infra/ops/checks/prepare_device.sh <apk>\n"
            "          非要做必须显式设 HERMESLINK_ALLOW_PROD_TESTS=1，后果自负。",
            file=sys.stderr,
        )
        raise SystemExit(2)
    return ep


def gw_env_file() -> Path:
    base = gw_base()
    for port, path in GW_ENVS.items():
        if f":{port}" in base:
            return path
    return GW_ENVS[9890]


def env_value(key: str) -> str:
    """One gateway config item: the env file first, then the process environment.

    The file is the single source of truth on a normal host, so it stays first — a gate run there is
    unchanged. The process-environment fallback exists because a run can be handed the SAME variables
    directly (a lane/CI harness exports ``HERMESLINK_*`` into the gate process) while the file is not
    readable. Before this the gate died in ``read_text`` with a ``FileNotFoundError`` — neither a
    product failure nor an assertion failure, just "the fixture could not even be built".
    """
    env_file = gw_env_file()
    try:
        for line in env_file.read_text().splitlines():
            if line.strip().startswith(key + "="):
                return line.split("=", 1)[1].strip()
    except OSError:
        pass
    return os.environ.get(key, "").strip()


def db_url() -> str:
    """The DB connection string of the gateway under test (fixture cleanup / profile seeding)."""
    url = env_value("HERMESLINK_DB_URL")
    if not url:
        raise RuntimeError(f"no HERMESLINK_DB_URL in {gw_env_file()} nor in the environment")
    return url


def public_url() -> str:
    """`HERMESLINK_PUBLIC_URL` of the gateway under test (the origin its signed links use).

    `HERMESLINK_DEVICE_SERVER_URL` overrides only the address, not the gateway (still the same
    staging env, DB and pairing codes): when the device runs on a remote host the tunnel can be
    unreachable. Measured on m1 2026-11-10: `https://staging.example.com/healthz` timed out at
    15.0s while the direct `https://203.0.113.10:50191/healthz` answered 200 in 0.208s.
    """
    override = os.environ.get("HERMESLINK_DEVICE_SERVER_URL", "").strip()
    if override:
        return override.rstrip("/")
    env_file = gw_env_file()
    try:
        for line in env_file.read_text().splitlines():
            if line.startswith("HERMESLINK_PUBLIC_URL="):
                return line.split("=", 1)[1].strip().rstrip("/")
    except OSError as exc:
        raise RuntimeError(f"cannot read {env_file}: {exc}") from exc
    raise RuntimeError(f"no HERMESLINK_PUBLIC_URL in {env_file}")


def _staging_direct_conf() -> Path | None:
    """真源 `ops/staging_direct.conf`（治理仓，不在产品树里）。显式覆盖 > 常见同仓位置。"""
    override = os.environ.get("HL_STAGING_DIRECT_CONF", "").strip()
    if override:
        p = Path(override)
        return p if p.is_file() else None
    root = Path(__file__).resolve().parents[2]
    candidates = [
        Path.home() / "hermes_space" / "hermeslink-infra" / "ops" / "staging_direct.conf",
        root.parent / "hermeslink-infra" / "ops" / "staging_direct.conf",
        root.parent.parent / "hermeslink-infra" / "ops" / "staging_direct.conf",
    ]
    return next((p for p in candidates if p.is_file()), None)


def staging_direct_url() -> str:
    """staging 直连腿地址（`staging.example.com:50191`），设备该走的那条腿；没有则 ''。

    由来（W-297 / #297）：非本机网络的设备走 Cloudflare 隧道（`staging.example.com`）会握手 25s
    超时/丢包。直连腿绕开隧道，主机名点在 `*.d.example.com`（端口与 prod 共享 50191，由
    `prod_marker()` 的主机优先放行）。真源是治理仓的 `ops/staging_direct.conf`；`HERMESLINK_DEVICE_*`
    覆盖优先，便于换环境不用改代码。
    """
    for key in ("HERMESLINK_DEVICE_DIRECT_URL", "HERMESLINK_DEVICE_SERVER_URL"):
        v = os.environ.get(key, "").strip()
        if v:
            return v.rstrip("/")
    conf = _staging_direct_conf()
    if conf is None:
        return ""
    for line in conf.read_text().splitlines():
        s = line.split("#", 1)[0].strip()
        if s:
            return s.rstrip("/")
    return ""


def device_media_origin() -> str:
    """设备侧取图该挂的 origin：优先 staging 直连腿，退化到被测网关的公开地址。

    门禁夹具**显式**把探针图挂在设备这条腿上 —— 网关给节点附件签的 URL 永远挂在它自己的
    `HERMESLINK_PUBLIC_URL`（Cloudflare 隧道）上，设备侧长期卡在隧道上（见 env-facts §staging 直连腿）。
    `require_staging()` 按主机优先放行直连腿、仍拒生产。
    """
    return require_staging(staging_direct_url() or public_url()).rstrip("/")


def db_name() -> str:
    """The database behind the gateway under test.

    A gate that cleans up its own fixtures must use this, not a hardcoded `hermeslink`: after the
    gates moved to staging (2026-11-03), every hardcoded cleanup was deleting PRODUCTION rows while
    leaving the residue it meant to remove (measured 2026-11-04: `device_list` found 5 stale emulator
    rows because `drop_stale_emulator_rows()` had been cleaning the wrong database all along).
    """
    return db_url().rstrip("/").rsplit("/", 1)[-1]


def media_dir() -> Path:
    """Where the gateway under test keeps its media files.

    Staging has its own directory (`HERMESLINK_MEDIA_DIR=…/staging-media`). A gate that hardcodes the
    production path corrupts production's file while measuring staging — `device_image_failed` then
    saw a perfectly loadable probe image and reported "no failure state" (2026-11-04).
    """
    env_file = gw_env_file()
    try:
        for line in env_file.read_text().splitlines():
            if line.startswith("HERMESLINK_MEDIA_DIR="):
                return Path(line.split("=", 1)[1].strip())
    except OSError:
        pass  # env 文件读不到（lane 沙箱只导出了变量）——回退到进程环境，见下
    override = os.environ.get("HERMESLINK_MEDIA_DIR", "").strip()
    if override:
        return Path(override)
    # Only production predates the variable; keep its historical default explicit.
    if env_file == GW_ENVS[8890]:
        return Path.home() / "hermeslink" / "media"
    raise RuntimeError(f"no HERMESLINK_MEDIA_DIR in {env_file} nor in the environment")


def node_credential(node_id: str, app_token: str = "", base: str = "") -> str:
    """给一次性节点 mint 一个 `nk.<node>.<secret>` 凭据；失败时抛出，不静默返回空串。

    抛异常是有意的：凭据拿不到时门禁应该红在"夹具没建起来"，而不是拿着一串空 token
    去 handshake 然后再 401 —— 后者会把夹具故障伪装成产品故障。
    """
    import json
    import urllib.request

    base = require_staging(base or os.environ.get("HERMESLINK_GW_BASE", STAGING_DEFAULT)).rstrip("/")
    announce_gateway(base)  # 注册节点这条路上报「打的是哪个网关」（A-352：泄漏源一眼可见）
    token = app_token or _app_token()
    if not token:
        raise RuntimeError("app token 缺失：设 HERMESLINK_APP_TOKEN 或检查 " + str(ENV_FILE))
    req = urllib.request.Request(
        base + "/api/v1/nodes/credential",
        data=json.dumps({"node_id": node_id}).encode(),
        method="POST",
    )
    req.add_header("Authorization", "Bearer " + token)
    req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=20) as resp:
        body = json.loads(resp.read() or b"{}")
    cred = str(body.get("credential") or "").strip()
    if not cred:
        raise RuntimeError(f"mint 返回里没有 credential：{body}")
    return cred
