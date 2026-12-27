#!/usr/bin/env python3
"""#84：设备门禁前置校验 —— 被测 APK 必须来自当前 main。

昨晚整轮 100 道设备门禁白跑：设备上装的是旧包，门禁照样跑完并判红/判绿，读数与代码不对应。
所以在跑任何设备门禁之前，先把「设备上装的包」和「当前 main 编出来的包」对一下指纹，不一致
就拒绝起跑。

单独跑（也可被 run_device_gates.sh 调用）：

    ~/hermes_space/hermeslink/.venv/bin/python device_gate_apk_provenance.py
    APK_PATH=/tmp/other.apk PRODUCT_REPO=~/hermes_space/hermeslink \
        ~/hermes_space/hermeslink/.venv/bin/python device_gate_apk_provenance.py

环境变量：
    PRODUCT_REPO  产品仓（默认 ~/hermes_space/hermeslink；main 与构建产物都在这里解析）
    PKG           被测包名（默认 cd.hermes.hermeslink）
    APK_PATH      构建产物路径（默认 app/app/build/outputs/apk/debug/app-debug.apk，相对 PRODUCT_REPO）

退出码（对齐 hlopd 的 APK_TOOL_ERROR_EXITS = (3, 4)，让调度侧记成工具类错误而非产品红，见 #80）：
    0  APK_MATCH       设备包与构建产物指纹一致
    3  APK_STALE       指纹不一致（设备上装的是旧包，或 APK_PATH 指错了产物）
    4  APK_MISSING / APK_PROBE_FAIL   构建产物不存在，或读不到设备包 / adb 不可用

指纹用 sha256（与发布侧同一把尺子）。设备包优先让设备自己算：`pm path` → `adb shell sha256sum`，
只认 64 位小写十六进制的第一列；只有设备端取不到（老设备没有 sha256sum）时才回落到
`adb pull` → 本地 sha256——远端宿主走 frp 时，把 10MB 的包 scp 回本机单程就超过 devhost 的 120s
硬超时（2026-11-10 实测：m1 两轮 run 都 abort 在 `TimeoutExpired ... scp ... timed out after 120`）。
本地构建产物直接算 sha256，两个 sha256 可比较。

多设备：判据按「被测那一台」划界（T-17）。门禁是经 devhost.py 用 `export ANDROID_SERIAL=<
devhost.REMOTE_SERIAL>` 固定跑在一台上的（HERMESLINK_DEV_SERIAL，默认 emulator-5554），所以只有
被测那一台的指纹进退出码：MATCH→0、STALE→3、探针失败→4；被测串不在 `adb devices` 的 device
列表里 → APK_PROBE_FAIL + 4（fail-closed：查不到 ≠ 没问题）。其它在线设备每台只打一行
APK_INFO（非被测设备，不参与判定，不 pull、不算 sha）——m1 上挂的真机装着同 versionCode 不同
指纹的包，与本轮读数无关，不该让整轮 exit 3（2026-11-11 04:14 run 20261111-041456-1eae：真机
320525051836 的 APK_STALE 把整轮判死，而门禁读数全在 emulator-5554 上）。逐台 `-s <serial>`
执行，避免两台设备在线时 adb 拒绝执行（"more than one device/emulator"）把空输出误判成"设备没连"。
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _main_head(product_repo: str) -> str:
    try:
        out = subprocess.run(
            ["git", "-C", product_repo, "rev-parse", "--short", "main"],
            capture_output=True, text=True, timeout=15,
        )
        if out.returncode == 0:
            return out.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return "unknown"


def _devices(devhost) -> list[str]:
    """`adb devices` 里所有 `device` 状态的序列号（按出现顺序，去重保序）。"""
    out = devhost.shell("adb devices")
    serials: list[str] = []
    for line in out.splitlines():
        line = line.strip()
        if line.endswith("\tdevice"):
            serial = line.split("\t")[0].strip()
            if serial and serial not in serials:
                serials.append(serial)
    return serials


def _adb_err(res) -> str:
    """把 adb 的 stderr/stdout 里非空的行拼成一行（原始报错，避免只留空串）。"""
    parts = [x.strip() for x in ((res.stderr or "") + "\n" + (res.stdout or "")).splitlines()]
    return " ".join(x for x in parts if x).strip()


def _remote_sha256(devhost, adb: str, installed_path: str) -> str:
    """让设备自己算 sha256sum，返回指纹；取不到返回空串（调用方回落到 pull+本地算）。

    清洗：`adb shell` 输出会带 \\r，stdout 里也可能夹一行错误信息（如 "sha256sum: not found"）；
    只接受恰好 64 位小写十六进制的第一列，其余一律视为取不到。不放宽成"视为 MATCH"。
    """
    res = devhost.run(f"adb {adb} shell sha256sum {installed_path}")
    if res.returncode != 0:
        return ""
    for line in (res.stdout or "").splitlines():
        parts = line.split()  # 顺带吃掉 \r 与前后空白
        if parts and _SHA256_RE.match(parts[0]):
            return parts[0]
    return ""


def _check_device(devhost, serial: str, pkg: str, expected_sha: str,
                  main_head: str, expected_apk: Path) -> int:
    """对一台设备跑校验，返回 0/3/4；这台设备的读数（MATCH/STALE/PROBE_FAIL）打印在这里。"""
    adb = f"-s {serial}"

    version_res = devhost.run(f"adb {adb} shell dumpsys package {pkg}")
    installed_version = " ".join(
        line.strip()
        for line in (version_res.stdout or "").splitlines()
        if "versionCode" in line or "versionName" in line
    ).strip()

    pm_res = devhost.run(f"adb {adb} shell pm path {pkg}")
    installed_path = ""
    for line in (pm_res.stdout or "").splitlines():
        line = line.strip()
        if line.startswith("package:"):
            installed_path = line[len("package:"):].strip()
            break
    if not installed_path:
        err = _adb_err(pm_res)
        print(f"APK_PROBE_FAIL [{serial}]: 读不到 {pkg} 的安装路径（pm path 为空）")
        if err:
            print(f"  adb: {err}")
        return 4

    installed_sha = _remote_sha256(devhost, adb, installed_path)
    if not installed_sha:
        # 回落：设备端算不了（老设备没有 sha256sum / 输出不是 64 位小写十六进制）才走 pull+本地算。
        # 10MB 的包经远端宿主 scp 回本机可能超时——这是回落只作为兜底、不作为首选的原因。
        tmpdir = Path(tempfile.mkdtemp(prefix="apkprov."))
        try:
            remote_tmp = f"/tmp/apkprov-installed-{serial}.apk"
            pull_res = devhost.run(f"adb {adb} pull {installed_path} {remote_tmp}")
            if pull_res.returncode != 0:
                err = _adb_err(pull_res)
                print(f"APK_PROBE_FAIL [{serial}]: adb pull 失败 — {installed_path}")
                if err:
                    print(f"  adb: {err}")
                return 4
            local_apk = tmpdir / "installed.apk"
            if not devhost.pull(remote_tmp, str(local_apk)) or not local_apk.is_file():
                print(f"APK_PROBE_FAIL [{serial}]: pull 失败 — {installed_path}")
                return 4
            installed_sha = _sha256(local_apk)
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)

    if installed_sha == expected_sha:
        print(f"APK_MATCH [{serial}] sha256={installed_sha}")
        return 0

    print(f"APK_STALE [{serial}]: installed={installed_sha} expected={expected_sha}")
    print(f"  main={main_head} expected_apk={expected_apk}")
    print(f"  installed_version=[{installed_version}] installed_path={installed_path}")
    return 3


def check(product_repo: str, pkg: str, apk_path: str, devhost=None) -> int:
    """跑一遍校验；返回退出码。devhost 可注入（单测传假设备层）。"""
    if devhost is None:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import devhost as devhost  # noqa: F811 —— 与 runner 同一套传输层（本机 adb / ssh 远端）

    main_head = _main_head(product_repo)

    expected_apk = Path(apk_path)
    if not expected_apk.is_absolute():
        expected_apk = Path(product_repo) / apk_path
    if not expected_apk.is_file():
        print(f"APK_MISSING: 构建产物不存在 — {expected_apk}（main={main_head}，不猜）")
        return 4
    expected_sha = _sha256(expected_apk)

    serials = _devices(devhost)
    if not serials:
        print("APK_PROBE_FAIL: adb devices 里没有 device 状态的设备（设备没连？）")
        return 4

    # 判测串只认 devhost 的属性（同一处定义，避免两处默认值漂移，T-17）。
    target = devhost.REMOTE_SERIAL
    if target not in serials:
        print(f"APK_PROBE_FAIL: 被测设备 {target} 不在在线列表里")
        print(f"  在线设备: {', '.join(serials)}")
        return 4

    others = [s for s in serials if s != target]
    for serial in others:
        # 非被测设备不进退出码计算：不 pull、不算 sha，别为了打印去拉 10MB 包。
        print(f"APK_INFO [{serial}] 非被测设备（被判测串 {target} 排除），不参与判定")

    rc = _check_device(devhost, target, pkg, expected_sha, main_head, expected_apk)
    verdict = {0: "APK_MATCH", 3: "APK_STALE", 4: "APK_PROBE_FAIL"}.get(rc, f"rc={rc}")
    others_note = f"，另有 {len(others)} 台非被测设备未参与判定" if others else ""
    print(f"小结：被测 {target} {verdict}{others_note}，main={main_head}")
    return rc


def main() -> int:
    product_repo = os.environ.get(
        "PRODUCT_REPO", os.path.expanduser("~/hermes_space/hermeslink")
    )
    pkg = os.environ.get("PKG", "cd.hermes.hermeslink")
    apk_path = os.environ.get(
        "APK_PATH", "app/app/build/outputs/apk/debug/app-debug.apk"
    )
    return check(product_repo, pkg, apk_path)


if __name__ == "__main__":
    sys.exit(main())
