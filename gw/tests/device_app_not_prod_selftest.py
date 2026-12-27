#!/usr/bin/env python3
"""device_app_not_prod_selftest —— 证明「设备靶 App 不许打生产网关」的护栏**能红能绿**（A-376）。

由来（2026-11-18 事故后续）：生产网关（127.0.0.1:8890，库 hermeslink）的 nodes 表被注册了 60 个
测试节点（node_id=lo-node-<epoch>、agent_version='test'）。A-352 已在 gw/tests/devhost.py 给
**夹具**加了硬护栏，但当时留下的残余是**设备靶 App 的驱动**：app/tools/emu_drive.py 的
`SERVER = "https://gateway.example.com"` 与 gw/tests/emu_setup.py 的
`DIRECT = "https://203.0.113.10:50191"` 把设备的 Server URL / 直连地址**写死成生产**，而夹具
已按被测网关（staging）播种 —— 设备拿着被测网关的凭据去问生产，并把它自己的地址写成生产。

本门禁是**纯静态 + 纯函数**，不碰设备、不连网关（lane 沙箱可跑）：
  A. 静态扫描两个驱动：`SERVER` / `DIRECT` 不许被赋值成生产地址字面量；
  B. 运行护栏：import 真实驱动，验 prod_marker 认得出生产、require_staging 拒绝生产、
     驱动解析出的 SERVER 不是生产；
  B2/B3. 进程环境层（hermetic 子进程，env 文件来源已隔离）：喂生产 PUBLIC_URL 必须被拒（B2），
     喂 staging 必须放行（B3，正向控制）—— 保证 B2 落在「进程环境回落路径」而非被宿主 env 文件盖住；
  C. 反向夹具：把「旧码形状」的合成源 / 合成 URL 喂进去必须被判红 —— 保证绿不是空转。

旧码上 A、B 必红（SERVER=生产、DIRECT=生产直连腿）；改后全绿。C 保证判据非空。

    python3 gw/tests/device_app_not_prod_selftest.py
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DRIVER = REPO / "app" / "tools" / "emu_drive.py"
SETUP = REPO / "gw" / "tests" / "emu_setup.py"

# 与 app/tools/emu_drive.py / gw/tests/devhost.py 同一份生产标记（主机优先于端口）。
PROD_HOSTS = ("gateway.example.com", "gw.example.com", "203.0.113.10")
PROD_PORTS = ("8890", "50191", "50192", "50193")
# staging 直连腿与 prod 共享端口 50191，主机名点名的就是 staging → 放行（#297 跨仓依赖）。
STAGING_HOSTS = ("staging.example.com",)

results: list[bool] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f" — {detail}" if detail else ""), flush=True)


def scan_hardcoded_prod(source: str, var: str) -> list[str]:
    """在源码里找「把 `var` 直接赋值成生产地址字面量」的行。

    只认赋值右侧的**字面量**（`VAR = "http…"`），并跳过注释行 —— 护栏自己的标记表
    （PROD_HOSTS / PROD_PORTS）与说明注释不算违规。
    """
    hits: list[str] = []
    for i, line in enumerate(source.splitlines(), 1):
        s = line.strip()
        if s.startswith("#"):
            continue
        m = re.match(rf"{re.escape(var)}\s*=\s*[\"']([^\"']+)[\"']", s)
        if not m:
            continue
        url = m.group(1)
        if any(h in url for h in PROD_HOSTS) or any(f":{p}" in url for p in PROD_PORTS):
            hits.append(f"line {i}: {s}")
    return hits


def prod_marker(url: str) -> str:
    if not url:
        return ""
    from urllib.parse import urlsplit

    u = urlsplit(url if "://" in url else "//" + url, scheme="http")
    host = (u.hostname or "").lower()
    try:
        port = u.port
    except ValueError:
        port = None
    if host in PROD_HOSTS:
        return f"host {host}"
    if host in STAGING_HOSTS:
        return ""   # 主机优先：staging 直连腿与 prod 共享端口，放行
    if port is not None and str(port) in PROD_PORTS:
        return f"port {port}"
    return ""


def refuses(mod, url: str) -> bool:
    try:
        mod.require_staging(url)
    except SystemExit:
        return True
    return False


def run_driver_child(public_url: str) -> subprocess.CompletedProcess:
    """在**隔离了 env 文件来源**的子进程里 import 真实驱动，读它解析出的 SERVER。

    为什么不能让子进程直接继承宿主的 env 文件：`emu_drive.env_value()` 先读被测网关的 env
    文件（GW_ENVS：9890→staging、8890→生产），读不到才回落到进程环境。宿主/主仓存在
    `~/.hermes/hermeslink-gw-staging.env`，它里面的 HERMESLINK_PUBLIC_URL 会盖住这里显式喂进去的
    生产串 —— 护栏根本碰不到生产，B2 于是「沙箱绿、主仓红」。所以这里：
      * HOME 指到一个**新建的空目录**（`GW_ENVS` 由 `Path.home()` 派生，空目录里没有对应 env 文件）；
      * HERMESLINK_GW_BASE 再指到一个没有 env 文件的端口（对不上 GW_ENVS 任一键），双保险。
    这样 `env_value()` 只能回落到进程环境，B2 才真的落在「进程环境回落路径」这条分支上。
    """
    home = tempfile.mkdtemp(prefix="hl-not-prod-home-")
    try:
        child_env = dict(os.environ)
        child_env.pop("HERMESLINK_ALLOW_PROD_TESTS", None)
        child_env["HOME"] = home
        child_env["HERMESLINK_GW_BASE"] = "http://127.0.0.1:1"
        child_env["HERMESLINK_PUBLIC_URL"] = public_url
        child_env.pop("HERMESLINK_DEVICE_SERVER_URL", None)
        child_env.pop("HERMESLINK_DEVICE_DIRECT_URL", None)
        child_env.pop("HERMESLINK_DIRECT_URLS", None)
        return subprocess.run(
            [sys.executable, "-c",
             f"import sys; sys.path.insert(0, {str(REPO / 'app' / 'tools')!r}); "
             "import emu_drive; print('SERVER=' + emu_drive.SERVER)"],
            capture_output=True, text=True, env=child_env, timeout=30)
    finally:
        shutil.rmtree(home, ignore_errors=True)


def child_server(proc: subprocess.CompletedProcess) -> str:
    for line in (proc.stdout or "").splitlines():
        if line.startswith("SERVER="):
            return line.split("=", 1)[1].strip()
    return ""


def main() -> int:
    # 硬护栏的豁免开关不许在本门禁里生效，否则「拒绝生产」这条断言测不出来。
    os.environ.pop("HERMESLINK_ALLOW_PROD_TESTS", None)

    # --- A. 静态扫描：驱动里不许把 SERVER / DIRECT 写死成生产 --------------------------
    drv = DRIVER.read_text(encoding="utf-8")
    setup = SETUP.read_text(encoding="utf-8")
    srv_hits = scan_hardcoded_prod(drv, "SERVER")
    check("emu_drive.py 不把 SERVER 写死成生产", not srv_hits,
          "; ".join(srv_hits) or "无写死生产 Server")
    dir_hits = scan_hardcoded_prod(setup, "DIRECT")
    check("emu_setup.py 不把 DIRECT 写死成生产直连腿", not dir_hits,
          "; ".join(dir_hits) or "无写死生产直连")

    # --- B. 运行护栏：import 真实驱动，验它认得出、拒得了生产 ---------------------------
    # hermetic：本门禁证的是**护栏**，不是「跑门禁的这台机此刻 env 恰好是 staging」。lane 沙箱/
    # 宿主会把**生产 env**导进进程环境（本 lane 实测 HERMESLINK_PUBLIC_URL=https://gateway.example.com、
    # HERMESLINK_DIRECT_URLS=https://203.0.113.10:50191），驱动照单全收就会指到生产 —— 这正是
    # 泄漏入口。所以先把网关来源钉成 staging 起点，生产串改由下面的反向夹具（含子进程那条）显式喂。
    os.environ.pop("HERMESLINK_GW_BASE", None)
    os.environ["HERMESLINK_PUBLIC_URL"] = "https://staging.example.com"
    os.environ.pop("HERMESLINK_DIRECT_URLS", None)
    os.environ.pop("HERMESLINK_DEVICE_SERVER_URL", None)
    os.environ.pop("HERMESLINK_DEVICE_DIRECT_URL", None)
    sys.path.insert(0, str(REPO / "app" / "tools"))
    try:
        import emu_drive  # noqa: E402
    except SystemExit as exc:  # 驱动 import 时就拒绝生产 —— 本身就是护栏在起作用，但断言要能读
        check("emu_drive 能被 import（护栏在 import 时拒绝生产 base）", False,
              f"require_staging 在 import 时退出：{exc}")
        emu_drive = None

    if emu_drive is not None:
        if not (hasattr(emu_drive, "prod_marker") and hasattr(emu_drive, "require_staging")):
            check("emu_drive 暴露 prod_marker / require_staging 生产护栏", False,
                  "缺少护栏函数（旧码没有生产护栏）")
        else:
            check("prod_marker 认得出生产 server（主机）",
                  emu_drive.prod_marker("https://gateway.example.com") != "")
            check("prod_marker 认得出生产直连腿（端口）",
                  emu_drive.prod_marker("https://203.0.113.10:50191") != "")
            check("prod_marker 不误伤 staging 本机",
                  emu_drive.prod_marker("http://127.0.0.1:9890") == "")
            check("prod_marker 不误伤 staging 公开地址",
                  emu_drive.prod_marker("https://staging.example.com") == "")
            check("prod_marker 主机优先放行 staging 直连腿（端口与 prod 共享 50191）",
                  emu_drive.prod_marker("https://staging.example.com:50191") == "")
            check("require_staging 放行 staging 直连腿",
                  not refuses(emu_drive, "https://staging.example.com:50191"))
            check("require_staging 拒绝生产 server",
                  refuses(emu_drive, "https://gateway.example.com"))
            check("require_staging 拒绝生产直连腿",
                  refuses(emu_drive, "https://203.0.113.10:50191"))
            check("require_staging 放行 staging",
                  not refuses(emu_drive, "http://127.0.0.1:9890"))
            check("驱动解析出的 SERVER 不是生产",
                  emu_drive.prod_marker(emu_drive.SERVER) == "", f"SERVER={emu_drive.SERVER}")

    # B2. 反向（进程环境层）：把**生产 PUBLIC_URL** 喂进 hermetic 子进程（env 文件来源已隔离，见
    #     run_driver_child），import emu_drive 必须被护栏拒绝。这正是本 lane 沙箱实测到的泄漏形状
    #     （进程 env 里就是生产地址）—— 旧夹具没隔离 env 文件，被宿主 staging env 盖住 → rc=0 判红。
    prod_proc = run_driver_child("https://gateway.example.com")
    check("反向：进程环境给生产 PUBLIC_URL 时 import emu_drive 被护栏拒绝",
          prod_proc.returncode != 0 and "生产" in (prod_proc.stdout + prod_proc.stderr),
          f"rc={prod_proc.returncode} out={(prod_proc.stderr or prod_proc.stdout).strip().splitlines()[-1] if (prod_proc.stderr or prod_proc.stdout).strip() else ''}")

    # B3. 正向控制：同一条 hermetic 路径下喂 **staging** 值 → 必须放行（rc=0，且解析出的 SERVER
    #     就是喂进去的 staging）。证明 B2 的红不是「恒红」——子进程路径本身能绿。
    stg_proc = run_driver_child("https://staging.example.com")
    stg_server = child_server(stg_proc)
    check("正向：同一条 hermetic 路径喂 staging 不被护栏拒绝",
          stg_proc.returncode == 0 and prod_marker(stg_server) == ""
          and stg_server == "https://staging.example.com",
          f"rc={stg_proc.returncode} SERVER={stg_server!r} out={(stg_proc.stderr or stg_proc.stdout).strip().splitlines()[-1] if (stg_proc.stderr or stg_proc.stdout).strip() else ''}")

    # --- C. 反向夹具：证明判据不空转（旧码形状必须被判红）------------------------------
    old_driver = 'SERVER = "https://gateway.example.com"\n'
    old_setup = 'DIRECT = "https://203.0.113.10:50191"\n'
    check("反向：写死生产 Server 的旧码被扫描判红",
          bool(scan_hardcoded_prod(old_driver, "SERVER")),
          scan_hardcoded_prod(old_driver, "SERVER") or "（未命中，判据空转）")
    check("反向：写死生产直连的旧码被扫描判红",
          bool(scan_hardcoded_prod(old_setup, "DIRECT")),
          scan_hardcoded_prod(old_setup, "DIRECT") or "（未命中，判据空转）")
    check("反向：prod_marker 对旧生产 URL 不空手",
          prod_marker("https://203.0.113.10:50191") != "")

    passed = sum(results)
    print(f"\nPASS count: {passed}, FAIL count: {len(results) - passed}", flush=True)
    print(f"fails={len(results) - passed}")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # 崩栈必须读成红，不是"什么都没失败"
        import traceback
        traceback.print_exc()
        check("selftest crashed", False, f"{type(exc).__name__}: {exc}")
        print(f"fails={len(results) - sum(results)}")
        sys.exit(1)
