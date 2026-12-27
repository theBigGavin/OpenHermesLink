#!/usr/bin/env python3
"""R5 设备侧（投放路径）：一条 intent 把设备指到指定网关，并在网关侧读回 hello。

`device_pairing.py` 证明的是「人在屏幕上点两下能配上」。这条路在真机上每轮要 2–3 分钟，且会因
ROM 的安装/配对确认页重排而点偏（2026-11-04 实测五轮零成功）。产品因此开了 `hl_server` +
`hl_pair` + `hl_force` 三个 extras 的无人值守投放口 —— 本门禁证明这条路真的把设备送到了目标网关，
而且**以网关的读数为准**：redeem 200 不算成功，`app hello` 与 `app_clients` 才算。

为什么断言里要有「拨的地址就是指定的那个」：2026-11-04 实测 redeem 在 staging 返回 200，手机却
拨了生产直连（staging 的 env 从生产复制、多播了生产的直连址），凭据被送到错误的网关。只看
`app_clients` 也发现不了 —— 生产上同样会多一个 client。所以最后一条读数是设备日志里的
`endpoint chosen`。

投放逻辑只有一份，在 `hermeslink-infra/tools/pair_device.py`（人手工验证用的是同一个脚本）；
本门禁薄封装它并把它打印的 PASS/FAIL 转成门禁口径 —— 门禁里再写一份投放流程就是第二套实现。

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_pairing_intent.py

退出码口径（与 run_device_gates.sh 一致）：
  **0** = 真的跑完并全部通过；
  **78 = UNCOVERED** = 靶在远端宿主，本门禁**本轮无法参与**（设备不在网关本机）。以前这里返回 77
  打一行 SKIP —— 在受保护扫里它与「故意跳过的门禁」（device_gw_restart）长得一样，覆盖就**静默**
  少一条（run 20261116-171317-520e）。现在改成一个**确定的、可判定的未覆盖读数**（靶 + 原因 +
  coverage=LOST 标记），run_device_gates.sh 把它单独计成 UNCOVERED（不是绿、也不是静默 SKIP）。
  为什么是「未覆盖」而不是 77 跳过：本门禁的断言（设备拨的是指定网关、网关本机 journalctl 记到
  `app hello`）需要**本机 adb + 网关本机日志**同时在手，远端靶下两者都不成立 —— 它本该跑却没跑，
  这是覆盖丢失，不是「这道门禁设计上允许跳」。
  **77** 仍留给「本机没有设备」的传输层跳过（保留旧口径，向后兼容）。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import devhost

PAIR_TOOL = Path(os.path.expanduser("~/hermes_space/hermeslink-infra/tools/pair_device.py"))
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")

#: 靶在远端宿主 → 本门禁本轮无法参与。与 SKIP(77，「本机没有设备」的传输层跳过) 分开：
#: 77 是「这道门禁设计上允许跳」，78 是「它本该跑却没跑」= 覆盖丢失，受保护扫必须显式看见。
EXIT_UNCOVERED = 78

results: list[bool] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f" — {detail}" if detail else ""), flush=True)


def env() -> dict:
    out = {}
    for line in ENV_FILE.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, _, v = line.partition("=")
            out[k.strip()] = v.strip()
    return out


def server_host(server: str) -> str:
    """`--server` 里的主机名（用来判「设备拨的是不是我们指定的那个网关」）。"""
    return server.replace("https://", "").replace("http://", "").split("/")[0].split(":")[0]


def dialled_named_gateway(server: str, endpoint: str) -> bool:
    """设备日志里的 `endpoint chosen` 是不是我们指定的那个网关（不是缓存/别的网关）。

    抽成纯函数是为了能「破坏意图字段 → 必红」地自检：2026-11-04 实测 redeem 在 staging 返回 200，
    设备却拨了生产直连 —— 只看成功状态发现不了，只有这条读数能。
    """
    want = server_host(server)
    got = (endpoint or "").split(" ")[0]
    return bool(want) and want in got


def main() -> int:
    # 远端设备宿主：本门禁的断言要读**网关本机** journalctl（`app hello`）并用**本机 adb** 驱动设备
    # （pair_device.py 在本机跑 subprocess + journalctl），跨主机不成立。以前这里打一行 SKIP 返回 77 ——
    # 在受保护扫里它和「设计上允许跳过」的门禁长得一样，覆盖就静默少一条（run 20261116-171317-520e）。
    # 现在打一个**确定的未覆盖读数**（靶 + 原因 + coverage=LOST）并返回 78，让受保护扫显式记账。
    # 此分支放在 env() 之前：不依赖 staging env 文件，缺文件也不会把「未覆盖」崩成 FAIL(rc=1)。
    if devhost.HOST:
        serial = (os.environ.get("HERMESLINK_DEV_SERIAL") or "").strip() or "<unset>"
        print("UNCOVERED  device_pairing_intent — coverage LOST: 设备不在网关本机，本轮无法参与", flush=True)
        print(f"  target=HERMESLINK_DEV_HOST={devhost.HOST} HERMESLINK_DEV_SERIAL={serial}", flush=True)
        print("  reason=remote_device_host: 断言要读网关本机 journalctl(app hello) 且用本机 adb 驱动设备；"
              "远端靶下两者都不成立", flush=True)
        print("  effect=this gate contributes NO verdict this sweep (not green, not a silent SKIP)", flush=True)
        return EXIT_UNCOVERED

    cfg = env()
    gateway = os.environ.get("HERMESLINK_GATE_ENDPOINT",
                            f"http://127.0.0.1:{cfg.get('HERMESLINK_GW_PORT', '9890')}")
    server = os.environ.get("HERMESLINK_GATE_SERVER", (cfg.get("HERMESLINK_PUBLIC_URL") or "").rstrip("/"))

    if not PAIR_TOOL.is_file():
        check("pair tool present", False, str(PAIR_TOOL))
        return 1

    adb = os.path.join(devhost.ADB_BIN, "adb")
    listing = devhost.shell(f"{adb} devices", timeout=20)
    serials = [ln.split()[0] for ln in listing.splitlines() if ln.strip().endswith("\tdevice")]
    if not serials:
        check("a device is online", False, "adb devices is empty")
        return 1
    serial = serials[0]

    py = "/home/user/hermes_space/hermeslink/.venv/bin/python"
    argv = [py, str(PAIR_TOOL), "--label", "gate-pairing-intent", "--adb", adb, "--serial", serial,
            "--gateway", gateway, "--server", server, "--json"]
    proc = subprocess.run(argv, capture_output=True, text=True, timeout=420)
    payload = None
    for line in proc.stdout.splitlines():
        if line.startswith("{"):
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                pass
        else:
            print(line, flush=True)  # the tool's own PASS/FAIL lines, verbatim

    if payload is None:
        check("pair tool produced a readable summary", False,
              (proc.stderr or proc.stdout or "no output").strip()[-160:])
        return 1

    check("device paired and reached the gateway", bool(payload.get("pass")),
          f"device={payload.get('device')} client={payload.get('client')} v{payload.get('version')}")
    got = (payload.get("endpoint") or "").split(" ")[0]
    check("dialled the gateway we named, not a cached one", dialled_named_gateway(server, payload.get("endpoint") or ""),
          f"wanted {server_host(server)}, log says {got or '—'}")

    passed = sum(results)
    print(f"PASS count: {passed}, FAIL count: {len(results) - passed}", flush=True)
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        import traceback
        traceback.print_exc()
        check("gate crashed", False, f"{type(exc).__name__}: {exc}")
        sys.exit(1)
