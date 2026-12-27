#!/usr/bin/env python3
"""判据 ios_app_builds_and_runs —— iOS 客户端"工程骨架 + 模拟器跑得起来 + 与网关建链"。

这条判据回答三个问题，每个都要有**读数**（不接受"看起来正常"）：
  1. 构建成功：在装了完整 Xcode 的 macOS 上把 `ios/HermesLink` 编成模拟器 .app（读到二进制字节数）；
  2. 模拟器启动：把 .app 装进一个可用 iOS 模拟器并启动（读到 `sim_device=<udid>`）；
  3. 与网关建链：应用以 `--link-selftest` 启动，走真实网关完成 连接→认证→hello→订阅→收帧，
     日志里出现 `ios_link=PASS` 并带 `frames=N`（>0）读数。

靶机口径（见 ops/docs/env-facts.md §7 Mac mini 机队）：iOS/mac 靶 = 机队里 role 带 `ios` 的机台；
当前机队**缺完整 Xcode**（`ops/checks/mini_xcode_ready.sh` fails=4，无 Apple ID 装不了），
所以正常落点是 `BLOCKED xcode_missing`（退出码 4，记 blocked 不记产品红）。
排障/另择机台时用 `HL_IOS_HOST=<ssh 别名>`（例如已有的完整 Xcode 机台）。

用法：
  python3 ios/tests/ios_app_builds_and_runs.py
环境：
  HL_IOS_HOST         跑构建/模拟器的 ssh 别名（默认 mini1；只在排障时改）
  HERMESLINK_CREDS_FILE  macOS 端 credentials.json 路径（默认靶机 ~/Library/Application Support/HermesLink/credentials.json）
  HL_IOS_KEEP=1        保留靶机上的临时目录（默认清理）
退出码：0=绿；1=红；4=blocked（工具/环境类，不记产品红）
"""
from __future__ import annotations

import os
import pathlib
import subprocess
import sys

REPO = pathlib.Path(__file__).resolve().parent.parent.parent
HOST = os.environ.get("HL_IOS_HOST", "mini1")
REMOTE_DIR = f"/tmp/hl-ios-gate-{os.getpid()}"
SSH = ["ssh", "-n", "-o", "ConnectTimeout=10", "-o", "BatchMode=yes"]


def run(cmd: list[str], timeout: int = 600) -> tuple[int, str]:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except subprocess.TimeoutExpired:
        return 124, f"!! 超时（{timeout}s）：{' '.join(cmd[:3])} …"
    except FileNotFoundError as e:
        return 127, f"!! 缺命令：{e}"


def ssh(script: str, timeout: int = 600) -> tuple[int, str]:
    return run(SSH + [HOST, script], timeout=timeout)


def blocked(reason: str, detail: str = "") -> int:
    print(f"BLOCKED ios_app_builds_and_runs — {reason}")
    if detail:
        for line in detail.strip().splitlines()[-6:]:
            print("   " + line)
    print("fails=0 blocked=1")
    print("BLOCKED: " + reason)
    return 4


def main() -> int:
    # 1) 靶机可达 + Xcode 就绪（三样齐：xcode-select→Xcode.app、xcodebuild 有读数、≥1 模拟器）。
    rc, out = ssh(
        'echo "sel=$(xcode-select -p 2>/dev/null)"; '
        'echo "xbv=$(xcodebuild -version 2>/dev/null | head -1)"; '
        'echo "sims=$(xcrun simctl list devices available 2>/dev/null | grep -cE \'iPhone|iPad\')"'
    )
    if rc != 0:
        return blocked(f"mini_probe_unreachable[{HOST}]", out)
    sel = xbv = ""; sims = "0"
    for line in out.splitlines():
        if line.startswith("sel="): sel = line[4:].strip()
        elif line.startswith("xbv="): xbv = line[4:].strip()
        elif line.startswith("sims="): sims = line[5:].strip()
    print(f"host={HOST} xcode-select={sel or '<无>'} xcodebuild={xbv or '<无>'} sims={sims}")
    if "Xcode.app" not in sel or not xbv.startswith("Xcode") or not sims.isdigit() or int(sims) == 0:
        return blocked("xcode_missing", "见 ops/checks/mini_xcode_ready.sh / ops/mini_xcode_provision.sh（需 Apple ID）")

    # 2) 同步 iOS 源码到靶机临时目录（README 口径：ios/ 自成一份，不依赖 Xcode 工程文件）。
    rc, out = ssh(f"mkdir -p {REMOTE_DIR}/ios")
    if rc != 0:
        return blocked("remote_mkdir_failed", out)
    rc, out = run(["rsync", "-az", "--delete", "-e", "ssh -o BatchMode=yes -o ConnectTimeout=10",
                   str(REPO / "ios") + "/", f"{HOST}:{REMOTE_DIR}/ios/"], timeout=300)
    if rc != 0:
        return blocked("rsync_ios_failed", out)
    rc, out = run(["scp", "-q", "-o", "BatchMode=yes",
                   str(REPO / "VERSION"), str(REPO / "BUILD"), f"{HOST}:{REMOTE_DIR}/"], timeout=120)
    if rc != 0:
        return blocked("scp_version_failed", out)

    fails = 0
    # 3) 构建
    rc, out = ssh(f"cd {REMOTE_DIR} && bash ios/tools/build_sim_app.sh", timeout=600)
    print("---- build ----")
    print(out.strip()[-1500:])
    if rc != 0 or "app_bin_bytes=" not in out:
        print("FAIL  ios_build — 构建未产出 app_bin_bytes 读数")
        fails += 1
    else:
        bytes_line = [l for l in out.splitlines() if l.startswith("app_bin_bytes=")][0]
        print(f"  PASS ios_build [{bytes_line}]")

    # 4) 模拟器启动 + 建链自测（凭据从靶机 macOS credentials.json 读，不打印秘密值）
    creds = os.environ.get("HERMESLINK_CREDS_FILE",
                           "$HOME/Library/Application Support/HermesLink/credentials.json")
    rc, out = ssh(
        f'cd {REMOTE_DIR} && HERMESLINK_CREDS_FILE="{creds}" SKIP_BUILD=1 '
        f'bash ios/tools/run_link_selftest.sh',
        timeout=600,
    )
    print("---- run ----")
    print(out.strip()[-2000:])
    if "BLOCKED credentials_missing" in out:
        return blocked("credentials_missing", "靶机没有配对凭据（~/Library/Application Support/HermesLink/credentials.json）")
    if "sim_device=" not in out:
        print("FAIL  ios_simulator — 模拟器未启动/未安装")
        fails += 1
    else:
        udid = [l for l in out.splitlines() if l.startswith("sim_device=")][0]
        print(f"  PASS ios_simulator [{udid}]")
    if "ios_link=PASS" in out:
        frames = next((l for l in out.splitlines() if l.startswith("frames=")), "frames=?")
        subs = next((l for l in out.splitlines() if l.startswith("subscriptions=")), "subscriptions=?")
        print(f"  PASS ios_link [{frames}] [{subs}]")
    else:
        print("FAIL  ios_link — 日志里没有 ios_link=PASS（连接/认证/hello/订阅/收帧有断点）")
        fails += 1

    if os.environ.get("HL_IOS_KEEP") != "1":
        ssh(f"rm -rf {REMOTE_DIR}")
    print(f"fails={fails}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
