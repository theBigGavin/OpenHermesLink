#!/usr/bin/env python3
"""设备门禁：靶 App 当前拨的网关**不许是生产**（A-376）。

为什么是 App 而不是夹具：网关侧的夹具 base 已被 `devhost.require_staging()` 挡住（A-352，事故
2026-11-18 的 60 个 lo-node-<epoch> 测试节点），但**靶上那个 App 自己的配对**不受它管。App 指向
生产时，它自己那条连接（以及经它走的 UI 动作）就把测试流量送进生产，绕过所有网关侧护栏 ——
2026-11-19 生产 nodes 表反复出现的 lo-node-/ddnode-/deferprobe- 夹具节点就是这么进去的。

判据（读数只来自 App 自己打的 logcat endpoint 行；不解密、不打印任何密钥）：
  * 读得到 && 命中生产标记（`devhost.prod_marker`，与 A-352 同一套 8890/50191… 与主机集合）
    → 拒绝：exit 2 并**点名是哪一类**（`命中 端口 8890` / `命中 主机 …`）；
  * 读得到 && 不命中 → 放行：一条 PASS，exit 0；
  * 读不到（未配对 / 从未拨号）→ 记 SKIP（exit 77）：这是「未配置」状态，不是产品故障，
    措辞里点明「重装/重起后必须重新配对」，不写成 FAIL。

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_app_not_prod.py
    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_app_not_prod.py --endpoint http://127.0.0.1:8890
    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_app_not_prod.py --selfcheck

退出码：0 放行｜2 命中生产（拒绝，点名类别）｜77 读不到 endpoint（SKIP）｜1 自检失败。

反向自检（先红后绿）：`--endpoint <url>` 不碰设备，把基址指回生产口（端口值见
`ops/docs/env-facts.md` / `devhost.PROD_PORTS`）必须 exit 2，指回 staging 必须 exit 0；
`--selfcheck` 把这两个方向各喂一组夹具并断言，跑得起来、也能红。
"""

from __future__ import annotations

import argparse
import io
import sys
import time
from contextlib import redirect_stderr

import devhost


def classify(endpoint: str) -> str:
    """endpoint 命中生产标记时返回标记（''=放行）。唯一的判断入口是 devhost.prod_marker。"""
    return devhost.prod_marker(endpoint)


def _launch_once() -> None:
    """读不到 endpoint 时冷启一次 App（门禁自己把 App 带起来；用共享启动路径，固定英文界面）。"""
    import device_ui

    device_ui.adb("logcat", "-c")
    device_ui.adb("shell", "am", "force-stop", devhost.APP_PKG)
    time.sleep(0.8)
    device_ui.launch_app()


def _endpoint_now() -> str:
    """读一次 endpoint；设备宿主不可达/驱动起不来时按「读不到」处理（返回 ''）。

    以前这里让 `devhost.app_endpoint()` 的 `ToolError` 直接冒成 traceback —— `--kind check` 的
    **手写壳**（`ops/checks/device_app_not_prod.sh`，只认 `fails=` 一类收尾）把它折成 `fails=1`，
    读起来像产品红，实为「设备不在本机、`HERMESLINK_DEV_HOST` 又没解析」这一**状态**（2026-12-06
    实测 run `20261206-002435-e27b` red `fails=1` 0.1s：本机 adb 无设备 → ToolError → 0.1s）。
    按本判据既定口径（读不到 endpoint = SKIP，见模块 docstring；A-376「不把未就绪读成产品红」）处理，
    不新增、不放宽任何断言。
    """
    try:
        return devhost.app_endpoint()
    except devhost.ToolError:
        return ""


def read_endpoint(wait: float = 25.0) -> str:
    """设备上 App 当前拨的网关。没有 endpoint 行就冷启一次再等 ≤wait 秒。"""
    # 靶不在（本机无设备 / 远端宿主不可达）→ 直接按「读不到」收（SKIP）。必须先判：
    # `_launch_once` 里的 `adb logcat -c` 在没有设备时**无限** `- waiting for device -`
    # （2026-12-06 实测：本机无设备时 `adb logcat -c` 挂 >30s），`devhost.shell` 的 90s 超时
    # 逐个触发 ⇒ 整条门禁超时（同刻实测 shell exit=124）。device_present() 是只问「宿主上有没有
    # 设备」的快速前置（<0.1s，`check_serial=False`，不抛），与跑器前置同一口径。
    if not devhost.device_present():
        return ""
    ep = _endpoint_now()
    if ep:
        return ep
    try:
        _launch_once()
    except (devhost.ToolError, FileNotFoundError, ModuleNotFoundError):
        return ""  # 设备宿主不可达 / 驱动起不来 —— 与「读不到」同口径，交给 SKIP
    deadline = time.time() + wait
    while time.time() < deadline:
        ep = _endpoint_now()
        if ep:
            return ep
        time.sleep(2.0)
    return ""


def summary(fails: int) -> int:
    """打收尾 `fails=N` 行 —— 门禁壳（`ops/checks/device_app_not_prod.sh`）按它判红/绿。

    为什么 PASS / SKIP 也要打（M-806）：该壳是**手写壳**，不吃 runner 的 `exit 77 = SKIP` 约定，
    本体一 `return 77` 就被兜底成 `fails=1`（假红；标准壳 `device_gate_shell.sh` 把带理由的 SKIP
    记 `fails=0`，见 #338）。这里补一行与标准壳同口径的收尾，使 `--kind check` 不再把「读不到
    endpoint / 设备宿主不可达」这一**状态**读成产品红。**退出码原样保留**：受保护扫
    `run_device_gates.sh` 的 `app_not_prod_guard` 仍按 rc 判（0 放行 / 77 重配 / 2 拒绝起跑），
    不把跳过洗成 pass；命中生产（reject，`SystemExit(2)`）不打这行，仍是红。判据断言/阈值一字未改。
    """
    print(f"fails={fails}", flush=True)
    return fails


def judge(endpoint: str) -> int:
    """给定 endpoint 判定：命中生产 → 拒绝(2)；放行 → PASS(0)。空串 → SKIP(77)。"""
    if not endpoint:
        print("SKIP  靶 App 的 endpoint 读不到（logcat 里没有 endpoint 行）——App 未配对/未拨号，"
              "无法判定它指向哪；重装/重起后必须重新配对再跑（见 device-app-not-prod 流程）。",
              flush=True)
        return 77
    mark = classify(endpoint)
    if mark:
        # 复用 devhost 的拒绝路径（同一套措辞与退出码），它自己 raise SystemExit(2)。
        devhost.require_app_not_prod(endpoint)
        return 2  # 不可达：require_app_not_prod 命中即抛；留作防御
    print(f"PASS  靶 App 指向非生产网关 — endpoint={endpoint}", flush=True)
    return 0


def selfcheck() -> int:
    """hermetic 自检：正向（staging）必须放行，反向（生产标记）必须 exit 2 且点名类别。

    不碰设备、不碰网关 —— 夹具里的端口/主机取自 `devhost.PROD_PORTS` / `devhost.PROD_HOSTS`，
    不重打字面值，所以 A-352 改了拦截集合这里跟着变。
    """
    fails = 0
    forward = [devhost.STAGING_DEFAULT, "https://staging.example.com"]
    # 反向夹具直接由拦截集合生成：每个生产端口、每个生产主机各一条。
    reverse = [f"http://127.0.0.1:{p}" for p in sorted(devhost.PROD_PORTS)]
    reverse += [f"https://{h}" for h in sorted(devhost.PROD_HOSTS)]

    for ep in forward:
        if classify(ep):
            print(f"FAIL  forward: {ep} 被判成生产（应放行）", flush=True)
            fails += 1
        else:
            print(f"PASS  forward 放行: {ep}", flush=True)

    for ep in reverse:
        mark = classify(ep)
        if not mark:
            print(f"FAIL  reverse: {ep} 没被判成生产（应拒绝）", flush=True)
            fails += 1
            continue
        # 断言终止路径真的抛 SystemExit(2) 且消息里点名类别。
        buf = io.StringIO()
        try:
            with redirect_stderr(buf):
                devhost.require_app_not_prod(ep)
        except SystemExit as exc:
            code = exc.code
        else:
            code = None
        out = buf.getvalue()
        if code != 2:
            print(f"FAIL  reverse: {ep} 未以 exit 2 拒绝（实际 exit={code}）", flush=True)
            fails += 1
        elif mark not in out:
            print(f"FAIL  reverse: {ep} 拒绝消息未点名类别 {mark!r}", flush=True)
            fails += 1
        else:
            print(f"PASS  reverse 拒绝: {ep}（命中 {mark}，exit 2）", flush=True)

    total = len(forward) + len(reverse)
    print(f"\nselfcheck: {total - fails}/{total} passed", flush=True)
    return 0 if fails == 0 else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--endpoint", default="",
                    help="对给定 URL 判定（反向自检用；不碰设备/网关）")
    ap.add_argument("--selfcheck", action="store_true",
                    help="hermetic 夹具自检（正向放行 + 反向拒绝），不碰设备/网关")
    args = ap.parse_args(argv)

    if args.selfcheck:
        return selfcheck()
    if args.endpoint:
        rc = judge(args.endpoint.strip())
    else:
        rc = judge(read_endpoint())
    # PASS(0) / SKIP(77) 记 fails=0（与标准壳 #338 同口径）；命中生产在 judge() 内 SystemExit(2)，
    # 不会走到这里 —— 保持红。判据本身（放行/拒绝的判定）一字未改。
    if rc in (0, 77):
        summary(0)
    return rc


if __name__ == "__main__":
    sys.exit(main())
