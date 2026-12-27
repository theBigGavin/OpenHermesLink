#!/usr/bin/env python3
"""devhost 远端 adb 解析的单测（M-485）。

**为什么有它**：跑器前置 `devhost.device_present()` 在远端靶上必须能解析出 adb，而 macOS 的
非交互 ssh 里 adb 不在 PATH（`command -v adb` 为空），只在 `~/Library/Android/sdk/platform-tools`。
解析口径必须与治理侧唯一入口 `ops/lib/env_facts.sh` 的 `ef_adb_remote` **同一份规则**，否则
「prepare_device 说就绪、跑器说没设备」会再次把设备门禁整轮判成假红。

本单测**不碰真设备、不碰网络**：造一个假 `ssh`/`scp`（放在 PATH 前缀），在假远端上模拟三种宿主：
  mac   adb 只在 `$HOME/Library/Android/sdk/platform-tools`（不在 PATH）   → device_present() == True
  brew  adb 只经 `command -v adb` 可见（非标准目录）                       → device_present() == True
  none  哪里都没有 adb                                                     → device_present() == False（干净，不抛 traceback）

    cd <repo>/gw/tests && python3 devhost_test.py
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

RESULTS: list[bool] = []
GW_TESTS = Path(__file__).resolve().parent


def check(label: str, ok: bool, detail: str = "") -> None:
    RESULTS.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {label}{' — ' + detail if detail else ''}")


FAKE_ADB = "#!/bin/sh\necho 'List of devices attached'\nprintf 'emulator-5554\\tdevice\\n'\n"
FAKE_SCP = "#!/bin/sh\nexit 0\n"
# ssh [-o BatchMode=yes] <host> <cmd>：忽略选项，把 <cmd> 交给假远端 shell（PATH 由 profile 定）。
FAKE_SSH = """#!/bin/sh
shift 2
host="$1"; cmd="$2"
prof="$FR_PROFILES/$host"
[ -f "$prof" ] || { echo "fake ssh: unknown host $host" >&2; exit 255; }
. "$prof"
HOME="$FR_HOME" PATH="$FR_PATH" /bin/sh -c "$cmd"
"""


def write_exec(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(0o755)


def profile(root: Path, name: str, home: Path, path_dirs: list[str]) -> None:
    (root / "profiles").mkdir(parents=True, exist_ok=True)
    (root / "profiles" / name).write_text(
        f"FR_HOME={home}\nFR_PATH={':'.join(path_dirs)}\n"
    )


def run_preflight(root: Path, host: str) -> tuple[int, str]:
    """跑跑器真正的那条前置命令：`import devhost; exit(0 if device_present() else 1)`。"""
    env = dict(os.environ)
    env.pop("HERMESLINK_GW_BASE", None)  # 别让导入期护栏受外部影响
    env["PATH"] = os.pathsep.join([str(root / "bin"), "/usr/bin", "/bin"])
    env["FR_PROFILES"] = str(root / "profiles")
    env["HERMESLINK_DEV_HOST"] = host
    env["HERMESLINK_DEV_SERIAL"] = "emulator-5554"
    code = ("import sys; sys.path.insert(0, %r); import devhost; "
            "sys.exit(0 if devhost.device_present() else 1)" % str(GW_TESTS))
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                          env=env, timeout=60)
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def env_facts_rule() -> str:
    """唯一入口 `env_facts.sh adb-remote` 的规则（没有治理仓时返回 ''）。"""
    sh = Path.home() / "hermes_space" / "hermeslink-infra" / "ops" / "lib" / "env_facts.sh"
    if not sh.is_file():
        return ""
    try:
        out = subprocess.run(["bash", str(sh), "adb-remote"], capture_output=True,
                             text=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return ""
    return (out.stdout or "").strip() if out.returncode == 0 else ""


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="devhost-test."))
    write_exec(tmp / "bin" / "ssh", FAKE_SSH)
    write_exec(tmp / "bin" / "scp", FAKE_SCP)

    # mac：adb 只在 $HOME/Library/Android/sdk/platform-tools，且不在 PATH。
    mac_home = tmp / "mac_home"
    write_exec(mac_home / "Library" / "Android" / "sdk" / "platform-tools" / "adb", FAKE_ADB)
    profile(tmp, "macfake", mac_home, ["/usr/bin", "/bin"])

    # brew：adb 在非标准目录（只经 PATH 可见），不在两个 SDK 目录之一。
    brew_home = tmp / "brew_home"
    brew_home.mkdir(parents=True, exist_ok=True)
    brew_bin = tmp / "brew_bin"
    write_exec(brew_bin / "adb", FAKE_ADB)
    profile(tmp, "brewfake", brew_home, [str(brew_bin), "/usr/bin", "/bin"])

    # none：哪里都找不到 adb。
    none_home = tmp / "none_home"
    none_home.mkdir(parents=True, exist_ok=True)
    profile(tmp, "nonefake", none_home, ["/usr/bin", "/bin"])

    rc, out = run_preflight(tmp, "macfake")
    check("mac: adb 只在 ~/Library/Android/sdk、不在 PATH → device_present True（跑器不拒跑）",
          rc == 0, f"rc={rc}")
    if rc != 0:
        print("    output: " + out.strip().replace("\n", "\n            "))

    rc, out = run_preflight(tmp, "brewfake")
    check("brew: adb 经 command -v 可见（非标准目录）→ device_present True",
          rc == 0, f"rc={rc}")
    if rc != 0:
        print("    output: " + out.strip().replace("\n", "\n            "))

    rc, out = run_preflight(tmp, "nonefake")
    check("none: 哪里都没有 adb → device_present False 且不抛 traceback（前置契约是 bool）",
          rc == 1 and "Traceback" not in out, f"rc={rc}")
    if rc != 1 or "Traceback" in out:
        print("    output: " + out.strip().replace("\n", "\n            "))

    # 口径一致性：内联兜底规则必须与唯一入口 ef_adb_remote 逐字相同（治理仓缺则跳过）。
    sys.path.insert(0, str(GW_TESTS))
    import devhost  # noqa: E402

    want = env_facts_rule()
    if want:
        check("口径一致：devhost 内联兜底 == ops/lib/env_facts.sh 的 adb-remote",
              devhost._ADB_REMOTE_FALLBACK == want,
              f"devhost={devhost._ADB_REMOTE_FALLBACK!r} env_facts={want!r}")
    else:
        check("口径一致：治理仓 env_facts.sh 不可用 → 跳过比对（内联规则仍可用）",
              "ADB_DIR" in devhost.REMOTE_PATH_EXPORT or "A=" in devhost.REMOTE_PATH_EXPORT)
    check("远端前缀：在远端 shell 里按解析出的目录补 PATH（不是裸 adb）",
          devhost.REMOTE_PATH_EXPORT.startswith(devhost._remote_adb_rule())
          and 'export PATH="$ADB_DIR:' in devhost.REMOTE_PATH_EXPORT)

    # 跑器池清单（`--dev-targets` → `HL_DEVICE_SHARD_TARGETS`）也是靶真源（M-811 续）：那批用
    # 通用 M-440 模板的设备壳不 source device_gate_shell.sh，池选择到不了本体；本模块按
    # target_registry 的 id→host 解析，让同一条 `--kind check` run 里所有设备门禁打在同一台靶上。
    reg = tmp / "target_registry.tsv"
    reg.write_text("mini2-avd\tmini2\temulator-5554\nloc-avd\t<local>\temulator-5554\n")
    saved = {k: os.environ.get(k) for k in
             ("HL_DEVICE_SHARD_TARGETS", "HL_TARGET_REGISTRY", "HERMESLINK_DEV_HOST")}
    os.environ.pop("HERMESLINK_DEV_HOST", None)          # 让它走池清单这条
    os.environ["HL_TARGET_REGISTRY"] = str(reg)
    shard_cases = [
        ("命中 AVD → 宿主", "mini2-avd", "mini2"),
        ("未命中 → None（回落 conf）", "nope-avd", None),
        ("<local> → 空串（本机）", "loc-avd", ""),
        ("未指定 → None", "", None),
    ]
    for label, ids, want in shard_cases:
        if ids:
            os.environ["HL_DEVICE_SHARD_TARGETS"] = ids
        else:
            os.environ.pop("HL_DEVICE_SHARD_TARGETS", None)
        got = devhost._shard_target_host()
        check(f"池清单解析：{label}", got == want, f"got={got!r} want={want!r}")
    for k, v in saved.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v

    # 默认靶真源 = 注册表 priority 最小的一条（与 ops/dev.sh / env_facts.sh:ef_host 同源）：
    # 本模块过去只看 ops/device_host.conf，于是同机两默认各挑一台（2026-12-12 实测：
    # `env_facts.sh host` → mini2（靶 App 0.7.102），本模块 → gavin@m1（靶 App 0.1.0 桩）
    # ⇒ device_stop_button 等 M-440 模板壳打在一台没装真 App 的靶上，逐条报成产品红）。
    reg2 = tmp / "target_registry2.tsv"
    reg2.write_text(
        "id\thost\tserial\tandroid\tkind\tuplink\tallow\tdeny\ttag\tpriority\n"
        "slow-avd\tslowhost\temulator-5554\t14\tavd\tnone\t\t\ttarget=slow-avd\t9\n"
        "fast-avd\tfasthost\temulator-5554\t34\tavd\tnone\t\t\ttarget=fast-avd\t1\n"
        "loc-avd\t<local>\temulator-5554\t34\tavd\tnone\t\t\ttarget=loc-avd\t3\n")
    saved2 = {k: os.environ.get(k) for k in
              ("HL_DEVICE_SHARD_TARGETS", "HL_TARGET_REGISTRY", "HERMESLINK_DEV_HOST",
               "HERMESLINK_DEV_SERIAL", "HL_DEVICE_HOST_CONF")}
    os.environ.pop("HERMESLINK_DEV_HOST", None)
    os.environ.pop("HERMESLINK_DEV_SERIAL", None)
    os.environ.pop("HL_DEVICE_SHARD_TARGETS", None)
    os.environ["HL_TARGET_REGISTRY"] = str(reg2)
    got = devhost._registry_default()
    check("注册表默认：priority 最小的一条 (host, serial)",
          got == ("fasthost", "emulator-5554"), f"got={got!r}")
    check("注册表默认：host 解析进 _default_device_host（不再只看 conf）",
          devhost._default_device_host() == "fasthost",
          f"got={devhost._default_device_host()!r}")

    # 表缺 → 回落 ops/device_host.conf 第一条非注释行（老行为逐字不变）。
    os.environ["HL_TARGET_REGISTRY"] = str(tmp / "no-such-registry.tsv")
    conf = tmp / "device_host.conf"
    conf.write_text("# comment\ngavin@m1\n")
    os.environ["HL_DEVICE_HOST_CONF"] = str(conf)
    check("表缺 → 回落 ops/device_host.conf（老行为）",
          devhost._default_device_host() == "gavin@m1",
          f"got={devhost._default_device_host()!r}")

    # 注册表首条是 <local> → 空串（本机 AVD），不是回落 conf。
    reg3 = tmp / "target_registry3.tsv"
    reg3.write_text("loc-avd\t<local>\temulator-5554\t34\tavd\tnone\t\t\ttarget=loc-avd\t1\n")
    os.environ["HL_TARGET_REGISTRY"] = str(reg3)
    check("<local> 默认 → 空串（本机 AVD）",
          devhost._default_device_host() == "",
          f"got={devhost._default_device_host()!r}")
    for k, v in saved2.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v

    passed = sum(RESULTS)
    print(f"\n{passed}/{len(RESULTS)} passed")
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
