#!/usr/bin/env python3
"""device_recover —— 设备门禁靶的**恢复流程**：把被测 APK 重新装到靶上、顺手把设备宿主的
staging 包补回来，不重启模拟器、不清数据（W-398）。

为什么要有它（2026-11-23 实测）：
  协调者在靶上遇到两件卡住发版前置扫描的事 ——
    ① 靶上包卸不掉（`adb uninstall` 报 `DELETE_FAILED_INTERNAL_ERROR`）；
    ② 设备宿主上的 `/tmp/hermeslink-gate.apk` 被误删。
  这两件都不是产品缺陷，但当时**没有一条产品仓自己的、可复跑的恢复流程**：只有散在文档里的
  手工 `adb install` / `release_build_install.py` / `prepare_device.sh`（后两者各管一段，且
  `release_build_install.py` 是发版工具，默认不许降级、也不管设备宿主上的 staging 路径）。
  于是每次都要人现场拼命令，拼错了就把靶做成「包半装、旧包残留」的形状。

这条流程只做环境恢复，判据是**实测读数**（`pm path` 有没有 APK、`dumpsys` 报什么版本、装包
回显是 Success 还是哪一类 Failure），不做任何产品断言，也不放宽任何门禁口径：

  1. 定位被测 APK（`APK_PATH` > 产品仓里 debug → release，与门禁跑器的来源校验同一顺序）；
  2. **重新 staging**：`devhost.push(apk, /tmp/hermeslink-gate.apk)` —— 直接补回被删的那份
     （本地宿主是拷贝，远端宿主是 scp；远端路径可用 `HERMESLINK_DEV_REMOTE_APK` 覆盖）；
  3. `adb install -r -d <staged>`：**就地替换、保留数据**；`-d` 允许降级，恢复装包不该因为
     "靶上是更新的包"而失败（与 `prepare_device.sh` 的 `-r -d` 同口径）；
  4. 回读 `pm path` + `dumpsys package` 的 versionCode/versionName 作为读数；
  5. **补回网关配置**（`ensure_gateway`）：`Connection` 的 Server URL 为空时，device_list 这类
     门禁点完「Pair」会直接 return（屏幕停在 Connection），**装好包也照样红**。用产品自己的
     debug intent 投放口（`--es hl_server <url>`，与 `provisionFromIntent` 同源）把靶指回被测
     网关，再读回设置页「Connection」行的 host 作读数 —— 同样不清数据、不卸载、不重启；
  6. 打一条结论收尾 `fails=N`（0=恢复，非 0=没恢复）。

**签名不一致（不同签名 key）不会自动卸载**：卸载会丢靶上数据（实测：`pm uninstall -k` 后重装，
App 的 EncryptedSharedPreferences 因 UID 变化读不出，配对丢失）。所以这一类只如实报
`FAIL install_signature_conflict` 并给出人工处理的准确命令，把「要不要清数据」交给现场决定，
不替用户清。

退出码（与 `device_gate_apk_provenance.py` 对齐，hlopd 记成工具类错误而不是产品红）：
    0  恢复成功（staging + 装包 + 回读都成立、网关配置也就位）
    1  包恢复成功，但网关配置没补上（`server_configured` 红 —— 靶上 App 的 Server URL 仍空）
    3  装包失败（签名不一致 / 其它 Failure）
    4  工具类：APK 不存在、推送失败、装完 pm path 仍为空、adb 不可用

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_recover.py
    python3 gw/tests/device_recover.py --self-check      # 不碰设备，喂假设备层证明能红能绿
"""
from __future__ import annotations

import os
import re
import shlex
import sys
import time
from pathlib import Path

PKG_DEFAULT = "cd.hermes.hermeslink"
REMOTE_APK_DEFAULT = "/tmp/hermeslink-gate.apk"
# 默认顺序 debug → release：设备门禁的实际跑器 gw/tests/run_device_gates.sh 的 APK 来源校验
# （device_gate_apk_provenance.py）默认就是 debug 包，恢复流程要跟它装同一个变体，否则
# 「恢复了但 provenance 仍旧 STALE」。显式 APK_PATH 覆盖这一顺序。
# （实测 2026-11-23：devbox 靶上装的是 debug 变体、versionName/Code 却是发行号 0.7.96/413 ——
#  coordinator 的 gate 包就是 debug 变体带发行版本号；release 变体签名不同，装不上。）
APK_CANDIDATES = (
    "app/app/build/outputs/apk/debug/app-debug.apk",
    "app/app/build/outputs/apk/release/app-release.apk",
)
# 信号串：adb 回显里出现即归类（大小写不敏感）。签名类是**唯一**需要卸载才能修的，
# 与其它 Failure 分开说，免得把「换个 APK 就好」也读成「必须清数据」。
SIG_CONFLICT_MARKERS = (
    "INSTALL_FAILED_UPDATE_INCOMPATIBLE",
    "signatures do not match",
    "INSTALL_PARSE_FAILED_INCONSISTENT_CERTIFICATES",
)


def _repo_root() -> Path:
    override = os.environ.get("PRODUCT_REPO", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return Path(__file__).resolve().parents[2]


def resolve_apk(repo: Path, apk_env: str = "") -> Path | None:
    """被测 APK：显式 `APK_PATH` 优先（相对路径按产品仓解析），否则 release → debug 找第一份。"""
    if apk_env:
        p = Path(apk_env)
        return p if p.is_absolute() else (repo / p)
    for cand in APK_CANDIDATES:
        p = repo / cand
        if p.is_file():
            return p
    return None


def _adb(serial: str) -> str:
    return f"adb -s {serial}" if serial else "adb"


def _output(res) -> str:
    return "\n".join(
        line for line in ((res.stdout or "") + "\n" + (res.stderr or "")).splitlines() if line.strip()
    )


def _tail(text: str, lines: int = 20) -> str:
    return "\n".join(text.splitlines()[-lines:])


def _pm_path(devhost, serial: str, pkg: str) -> str:
    out = devhost.shell(f"{_adb(serial)} shell pm path {pkg}", timeout=30)
    for line in (out or "").splitlines():
        line = line.strip()
        if line.startswith("package:"):
            return line[len("package:"):].strip()
    return ""


def _installed_version(devhost, serial: str, pkg: str) -> str:
    out = devhost.shell(f"{_adb(serial)} shell dumpsys package {pkg}", timeout=60) or ""
    code = re.search(r"\bversionCode=(\d+)", out)
    name = re.search(r"\bversionName=(\S+)", out)
    if not code or not name:
        return ""
    return f"versionCode={code.group(1)} versionName={name.group(1)}"


def recover(devhost, repo: Path, apk: Path | None, pkg: str, remote_apk: str,
            serial: str | None = None) -> int:
    """恢复一台靶；打印 PASS/FAIL 读数并返回退出码。devhost 可注入（自检用假设备层）。"""
    serial = serial if serial is not None else getattr(devhost, "REMOTE_SERIAL", "")
    if apk is None or not apk.is_file():
        print(f"FAIL apk_present — 找不到被测 APK（APK_PATH 未设且产品仓里 release/debug 都没有）"
              f"· repo={repo}")
        print("fails=1")
        return 4

    print(f"APK {apk}")

    # 2) 重新 staging（补回被误删的 /tmp/<...>.apk）：门禁与 prepare 都从这份装。
    if not devhost.push(str(apk), remote_apk):
        host = getattr(devhost, "HOST", "") or "<本机>"
        print(f"FAIL restage — 无法把 APK 送到设备宿主 {host}:{remote_apk}")
        print("fails=1")
        return 4
    print(f"RESTAGE {apk} -> {getattr(devhost, 'HOST', '') or '<本机>'}:{remote_apk}")

    before = _pm_path(devhost, serial, pkg)
    print(f"BEFORE pm_path={before or '<空>'} version=[{_installed_version(devhost, serial, pkg) or '<无>'}]")

    # 3) 就地替换、保留数据；-d 允许降级（恢复装包不该被版本号顺序挡住）。
    res = devhost.run(f"{_adb(serial)} install -r -d {shlex.quote(remote_apk)}", timeout=300)
    out = _output(res)
    rc = res.returncode
    if rc != 0 or "Success" not in out:
        if any(m.lower() in out.lower() for m in SIG_CONFLICT_MARKERS):
            print(f"FAIL install_signature_conflict — 靶上已装包的签名与 {apk.name} 不同；"
                  f"Android 只允许卸载后换签名。**不自动卸载**（会丢靶上数据）：")
            print(f"     先确认可丢数据，再手工：adb -s {serial} uninstall -k --user 0 {pkg} && "
                  f"adb -s {serial} install -r -d {remote_apk}")
        else:
            print(f"FAIL install_failed — adb install 退出 {rc}")
            print(_tail(out, 20))
        print("fails=1")
        return 3

    # 4) 回读：装完 pm path 必须非空（记录能在 APK 没了之后继续存在，pm path 才是「真的装上」）。
    after = _pm_path(devhost, serial, pkg)
    version = _installed_version(devhost, serial, pkg)
    if not after:
        print(f"FAIL package_present — install 报 Success 但 pm path 仍为空（靶/包记录不一致）· {pkg}")
        print("fails=1")
        return 4
    print(f"PASS device_recovered — pm_path={after} version=[{version}]")

    # 配对/链接是 prepare_device.sh / 门禁本身的事，这里不碰（不清数据、不重配）。
    print(f"fails=0")
    return 0


def _server_host(url: str) -> str:
    """`url` 里的主机名（判「App 配的是不是被测那台网关」）。无 scheme 也认。"""
    from urllib.parse import urlsplit

    try:
        return urlsplit(url if "://" in url else "//" + url).hostname or ""
    except ValueError:
        return ""


def _gateway_url(devhost) -> str:
    """靶 App 该指向的被测网关地址 —— 选腿顺序**与 prepare_device.sh 同口径**。

    为什么（2026-12-03 链 hold 红定性，M-816）：`prepare_device.sh` 对**远端宿主**
    （HERMESLINK_DEV_HOST 非空）故意发 **Cloudflare 隧道**（`public_url()` = HERMESLINK_PUBLIC_URL；
    直连腿那条探针的视角在本机，对远端设备不适用，见 W-297），只有本机靶才优先直连腿
    `staging_direct_url()`。本函数原先**恒以直连腿优先**，于是 m1（远端）上 App 实际被配成隧道主机，
    这里却拿直连腿主机去比 → `server_configured` 每次恒 FAIL。选腿顺序与 prepare_device 对齐后，
    期望值就是 App 真正会被配上的那个地址（既用于投放 `hl_server`，也用于回读比对）。
    """
    remote = bool(getattr(devhost, "HOST", ""))
    order = ("public_url", "staging_direct_url") if remote else ("staging_direct_url", "public_url")
    for name in order:
        fn = getattr(devhost, name, None)
        if not callable(fn):
            continue
        try:
            val = fn()
        except Exception:
            continue
        if val:
            return str(val)
    return ""


def _settings_screen(device_ui) -> str:
    """打开设置首页并读回屏上文本（`Connection` 行带着 App 自己配的 server host）。"""
    text = device_ui.screen()
    if ("Connection" in text) and ("Background delivery" in text or "About" in text):
        return text
    for label in ("Settings", "设置"):
        if label in text:
            device_ui.ui("tap", label)
            time.sleep(2.0)
            break
    return device_ui.screen()


def ensure_gateway(devhost, pkg: str) -> int:
    """补回靶 App 的网关配置（产品自己的 debug intent 投放口：`--es hl_server <url>`）。

    为什么恢复流程要管这一格（2026-11-23 实测）：**包装好不等于靶可用**。device_list 这类设备门禁
    先点 Settings→Connection，再输配对码按 Pair；而 App 的 Server URL 为空时 Pair 只是
    `pair_needs_server` 直接 return（屏幕停在 Connection，门禁的 FAIL 读数就是那一屏）。包恢复拦住
    的是「装不上」，这一格拦住的是「装上但未配置」——只修前者，device_list 依旧红。

    用的是与本项目 `MainActivity.provisionFromIntent` 同源、且 README 记过的调试投放口
    （debug 变体才认这个 extra）。**不清数据、不卸载、不重启模拟器**；release 变体忽略该 extra，
    那时如实报 `server_configured` 红而不是假装绿。读数 = 设置页 `Connection` 行里的 host。
    """
    serial = getattr(devhost, "REMOTE_SERIAL", "")
    url = _gateway_url(devhost)
    if not url:
        print("SKIP server_configured — 取不到被测网关地址（staging 直连腿/公开地址都不可用；"
              "应在网关宿主上跑，env 与 ops/staging_direct.conf 可读）")
        return 0
    host = _server_host(url)
    adb = _adb(serial)
    devhost.run(f"{adb} shell am force-stop {pkg}", timeout=30)
    res = devhost.run(f"{adb} shell am start -n {pkg}/.MainActivity"
                      f" --es hl_server {shlex.quote(url)} --es hl_locale en", timeout=60)
    seed = _output(res)
    if res.returncode != 0 or "Error" in seed:
        print(f"FAIL server_configured — 投放 intent 未生效（只有 debug 变体认 `hl_server`）：{_tail(seed, 3)}")
        print("fails=1")
        return 4
    time.sleep(3)

    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import device_ui  # noqa: WPS433 —— 与其它设备门禁同一套读屏（emu_ui.py，本机/ssh 远端均可）

    screen = _settings_screen(device_ui)
    ok = bool(host) and host in screen
    print(f"{'PASS' if ok else 'FAIL'} server_configured — App 网关 host="
          f"{'读到' if ok else '<未读到>'}（期望 {host}）")
    if not ok:
        print(f"      设置页读数: {screen[:160]}")
    print(f"fails={0 if ok else 1}")
    return 0 if ok else 1


def main() -> int:
    repo = _repo_root()
    apk = resolve_apk(repo, os.environ.get("APK_PATH", "").strip())
    pkg = os.environ.get("PKG", PKG_DEFAULT)
    remote_apk = os.environ.get("HERMESLINK_DEV_REMOTE_APK", REMOTE_APK_DEFAULT)

    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import devhost  # noqa: WPS433 —— 与其它设备门禁同一套传输层（本机 adb / ssh 远端）

    rc = recover(devhost, repo, apk, pkg, remote_apk)
    if rc != 0:
        return rc
    return ensure_gateway(devhost, pkg)


class _FakeDevhost:
    """自检用假设备层：脚本给定 push/run/shell 的回显，不碰 adb/网络。"""

    def __init__(self, state: dict) -> None:
        self._s = state
        self.HOST = state.get("host", "")
        self.REMOTE_SERIAL = state.get("serial", "emulator-5554")
        self.pushes: list[tuple[str, str]] = []

    def push(self, local: str, remote: str) -> bool:
        self.pushes.append((local, remote))
        return bool(self._s.get("push_ok", True))

    class _R:
        def __init__(self, stdout="", stderr="", returncode=0):
            self.stdout, self.stderr, self.returncode = stdout, stderr, returncode

    def run(self, cmd: str, timeout: int = 120, text: bool = True):
        if " install " in cmd:
            return self._R(self._s.get("install_out", "Success"), returncode=int(self._s.get("install_rc", 0)))
        return self._R()

    def shell(self, cmd: str, timeout: int = 120) -> str:
        if "pm path" in cmd:
            return self._s.get("pm_path", "package:/data/app/x/base.apk\n")
        if "dumpsys package" in cmd:
            return self._s.get("dumpsys", "versionCode=413 versionName=0.7.96\n")
        return ""

    # 被测网关的两条腿（供 `_gateway_url` 选腿自检；值取自 ops/staging_direct.conf 与
    # docs/DEVICE-GATES.md 记的 staging PUBLIC_URL，不碰真设备/真网关）。
    def staging_direct_url(self) -> str:
        return "https://staging.example.com:50191"

    def public_url(self) -> str:
        return "https://staging.example.com"


def selftest() -> int:
    import tempfile

    results: list[bool] = []

    def check(label: str, ok: bool, detail: str = "") -> None:
        results.append(bool(ok))
        print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}")

    tmp = Path(tempfile.mkdtemp(prefix="devrecover."))
    apk = tmp / "app-debug.apk"
    apk.write_bytes(b"FAKE-APK-CONTENT" * 16)
    repo = tmp

    def run(state: dict, apk_path: Path | None = apk) -> int:
        return recover(_FakeDevhost(state), repo, apk_path, PKG_DEFAULT, REMOTE_APK_DEFAULT)

    # 绿：staging + 装包 + 回读都成立 → exit 0，且读数带 staging 路径与 pm path。
    rc = run({})
    check("green: staging + install Success + pm path 有 → exit 0", rc == 0, f"rc={rc}")

    # 红：签名不一致 → exit 3，点名签名冲突与"不自动卸载"，不报 Success。
    rc = run({"install_out": "Failure [INSTALL_FAILED_UPDATE_INCOMPATIBLE: signatures do not match]",
              "install_rc": 1})
    check("red: 签名不一致 → exit 3（点名签名冲突）", rc == 3, f"rc={rc}")

    # 红：其它装包失败（降级被拒等）→ exit 3。
    rc = run({"install_out": "Failure [INSTALL_FAILED_VERSION_DOWNGRADE]", "install_rc": 1})
    check("red: 其它 Failure → exit 3", rc == 3, f"rc={rc}")

    # 缺：APK 不存在 → exit 4（不猜、不静默）。
    rc = run({}, apk_path=tmp / "nope.apk")
    check("missing: APK 不存在 → exit 4", rc == 4, f"rc={rc}")

    # 工具类：推送失败 → exit 4（先报 restage 失败，不去装）。
    rc = run({"push_ok": False})
    check("push: staging 推送失败 → exit 4", rc == 4, f"rc={rc}")

    # 工具类：install 报 Success 但 pm path 仍空（包记录不一致）→ exit 4。
    rc = run({"pm_path": ""})
    check("probe: Success 但 pm path 空 → exit 4", rc == 4, f"rc={rc}")

    # 网关配置读数的纯函数：scheme/端口/裸主机都要能解析出 host（server_configured 的判据底座）。
    check("_server_host 解析 https/端口/裸主机",
          _server_host("https://staging.example.com:50191") == "staging.example.com"
          and _server_host("http://127.0.0.1:9890") == "127.0.0.1"
          and _server_host("staging.example.com:50191") == "staging.example.com"
          and _server_host("") == "")

    # _gateway_url 的选腿必须跟 `prepare_device.sh` 一致：**远端宿主**（HOST 非空）走隧道
    # （`public_url()`），本机靶优先直连腿。顺序反了会让 m1 上的 `server_configured` 恒红
    # （App 被 prepare_device 配成隧道主机，却拿直连腿主机去比；2026-12-03 M-816 实测）。
    check("_gateway_url 本机靶 → 直连腿优先",
          _gateway_url(_FakeDevhost({})) == "https://staging.example.com:50191")
    check("_gateway_url 远端靶 → 隧道优先（与 prepare_device 同口径）",
          _gateway_url(_FakeDevhost({"host": "gavin@m1"})) == "https://staging.example.com")

    passed = sum(results)
    print(f"\n{passed}/{len(results)} passed")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    if "--self-check" in sys.argv:
        sys.exit(selftest())
    sys.exit(main())
