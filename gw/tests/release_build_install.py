#!/usr/bin/env python3
"""T-3：构建 release 包并逐台装机，一套可复跑、有读数的发版动作。

协调者以前手工跑 `./gradlew assembleRelease -PversionCode=…` + `adb install -r` + 肉眼核对版本：
没有记录、无法审计、换个人跑读数还不一样。这道门禁把同一套动作固定下来，成功与失败都只有
一条可粘贴的结论行。

版本号来源（按优先级，绝不猜）：

1. 环境变量 `VERSION_NAME` + `VERSION_CODE`（必须同时给，缺一半也算未指定）；
2. 仓库内 `ops/release-version.txt`，一行两个字段：`0.7.89 405`；
3. 都没有 → 打印 `VERSION_UNSPECIFIED` 并以 4 退出。

执行顺序：

1. 解析版本（上面的来源）；
2. 设备占用保护：`pgrep -f "device_[a-z_]+\\.py"` 命中别的门禁进程 → `DEVICE_BUSY`，exit 4，
   连构建都不做（不与正在跑的门禁抢设备）；
3. 在 `app/` 下 `./gradlew assembleRelease -PversionCode=<code> -PversionName=<name>`；
4. 产物 `app/app/build/outputs/apk/release/app-release.apk` 算 sha256，打印
   `BUILT sha256=… versionCode=… versionName=…`；
5. `adb devices` 取所有 `device` 状态的设备，逐台 `adb -s <serial> install -r <apk>`，再
   `dumpsys package cd.hermes.hermeslink` 核对 versionCode / versionName；
6. 全绿逐台打印 `INSTALLED[<serial>] versionCode=… versionName=…`，末行 `RESULT ok devices=N`。

退出码：

    0  构建成功且所有设备都装上了目标版本
    3  构建失败（BUILD_FAILED）或安装/校验失败（INSTALL_FAILED / INSTALL_MISMATCH）
    4  版本未指定（VERSION_UNSPECIFIED）、adb 不可用（ADB_UNAVAILABLE）、没有设备（NO_DEVICES）
       或设备被别的门禁占用（DEVICE_BUSY）

环境变量：

    VERSION_NAME / VERSION_CODE  版本号；两者都没给时才去读 ops/release-version.txt
    PRODUCT_REPO                 产品仓（默认：本文件上两级的仓库根）
    HERMESLINK_DEV_HOST          远端设备宿主；空 = 本机 adb（见 devhost.py）
    PKG                          被测包名（默认 cd.hermes.hermeslink）

    ~/hermes_space/hermeslink/.venv/bin/python release_build_install.py
    VERSION_NAME=0.7.89 VERSION_CODE=405 \
        ~/hermes_space/hermeslink/.venv/bin/python release_build_install.py
"""
from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys
from pathlib import Path

APK_REL = Path("app/app/build/outputs/apk/release/app-release.apk")
VERSION_FILE_REL = Path("ops/release-version.txt")
DEVICE_GATE_PATTERN = r"device_[a-z_]+\.py"

EXIT_OK = 0
EXIT_INSTALL = 3
EXIT_UNSPECIFIED = 4


class GateError(RuntimeError):
    """带退出码的门禁失败：main() 打印结论行后原样退出，不抛 traceback。"""

    def __init__(self, message: str, code: int) -> None:
        super().__init__(message)
        self.code = code


def _repo_root() -> Path:
    override = os.environ.get("PRODUCT_REPO", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return Path(__file__).resolve().parents[2]


def resolve_version(repo: Path) -> tuple[str, int, str]:
    """返回 (versionName, versionCode, 来源)。缺失或残缺都失败，不从另一处拼。"""
    env_name = os.environ.get("VERSION_NAME", "").strip()
    env_code = os.environ.get("VERSION_CODE", "").strip()
    if env_name or env_code:
        if not (env_name and env_code):
            raise GateError(
                "VERSION_UNSPECIFIED: VERSION_NAME 和 VERSION_CODE 必须同时给（不猜缺失的一半）",
                EXIT_UNSPECIFIED,
            )
        if not env_code.isdigit():
            raise GateError(
                f"VERSION_UNSPECIFIED: VERSION_CODE 不是数字：{env_code!r}", EXIT_UNSPECIFIED
            )
        return env_name, int(env_code), "env"

    path = repo / VERSION_FILE_REL
    try:
        text = path.read_text()
    except OSError:
        text = ""
    fields = text.split()
    if len(fields) != 2 or not fields[1].isdigit():
        raise GateError(
            f"VERSION_UNSPECIFIED: 没有 VERSION_NAME/VERSION_CODE，也没有可用的 {path}"
            "（需要一行 `0.7.89 405`）",
            EXIT_UNSPECIFIED,
        )
    return fields[0], int(fields[1]), str(path)


_DEVICE_TOKEN_RE = re.compile(r"^device_[a-z_]+\.py$")


def _is_gate_process(pid: int) -> bool:
    """argv 里有一个 token 的 basename 就是 `device_*.py` 才算门禁进程。

    `pgrep -f` 只做子串匹配，会把「命令行里提到过 device_nav.py 的调度器 / 提示词」也算进来
    （本机实测：lane supervisor 的 argv 带着 story 全文，一提到模板文件名就永远 DEVICE_BUSY）。
    真正在跑的门禁是 `python3 …/device_nav.py`，所以再核一次 argv token；读不到 /proc 时
    不敢排除，按门禁算（宁可拒绝也不抢设备）。
    """
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return True
    tokens = (part.decode("utf-8", "replace") for part in raw.split(b"\0") if part)
    return any(_DEVICE_TOKEN_RE.match(os.path.basename(token)) for token in tokens)


def busy_gates() -> list[str]:
    """`pgrep -f "device_[a-z_]+\\.py"` 命中的**别的门禁进程**（`pid cmdline` 行）。"""
    try:
        res = subprocess.run(
            ["pgrep", "-af", DEVICE_GATE_PATTERN],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if res.returncode != 0:
        return []
    me = os.getpid()
    found: list[str] = []
    for line in res.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        pid_s, _, _ = line.partition(" ")
        try:
            pid = int(pid_s)
        except ValueError:
            continue
        if pid == me or not _is_gate_process(pid):
            continue
        found.append(line)
    return found


def build_apk(repo: Path, name: str, code: int) -> Path:
    """在 `app/` 下跑 `./gradlew assembleRelease -PversionCode/-PversionName`，失败即抛。"""
    app_dir = repo / "app"
    gradlew = app_dir / "gradlew"
    if not gradlew.is_file():
        raise GateError(f"BUILD_FAILED: 找不到 {gradlew}", EXIT_INSTALL)

    env = os.environ.copy()
    env.setdefault("JAVA_HOME", "/usr/lib/jvm/java-17-openjdk-amd64")
    env.setdefault("ANDROID_HOME", os.path.expanduser("~/android-sdk"))
    args = [
        "./gradlew",
        "assembleRelease",
        f"-PversionCode={code}",
        f"-PversionName={name}",
    ]
    try:
        res = subprocess.run(
            args, cwd=app_dir, env=env, capture_output=True, text=True, timeout=1800
        )
    except subprocess.TimeoutExpired:
        raise GateError("BUILD_FAILED: gradlew 30 分钟未结束", EXIT_INSTALL) from None
    except OSError as exc:
        raise GateError(f"BUILD_FAILED: 无法执行 gradlew（{exc}）", EXIT_INSTALL) from None

    if res.returncode != 0:
        tail = "\n".join(((res.stdout or "") + "\n" + (res.stderr or "")).splitlines()[-40:])
        raise GateError(
            f"BUILD_FAILED: {' '.join(args)} 退出码 {res.returncode}\n{tail}", EXIT_INSTALL
        )

    apk = repo / APK_REL
    if not apk.is_file():
        raise GateError(f"BUILD_FAILED: gradlew 退出 0，但产物不存在 — {apk}", EXIT_INSTALL)
    return apk


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _devhost():
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import devhost  # noqa: WPS433 —— 与其它设备门禁同一套传输层（本机 adb / ssh 远端）

    return devhost


def _output(res: subprocess.CompletedProcess) -> str:
    return "\n".join(
        line for line in ((res.stdout or "") + "\n" + (res.stderr or "")).splitlines() if line.strip()
    )


def _tail(text: str, lines: int = 20) -> str:
    return "\n".join(text.splitlines()[-lines:])


def device_serials(devhost) -> list[str]:
    """`adb devices` 里所有 `device` 状态的序列号（去重保序）。"""
    res = devhost.run("adb devices", timeout=20)
    if res.returncode != 0:
        raise GateError(f"ADB_UNAVAILABLE: adb devices 退出 {res.returncode}\n{_tail(_output(res))}",
                        EXIT_UNSPECIFIED)
    serials: list[str] = []
    for line in (res.stdout or "").splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "device" and parts[0] not in serials:
            serials.append(parts[0])
    return serials


def installed_version(devhost, serial: str, pkg: str) -> tuple[int, str]:
    """`dumpsys package` 读设备上已安装的 (versionCode, versionName)。"""
    res = devhost.run(f"adb -s {serial} shell dumpsys package {pkg}", timeout=60)
    out = _output(res)
    code_m = re.search(r"\bversionCode=(\d+)", out)
    name_m = re.search(r"\bversionName=(\S+)", out)
    if res.returncode != 0 or not code_m or not name_m:
        raise GateError(
            f"INSTALL_FAILED[{serial}]: 读不到 {pkg} 的版本（没装？dumpsys 退出 {res.returncode}）\n"
            f"{_tail(out)}",
            EXIT_INSTALL,
        )
    return int(code_m.group(1)), name_m.group(1)


def install_on_device(devhost, serial: str, remote_apk: str, pkg: str) -> tuple[int, str]:
    res = devhost.run(f"adb -s {serial} install -r {remote_apk}", timeout=300)
    out = _output(res)
    if res.returncode != 0 or "Failure" in out or "Success" not in out:
        raise GateError(
            f"INSTALL_FAILED[{serial}]: adb install 退出 {res.returncode}\n{_tail(out, 30)}",
            EXIT_INSTALL,
        )
    return installed_version(devhost, serial, pkg)


def main() -> int:
    repo = _repo_root()

    try:
        name, code, source = resolve_version(repo)
    except GateError as exc:
        print(str(exc))
        return exc.code
    print(f"VERSION versionName={name} versionCode={code} source={source}")

    busy = busy_gates()
    if busy:
        print("DEVICE_BUSY: 检测到设备门禁正在运行，拒绝构建/安装（不许与门禁抢设备）")
        for line in busy:
            print(f"  {line}")
        return EXIT_UNSPECIFIED

    try:
        apk = build_apk(repo, name, code)
        digest = sha256_file(apk)
        print(f"BUILT sha256={digest} versionCode={code} versionName={name}")

        devhost = _devhost()
        serials = device_serials(devhost)
        if not serials:
            raise GateError(
                "ADB_UNAVAILABLE: adb devices 里没有 device 状态的设备（装不了机）",
                EXIT_UNSPECIFIED,
            )

        remote_apk = f"/tmp/hermeslink-release-{digest[:12]}.apk"
        if not devhost.push(str(apk), remote_apk):
            raise GateError(
                f"INSTALL_FAILED: 无法把 APK 送到设备宿主：{apk} -> {remote_apk}", EXIT_INSTALL
            )

        pkg = os.environ.get("PKG", "cd.hermes.hermeslink")
        failed = False
        for serial in serials:
            try:
                got_code, got_name = install_on_device(devhost, serial, remote_apk, pkg)
            except GateError as exc:
                print(str(exc))
                failed = True
                continue
            if got_code != code or got_name != name:
                print(
                    f"INSTALL_MISMATCH[{serial}] expected versionCode={code} versionName={name} "
                    f"got versionCode={got_code} versionName={got_name}"
                )
                failed = True
                continue
            print(f"INSTALLED[{serial}] versionCode={got_code} versionName={got_name}")

        if failed:
            return EXIT_INSTALL
        print(f"RESULT ok devices={len(serials)}")
        return EXIT_OK
    except GateError as exc:
        print(str(exc))
        return exc.code


if __name__ == "__main__":
    sys.exit(main())
