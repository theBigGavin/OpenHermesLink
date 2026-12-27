#!/usr/bin/env python3
"""device_gate_apk_provenance 的单测（#84）。

判据不依赖真设备：注入一个假 devhost（读 FAKE_DEVHOST_JSON 的脚本）来模拟「设备上装的包」，
把 device_gate_apk_provenance.py 当成子进程跑，逐条核对退出码与输出：

    cd ~/hermes_space/hermeslink/gw/tests
    python3 device_gate_apk_provenance_test.py

分支（含多设备）：
    绿  设备包指纹 == 构建产物指纹            → 退出 0，被测串一行 APK_MATCH sha256=<...>
    红  设备包指纹 != 构建产物指纹（旧包）    → 退出 3，APK_STALE: installed=<...> expected=<...>
    红   APK_PATH 指向另一个 apk（同样旧包）  → 退出 3，APK_STALE
    缺   构建产物不存在                        → 退出 4，APK_MISSING
    探针 pm path 读不到（设备没连）           → 退出 4，APK_PROBE_FAIL
    空   adb devices 里没有 device 状态设备   → 退出 4，APK_PROBE_FAIL
    多台 只判被测串（devhost.REMOTE_SERIAL，= HERMESLINK_DEV_SERIAL）：被测 MATCH → 0；
         非被测设备每台一行 APK_INFO、不进退出码（不 pull、不算 sha）；被测串不在列表 → 4
    远端 设备端 sha256sum 正常返回            → 直接用远端指纹判定，devhost.pull 调用 0 次（PULL_COUNT_FILE 计数）
    回落 远端 sha256sum 取不到（垃圾/空/rc!=0）→ 回落 adb pull+本地算，判定与原来一致（pull 被调用）
    清洗 错误行夹在合法 64hex 前              → 仍取合法指纹判定，不调 pull

真设备上的红/绿（真机 ZTE 320525051836 / 模拟器 emulator-5554）见提交说明 —— 本工位无 adb，
这些跑的是注入假设备层的等价闭环。
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

RESULTS: list[bool] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    RESULTS.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {label}{' — ' + detail if detail else ''}")


def sha256_of(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def devices_out(*serials: str) -> str:
    lines = ["List of devices attached"] + [f"{s}\tdevice" for s in serials]
    return "\n".join(lines) + "\n"


FAKE_DEVHOST = '''
import json, os, shutil
from pathlib import Path

_state = json.loads(Path(os.environ["FAKE_DEVHOST_JSON"]).read_text())

# 与真 devhost.py 同一口径：被测串从环境变量读，默认 emulator-5554（不另造默认值）。
REMOTE_SERIAL = os.environ.get("HERMESLINK_DEV_SERIAL", "emulator-5554").strip()

class _R:
    def __init__(self, stdout="", stderr="", returncode=0):
        self.stdout = stdout
        self.stderr = stderr
        self.returncode = returncode

def _serial(cmd):
    if "-s " in cmd:
        return cmd.split("-s ", 1)[1].split(" ", 1)[0].strip()
    return ""

def _dev(cmd):
    return _state.get("per_device", {}).get(_serial(cmd), {})

def _val(cmd, key):
    d = _dev(cmd)
    return d[key] if key in d else _state.get(key, "")

def shell(cmd):
    return run(cmd).stdout

def run(cmd, timeout=120, text=True):
    if "adb devices" in cmd and "-s " not in cmd:
        return _R(_state.get("devices_out", ""))
    if "dumpsys package" in cmd:
        return _R(_val(cmd, "version_out"))
    if "pm path" in cmd:
        return _R(_val(cmd, "pm_path_out"), stderr=_val(cmd, "pm_path_err"))
    if "sha256sum" in cmd:
        rc = int(_val(cmd, "sha_rc") or 0)
        return _R(_val(cmd, "sha_out"), stderr=_val(cmd, "sha_err"), returncode=rc)
    if "pull" in cmd and "-s " in cmd:
        rc = int(_val(cmd, "pull_rc") or 0)
        return _R(stderr=_val(cmd, "pull_err"), returncode=rc)
    return _R()

def pull(remote, local):
    cf = os.environ.get("PULL_COUNT_FILE", "")
    if cf:
        with open(cf, "a", encoding="utf-8") as fh:
            fh.write("pull\\n")
    s = ""
    if "apkprov-installed-" in remote:
        s = remote.split("apkprov-installed-", 1)[1].rsplit(".apk", 1)[0]
    d = _state.get("per_device", {}).get(s, {})
    src = d["installed_apk"] if "installed_apk" in d else _state.get("installed_apk", "")
    if not src or not Path(src).is_file():
        return False
    Path(local).parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, local)
    return True
'''


def make_git_repo(root: Path) -> str:
    (root / "README").write_text("fake product repo\n")
    subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.email", "t@example.com"], check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.name", "t"], check=True)
    subprocess.run(["git", "-C", str(root), "add", "README"], check=True)
    subprocess.run(["git", "-C", str(root), "commit", "-qm", "init"], check=True)
    out = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--short", "main"],
        capture_output=True, text=True, check=True,
    )
    return out.stdout.strip()


def run_provenance(script: Path, fake_dir: Path, state: dict, env_extra: dict) -> tuple[int, str]:
    state_file = fake_dir / "state.json"
    state_file.write_text(json.dumps(state))
    env = dict(os.environ)
    env.update({
        "PYTHONPATH": str(fake_dir) + os.pathsep + env.get("PYTHONPATH", ""),
        "FAKE_DEVHOST_JSON": str(state_file),
        "PKG": "cd.hermes.hermeslink",
        "HERMESLINK_DEV_SERIAL": str(state.get("remote_serial", "emulator-5554")),
    })
    env.update(env_extra)
    proc = subprocess.run(
        [sys.executable, str(script)], capture_output=True, text=True, env=env, timeout=60,
    )
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="apkprov-test."))
    fake_dir = tmp / "fake"
    fake_dir.mkdir()
    (fake_dir / "devhost.py").write_text(FAKE_DEVHOST)

    script_dir = tmp / "script"
    script_dir.mkdir()
    script = script_dir / "device_gate_apk_provenance.py"
    here = Path(__file__).resolve().parent
    script.write_text((here / "device_gate_apk_provenance.py").read_text())

    repo = tmp / "product"
    repo.mkdir()
    main_head = make_git_repo(repo)

    # 构建产物与「设备上装的包」都用临时文件模拟，内容是控制变量。
    expected_apk = tmp / "expected.apk"
    expected_apk.write_bytes(b"EXPECTED-APK-CONTENT-000")
    expected_sha = sha256_of(expected_apk.read_bytes())

    old_installed = tmp / "old-installed.apk"
    old_installed.write_bytes(b"OLD-STALE-APK-CONTENT")
    old_sha = sha256_of(old_installed.read_bytes())

    same_installed = tmp / "same-installed.apk"
    same_installed.write_bytes(expected_apk.read_bytes())

    version_out = ("versionCode=282 minSdk=26 targetSdk=34\nversionName=0.5.9\n")
    pm_path = "package:/data/app/cd.hermes.hermeslink-abc123/base.apk\n"

    SERIAL = "emulator-5554"
    base_env = {"PRODUCT_REPO": str(repo), "APK_PATH": str(expected_apk)}
    base_state = {
        "devices_out": devices_out(SERIAL),
        "version_out": version_out,
        "pm_path_out": pm_path,
    }

    # 绿：设备装的是当前 main 的包 → APK_MATCH，退出 0。
    rc, out = run_provenance(script, fake_dir, {**base_state, "installed_apk": str(same_installed)}, base_env)
    check("green: 指纹一致 → APK_MATCH + exit 0",
          rc == 0 and f"APK_MATCH [{SERIAL}] sha256={expected_sha}" in out,
          f"rc={rc}")
    print("    stdout: " + out.strip().replace("\n", "\n            "))

    # 红 1：设备装的是旧包 → APK_STALE + exit 3，且带版本信息与 main 头。
    rc, out = run_provenance(script, fake_dir, {**base_state, "installed_apk": str(old_installed)}, base_env)
    check("red: 设备旧包 → APK_STALE + exit 3",
          rc == 3 and f"APK_STALE [{SERIAL}]: installed={old_sha} expected={expected_sha}" in out,
          f"rc={rc}")
    check("red: APK_STALE 里带 versionCode/versionName 与 main 头",
          "versionCode=282" in out and "versionName=0.5.9" in out and main_head in out)
    print("    stdout: " + out.strip().replace("\n", "\n            "))

    # 红 2：APK_PATH 指向另一个 apk（同样是「设备装的和产物对不上」）→ 退出 3。
    other_apk = tmp / "other.apk"
    other_apk.write_bytes(b"ANOTHER-BUILD-ARTIFACT")
    other_sha = sha256_of(other_apk.read_bytes())
    rc, out = run_provenance(
        script, fake_dir,
        {**base_state, "installed_apk": str(same_installed)},
        {"PRODUCT_REPO": str(repo), "APK_PATH": str(other_apk)},
    )
    check("red: APK_PATH 指到另一个 apk → APK_STALE + exit 3",
          rc == 3 and f"expected={other_sha}" in out and "APK_STALE" in out,
          f"rc={rc}")
    print("    stdout: " + out.strip().replace("\n", "\n            "))

    # 缺：构建产物不存在 → APK_MISSING + exit 4，不猜。
    missing = tmp / "does-not-exist.apk"
    rc, out = run_provenance(script, fake_dir, base_state,
                             {"PRODUCT_REPO": str(repo), "APK_PATH": str(missing)})
    check("missing: 产物不存在 → APK_MISSING + exit 4",
          rc == 4 and "APK_MISSING" in out and "不猜" in out,
          f"rc={rc}")
    print("    stdout: " + out.strip().replace("\n", "\n            "))

    # 探针：pm path 读不到（设备没连/没装）→ APK_PROBE_FAIL + exit 4。
    rc, out = run_provenance(script, fake_dir, {**base_state, "pm_path_out": ""}, base_env)
    check("probe: pm path 为空 → APK_PROBE_FAIL + exit 4",
          rc == 4 and "APK_PROBE_FAIL" in out,
          f"rc={rc}")
    print("    stdout: " + out.strip().replace("\n", "\n            "))

    # 空：adb devices 里没有任何 device 状态设备 → APK_PROBE_FAIL + exit 4。
    rc, out = run_provenance(script, fake_dir,
                             {**base_state, "devices_out": devices_out()}, base_env)
    check("empty: 无 device 设备 → APK_PROBE_FAIL + exit 4",
          rc == 4 and "APK_PROBE_FAIL" in out,
          f"rc={rc}")
    print("    stdout: " + out.strip().replace("\n", "\n            "))

    # ---- 多台按「被测 serial」划界（T-17）：只有 devhost.REMOTE_SERIAL 那一台进退出码 ----
    PHONE = "320525051836"

    # 两台都一致 → exit 0：被测一行 APK_MATCH，另一台只 APK_INFO（不判定），小结带范围。
    rc, out = run_provenance(script, fake_dir, {
        **base_state, "devices_out": devices_out(PHONE, SERIAL),
        "installed_apk": str(same_installed),
    }, base_env)
    check("multi: 两台都一致 → 被测 APK_MATCH + 另一台 APK_INFO + exit 0",
          rc == 0
          and f"APK_MATCH [{SERIAL}] sha256={expected_sha}" in out
          and f"APK_INFO [{PHONE}] 非被测设备（被判测串 {SERIAL} 排除），不参与判定" in out
          and f"APK_STALE [{PHONE}]" not in out
          and f"小结：被测 {SERIAL} APK_MATCH，另有 1 台非被测设备未参与判定" in out,
          f"rc={rc}")
    print("    stdout: " + out.strip().replace("\n", "\n            "))

    # 真机（非被测）装旧包、模拟器一致 → exit 0：旧包只打 APK_INFO，不得判成 APK_STALE。
    rc, out = run_provenance(script, fake_dir, {
        **base_state, "devices_out": devices_out(PHONE, SERIAL),
        "per_device": {PHONE: {"installed_apk": str(old_installed)},
                       SERIAL: {"installed_apk": str(same_installed)}},
    }, base_env)
    check("multi: 非被测真机旧包 + 被测一致 → exit 0（APK_INFO，不判 STALE）",
          rc == 0
          and f"APK_INFO [{PHONE}] 非被测设备（被判测串 {SERIAL} 排除），不参与判定" in out
          and f"APK_STALE [{PHONE}]" not in out
          and f"APK_MATCH [{SERIAL}] sha256={expected_sha}" in out,
          f"rc={rc}")
    print("    stdout: " + out.strip().replace("\n", "\n            "))

    # 被测串（模拟器）装旧包、真机一致 → exit 3：APK_STALE [emulator-5554]。
    rc, out = run_provenance(script, fake_dir, {
        **base_state, "devices_out": devices_out(PHONE, SERIAL),
        "per_device": {PHONE: {"installed_apk": str(same_installed)},
                       SERIAL: {"installed_apk": str(old_installed)}},
    }, base_env)
    check("multi: 被测串旧包 + 非被测真机一致 → APK_STALE [被测] + exit 3",
          rc == 3
          and f"APK_STALE [{SERIAL}]: installed={old_sha} expected={expected_sha}" in out
          and f"APK_INFO [{PHONE}]" in out
          and f"小结：被测 {SERIAL} APK_STALE，另有 1 台非被测设备未参与判定" in out,
          f"rc={rc}")
    print("    stdout: " + out.strip().replace("\n", "\n            "))

    # 真机（非被测）pm path 读不到、模拟器一致 → exit 0：读不到的那台不参与判定。
    rc, out = run_provenance(script, fake_dir, {
        **base_state, "devices_out": devices_out(PHONE, SERIAL),
        "per_device": {PHONE: {"pm_path_out": ""},
                       SERIAL: {"installed_apk": str(same_installed)}},
    }, base_env)
    check("multi: 非被测真机 pm path 为空 + 被测一致 → exit 0",
          rc == 0
          and f"APK_INFO [{PHONE}]" in out
          and f"APK_PROBE_FAIL [{PHONE}]" not in out
          and f"APK_MATCH [{SERIAL}] sha256={expected_sha}" in out,
          f"rc={rc}")
    print("    stdout: " + out.strip().replace("\n", "\n            "))

    # 被测串 pm path 读不到 → APK_PROBE_FAIL [被测] + exit 4（fail-closed）。
    rc, out = run_provenance(script, fake_dir, {
        **base_state, "devices_out": devices_out(PHONE, SERIAL),
        "per_device": {PHONE: {"installed_apk": str(same_installed)},
                       SERIAL: {"pm_path_out": ""}},
    }, base_env)
    check("multi: 被测串 pm path 为空 → APK_PROBE_FAIL [被测] + exit 4",
          rc == 4
          and f"APK_PROBE_FAIL [{SERIAL}]" in out
          and f"APK_INFO [{PHONE}]" in out,
          f"rc={rc}")
    print("    stdout: " + out.strip().replace("\n", "\n            "))

    # 被测串不在 adb devices 的 device 列表里 → APK_PROBE_FAIL + exit 4（查不到 ≠ 没问题）。
    rc, out = run_provenance(script, fake_dir, {
        **base_state, "devices_out": devices_out(PHONE, SERIAL),
        "remote_serial": "emulator-5556",
        "installed_apk": str(same_installed),
    }, base_env)
    check("offlist: 被测串不在在线列表 → APK_PROBE_FAIL + exit 4",
          rc == 4
          and "APK_PROBE_FAIL: 被测设备 emulator-5556 不在在线列表里" in out
          and PHONE in out and SERIAL in out,
          f"rc={rc}")
    print("    stdout: " + out.strip().replace("\n", "\n            "))

    # ---- 远端算指纹（T-11）：设备端 sha256sum 正常 → 不 pull（远端宿主走 frp，10MB scp 回本机必超时） ----
    pull_count = tmp / "pull_count.txt"
    env_cnt = {**base_env, "PULL_COUNT_FILE": str(pull_count)}
    base_apk_in_path = "/data/app/cd.hermes.hermeslink-abc123/base.apk"

    def pulls_seen() -> int:
        return pull_count.read_text().count("pull") if pull_count.exists() else 0

    # a1：远端 sha256sum 正常返回且与产物一致 → APK_MATCH + exit 0，devhost.pull 调用 0 次。
    #     base_state 里没有 installed_apk：一旦真去 pull，假 pull 会返回 False → PROBE_FAIL，双重兜底。
    pull_count.write_text("")
    sha_line = f"{expected_sha}  {base_apk_in_path}\r\n"
    rc, out = run_provenance(script, fake_dir, {**base_state, "sha_out": sha_line}, env_cnt)
    check("remote-sha: 远端 sha256sum 正常一致 → APK_MATCH + exit 0，devhost.pull 调用 0 次",
          rc == 0 and f"APK_MATCH [{SERIAL}] sha256={expected_sha}" in out and pulls_seen() == 0,
          f"rc={rc} pull_calls={pulls_seen()}")
    print("    stdout: " + out.strip().replace("\n", "\n            "))

    # a2：远端指纹合法但不一致 → APK_STALE + exit 3，同样 0 次 pull。
    pull_count.write_text("")
    rc, out = run_provenance(script, fake_dir, {**base_state, "sha_out": f"{old_sha}  {base_apk_in_path}\r\n"}, env_cnt)
    check("remote-sha: 远端指纹不一致 → APK_STALE + exit 3，devhost.pull 调用 0 次",
          rc == 3 and f"APK_STALE [{SERIAL}]: installed={old_sha} expected={expected_sha}" in out and pulls_seen() == 0,
          f"rc={rc} pull_calls={pulls_seen()}")
    print("    stdout: " + out.strip().replace("\n", "\n            "))

    # 清洗：错误行夹在合法 64hex 前 → 仍取合法指纹判 MATCH，不调 pull。
    pull_count.write_text("")
    mixed = "error: insufficient storage\r\n" + sha_line
    rc, out = run_provenance(script, fake_dir, {**base_state, "sha_out": mixed}, env_cnt)
    check("sanitize: 错误行夹在合法 hex 前 → 取 64 位 hex 判 APK_MATCH，pull 调用 0 次",
          rc == 0 and f"APK_MATCH [{SERIAL}] sha256={expected_sha}" in out and pulls_seen() == 0,
          f"rc={rc} pull_calls={pulls_seen()}")
    print("    stdout: " + out.strip().replace("\n", "\n            "))

    # b1：远端没有 sha256sum（stdout 只有错误行）→ 回落 pull+本地算，旧包仍 APK_STALE + exit 3（与原来一致）。
    pull_count.write_text("")
    rc, out = run_provenance(script, fake_dir,
                             {**base_state, "sha_out": "sha256sum: not found\r\n",
                              "installed_apk": str(old_installed)},
                             env_cnt)
    check("fallback: 远端输出垃圾 → 回落 pull+本地算，旧包仍 APK_STALE + exit 3",
          rc == 3 and f"APK_STALE [{SERIAL}]: installed={old_sha} expected={expected_sha}" in out and pulls_seen() >= 1,
          f"rc={rc} pull_calls={pulls_seen()}")
    print("    stdout: " + out.strip().replace("\n", "\n            "))

    # b2：远端 rc!=0（老设备命令失败）→ 回落 pull+本地算，一致包仍 APK_MATCH + exit 0（与原来一致）。
    pull_count.write_text("")
    rc, out = run_provenance(script, fake_dir,
                             {**base_state, "sha_out": "", "sha_rc": "1",
                              "installed_apk": str(same_installed)},
                             env_cnt)
    check("fallback: 远端 rc!=0 取不到 → 回落 pull+本地算，一致包仍 APK_MATCH + exit 0",
          rc == 0 and f"APK_MATCH [{SERIAL}] sha256={expected_sha}" in out and pulls_seen() >= 1,
          f"rc={rc} pull_calls={pulls_seen()}")
    print("    stdout: " + out.strip().replace("\n", "\n            "))

    # 多台 + 远端算：只认被测串（远端指纹一致 → MATCH），另一台 APK_INFO，全程 0 次 pull。
    pull_count.write_text("")
    rc, out = run_provenance(script, fake_dir, {
        **base_state, "devices_out": devices_out(PHONE, SERIAL),
        "sha_out": sha_line,
    }, env_cnt)
    check("remote-sha multi: 只判被测串 → 被测 APK_MATCH + 另一台 APK_INFO + exit 0，pull 调用 0 次",
          rc == 0
          and f"APK_MATCH [{SERIAL}] sha256={expected_sha}" in out
          and f"APK_INFO [{PHONE}] 非被测设备（被判测串 {SERIAL} 排除），不参与判定" in out
          and f"APK_STALE [{PHONE}]" not in out
          and pulls_seen() == 0,
          f"rc={rc} pull_calls={pulls_seen()}")
    print("    stdout: " + out.strip().replace("\n", "\n            "))

    passed = sum(RESULTS)
    print(f"\n{passed}/{len(RESULTS)} passed")
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
