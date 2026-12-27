#!/usr/bin/env python3
"""判据 ios_builds_and_links —— iOS 客户端「构建产物存在 + 与网关建链 + 收发一条消息」（M-855）。

这条判据回答三件事，每件都要有**读数**（不接受「看起来正常」）：
  1. 构建产物存在：在装了完整 Xcode 的机台上把 `ios/HermesLink` 编成模拟器 .app，读到
     `app_bin_bytes`，并核对 plist 的版本/构建号与仓库 VERSION/BUILD 一致（两端同号口径）；
  2. 建链：应用以 `--link-selftest` 起来，走真实网关完成 连接→认证→hello→订阅→收帧，
     读到 `ws_status=online`、`ios_link=PASS` 与 `frames=N`（>0）；
  3. 收发一条消息：应用往**无节点的收藏夹坐标** `(_favorites, ios-selftest)` 发一条、收到自己的
     回显、再删掉该会话；读到 `sent_seq>0`、`recv_seq==sent_seq`、`ios_echo=PASS`。
     选收藏夹坐标是为了不把测试消息塞进任何真实会话、也不触发任何节点的 agent turn
     （网关对收藏夹只落库 + 广播，绝不投给节点，gw/hermeslink_gateway/app.py:3599）。

为什么本体放 `gw/tests/`：治理仓的壳 `ops/checks/ios_builds_and_links.sh` 把本体定在
`$WT/gw/tests/ios_builds_and_links.py`（与 `macos_logging_facade` 同款定位）。这是一个**转发薄壳**
风格的本体，判据逻辑只有一份，就在本文件里（幂等）。

靶机口径（见 ops/docs/env-facts.md §7 Mac mini 机队 / §Xcode）：mini 机队只有 CommandLineTools
（`xcodebuild`/`simctl` 都没有）⇒ 不能编 iOS；机队里 **m1 有完整 Xcode 27.2**（M-620 实测口径），
所以默认靶 = `m1`（排障/另择机台用 `HL_IOS_HOST=<ssh 别名>`；别名取自 ~/.ssh/config，不手拼 user@ip）。

用法：
  python3 gw/tests/ios_builds_and_links.py              # 真跑（编 + 模拟器 + 建链 + 收发）
  python3 gw/tests/ios_builds_and_links.py --selftest    # hermetic 夹具自证能红能绿（不碰机台）
环境：
  HL_IOS_HOST                跑构建/模拟器的 ssh 别名（默认 m1）
  HERMESLINK_CREDS_FILE      靶机 macOS 端 credentials.json 路径（默认 ~/Library/Application Support/HermesLink/credentials.json）
  HL_IOS_KEEP=1              保留靶机上临时目录（默认清理）
退出码：0=绿；1=红；4=blocked（工具/环境类，不记产品红）。
"""
from __future__ import annotations

import argparse
import os
import pathlib
import re
import subprocess
import sys

REPO = pathlib.Path(__file__).resolve().parent.parent.parent
HOST = os.environ.get("HL_IOS_HOST", "m1")
REMOTE_DIR = f"/tmp/hl-ios-gate-{os.getpid()}"
SSH = ["ssh", "-n", "-o", "ConnectTimeout=10", "-o", "BatchMode=yes"]

READING_KEYS = (
    "app_bin_bytes", "app_plist_version", "app_plist_build", "sim_device",
    "ws_status", "frames", "sent_seq", "recv_seq", "ios_link", "ios_echo",
)


def run(cmd: list[str], timeout: int = 900) -> tuple[int, str]:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except subprocess.TimeoutExpired:
        return 124, f"!! 超时（{timeout}s）：{' '.join(cmd[:3])} …"
    except FileNotFoundError as e:
        return 127, f"!! 缺命令：{e}"


def ssh(script: str, timeout: int = 900) -> tuple[int, str]:
    return run(SSH + [HOST, script], timeout=timeout)


def read_version() -> tuple[str, str]:
    try:
        version = (REPO / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        version = ""
    try:
        build = (REPO / "BUILD").read_text(encoding="utf-8").strip()
    except OSError:
        build = ""
    return version, build


def _first_int(value: str) -> int:
    m = re.match(r"\s*[0-9]+", value or "")
    return int(m.group(0)) if m else 0


def parse_readings(text: str) -> dict[str, str]:
    """从门禁输出里抽出 `key=value` 读数（值取到该行其余部分，数值判定时再取首个整数）。

    纯函数，是判据的**唯一读数入口** —— `--selftest` 直接喂样例文本证明它认绿也认红。
    """
    out: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if "=" not in line:
            continue
        k, _, v = line.partition("=")
        k = k.strip()
        if k in READING_KEYS:
            out[k] = v.strip()
    return out


def judge(readings: dict[str, str], version: str, build: str) -> list[tuple[str, bool, str]]:
    """给定读数 → 逐条断言（每格带读数），缺一即红。"""
    results: list[tuple[str, bool, str]] = []

    bin_bytes = _first_int(readings.get("app_bin_bytes", ""))
    results.append(("artifact_present",
                    bin_bytes > 0,
                    f"app_bin_bytes={bin_bytes}" + ("" if bin_bytes else "（构建未产出读数）")))

    plist_v = readings.get("app_plist_version", "")
    plist_b = readings.get("app_plist_build", "")
    parity = bool(version) and plist_v == version and plist_b == build
    results.append(("version_parity", parity,
                    f"app_plist={plist_v}/{plist_b} repo={version or '?'}/{build or '?'}"))

    sim = readings.get("sim_device", "")
    results.append(("simulator", bool(sim), "sim_device=" + (sim or "<无>")))

    frames = _first_int(readings.get("frames", ""))
    ws = readings.get("ws_status", "")
    link = readings.get("ios_link", "").startswith("PASS")
    results.append(("link", link and ws == "online" and frames > 0,
                    f"ws_status={ws or '<无>'} frames={frames} ios_link={readings.get('ios_link', '<无>')}"))

    sent = _first_int(readings.get("sent_seq", ""))
    recv = _first_int(readings.get("recv_seq", ""))
    echo = readings.get("ios_echo", "").startswith("PASS")
    results.append(("echo_roundtrip", echo and sent > 0 and recv == sent,
                    f"sent_seq={sent} recv_seq={recv} ios_echo={readings.get('ios_echo', '<无>')}"))
    return results


def blocked(reason: str, detail: str = "") -> int:
    print(f"BLOCKED ios_builds_and_links — {reason}")
    if detail:
        for line in detail.strip().splitlines()[-6:]:
            print("   " + line)
    print("fails=0 blocked=1")
    print("BLOCKED: " + reason)
    return 4


def report() -> int:
    version, build = read_version()

    # 1) 靶机可达 + Xcode 就绪（三样齐：xcode-select→Xcode.app、xcodebuild 有读数、≥1 模拟器）。
    rc, out = ssh(
        'echo "sel=$(xcode-select -p 2>/dev/null)"; '
        'echo "xbv=$(xcodebuild -version 2>/dev/null | head -1)"; '
        'echo "sims=$(xcrun simctl list devices available 2>/dev/null | grep -cE \'iPhone|iPad\')"'
    )
    if rc != 0:
        return blocked(f"target_unreachable[{HOST}]", out)
    sel = xbv = ""
    sims = "0"
    for line in out.splitlines():
        if line.startswith("sel="):
            sel = line[4:].strip()
        elif line.startswith("xbv="):
            xbv = line[4:].strip()
        elif line.startswith("sims="):
            sims = line[5:].strip()
    print(f"host={HOST} xcode-select={sel or '<无>'} xcodebuild={xbv or '<无>'} sims={sims} "
          f"repo={version or '?'}/{build or '?'}")
    if "Xcode.app" not in sel or not xbv.startswith("Xcode") or not sims.isdigit() or int(sims) == 0:
        return blocked("xcode_missing",
                       "见 ops/docs/env-facts.md §7（mini 机队缺完整 Xcode；m1 有 Xcode 27.2）")

    # 2) 同步 iOS 源码到靶机临时目录（README 口径：ios/ 自成一份）。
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

    text = ""
    # 3) 构建（产物 + 版本读数）
    rc, out = ssh(f"cd {REMOTE_DIR} && bash ios/tools/build_sim_app.sh", timeout=900)
    print("---- build ----")
    print(out.strip()[-1500:])
    text += out

    # 4) 模拟器启动 + 建链 + 收发一条消息（凭据从靶机 macOS credentials.json 读，不打印秘密值）
    creds = os.environ.get("HERMESLINK_CREDS_FILE",
                           "$HOME/Library/Application Support/HermesLink/credentials.json")
    rc, out = ssh(
        f'cd {REMOTE_DIR} && HERMESLINK_CREDS_FILE="{creds}" SKIP_BUILD=1 '
        f'bash ios/tools/run_link_selftest.sh',
        timeout=900,
    )
    print("---- run ----")
    print(out.strip()[-2000:])
    text += out

    if "BLOCKED credentials_missing" in out:
        return blocked("credentials_missing",
                       "靶机没有配对凭据（~/Library/Application Support/HermesLink/credentials.json）")

    if os.environ.get("HL_IOS_KEEP") != "1":
        ssh(f"rm -rf {REMOTE_DIR}")

    readings = parse_readings(text)
    results = judge(readings, version, build)
    fails = 0
    for name, ok, detail in results:
        print(f"  {'PASS' if ok else 'FAIL'}  {name} — {detail}")
        if not ok:
            fails += 1
    total = len(results)
    print(f"ios_builds_and_links: {total - fails}/{total} checks passed")
    print(f"fails={fails}")
    return 1 if fails else 0


# ---- 自检：合成读数夹具，逐条证明判据能红能绿（纯函数，不碰机台）----

GREEN_FIXTURE = """host=m1 xcode-select=...
app_bin_bytes=443000
app_plist_version=0.7.102
app_plist_build=419
sim_device=60947FC9-59B6-4B5E-A46D-17B02F1710A9
subscriptions=12 m1/default
ws_status=online
frames=2 ops=hello.ack,replay,message
sent_seq=1234
recv_seq=1234
ios_link=PASS（连接/认证/hello/收帧都通）
ios_echo=PASS（发送 seq=1234 → 收到回显 seq=1234）
"""


def selftest() -> int:
    version, build = read_version()
    fails = 0

    def expect(name: str, readings: dict, want_red: bool) -> None:
        nonlocal fails
        results = judge(readings, version, build)
        red = [n for n, ok, _ in results if not ok]
        got = bool(red)
        if got == want_red:
            print(f"  SELFTEST PASS  {name}（{'红' if got else '绿'}：{red or '全过'}）")
        else:
            print(f"  SELFTEST FAIL  {name}（期望 {'红' if want_red else '绿'}，实得 {red or '全过'}）")
            fails += 1

    good = parse_readings(GREEN_FIXTURE)
    expect("对齐夹具（应绿）", good, want_red=False)
    # 逐项各造一次红，证明没有一格是恒真。
    expect("构建产物缺读数", dict(good, app_bin_bytes="0"), want_red=True)
    expect("版本号不一致", dict(good, app_plist_build="400"), want_red=True)
    expect("模拟器未启动", dict(good, sim_device=""), want_red=True)
    expect("未建链", dict(good, ws_status="connecting", ios_link="FAIL"), want_red=True)
    expect("发送失败", dict(good, sent_seq="0", ios_echo="FAIL"), want_red=True)
    expect("没收到回显", dict(good, recv_seq="0", ios_echo="FAIL"), want_red=True)
    print(f"\nselfcheck: {7 - fails}/{7} passed")
    print(f"fails={fails}")
    return 1 if fails else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="ios_builds_and_links 判据（M-855）")
    ap.add_argument("--selftest", action="store_true",
                    help="合成读数夹具自证能红能绿（不碰机台）")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    return report()


if __name__ == "__main__":
    sys.exit(main())
