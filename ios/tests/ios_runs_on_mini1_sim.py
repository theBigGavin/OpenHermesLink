#!/usr/bin/env python3
"""判据 ios_runs_on_mini1_sim —— 在 mini1 上"构建 iOS 模拟器版 + 装进模拟器 + 与网关建链并收发一条消息"（M-867）。

story M-867 的三条要求，逐条要**读数**（不接受"看起来正常"）：
  1. 构建产物存在：在 mini1（机队里已有完整 Xcode 27.2 的机台）把 `ios/HermesLink` 编成
     模拟器 .app，读到 `app_bin_bytes`，并核对 plist 版本/构建号与仓库 VERSION/BUILD 一致；
  2. 装进模拟器且可枚举：`simctl boot → install → listapps | grep <bundle-id>` 读到
     模拟器 udid 与 bundle-id；`simctl io screenshot` 读到截图字节数；
  3. 建链 + 收发一条：应用以 `--link-selftest` 起来，走真实网关完成 连接→认证→hello→订阅→收帧，
     读到 `ws_status=online`/`ios_link=PASS`/`frames>0`；再往**无节点的收藏夹坐标**
     `(_favorites, ios-selftest)` 发一条、收自己的回显、删会话自清，读到
     `sent_seq>0`/`recv_seq==sent_seq`/`ios_echo=PASS`（不触发任何节点 agent turn，app.py:3599）。

靶机口径（见 ops/docs/env-facts.md §7 Mac mini 机队）：
  · mini1 = macOS 27.2.1 + 完整 Xcode 27.2；模拟器走 `xcrun simctl`；ssh 别名 `mini1`（含 user/port）。
  · **mini→网关没有直路**，但本机对每台 mini 开了反向隧道 `mini-back-<n>.service`，mini loopback 的
    `127.0.0.1:18890`(prod) 即网关（§7「回网关的路」）。所以 App 的 base 用 `http://127.0.0.1:18890`。
  · mini1 **没有** macOS 端 `credentials.json`；凭据经 `HL_IOS_CREDS_HOST`（默认 m1，机队里唯一
    现有配对凭据的机台）用 ssh 读入、经 stdin 流给靶机自测脚本（不打印、不落盘）。见
    `ios/tools/run_link_selftest_with_creds.py`。
  · 显式给了 `HERMESLINK_DEVICE_ID/SECRET` 时不碰 m1。

用法：
  python3 ios/tests/ios_runs_on_mini1_sim.py               # 真跑（mini1 编 + 模拟器 + 建链 + 收发）
  python3 ios/tests/ios_runs_on_mini1_sim.py --selftest    # hermetic 夹具自证能红能绿（不碰机台）
环境：
  HL_IOS_HOST            构建/模拟器的 ssh 别名（默认 mini1）
  HL_IOS_SIM_NAME        目标模拟器名（默认 iPhone 17）；HL_IOS_SIM_UDID 直接指定 udid（优先）
  HL_IOS_CREDS_HOST      读 credentials.json 的 ssh 别名（默认 m1）
  HERMESLINK_GATEWAY_BASE 网关基址（默认 http://127.0.0.1:18890，即 mini 的 loopback 隧道）
  HERMESLINK_DEVICE_ID / HERMESLINK_DEVICE_SECRET  显式凭据（给了就不去 creds host）
  HL_IOS_KEEP=1          保留靶机上的临时目录（默认清理）
退出码：0=绿；1=红；4=blocked（工具/环境类，不记产品红）。
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import subprocess
import sys

REPO = pathlib.Path(__file__).resolve().parent.parent.parent
HOST = os.environ.get("HL_IOS_HOST", "mini1")
SIM_NAME = os.environ.get("HL_IOS_SIM_NAME", "iPhone 17")
BUNDLE_ID = "cd.hermes.hermeslink.ios"
REMOTE_DIR = f"/tmp/hl-ios-m867-{os.getpid()}"
SSH = ["ssh", "-n", "-o", "ConnectTimeout=10", "-o", "BatchMode=yes"]
SSH_STDIN = ["ssh", "-o", "ConnectTimeout=10", "-o", "BatchMode=yes"]

READING_KEYS = (
    "app_bin_bytes", "app_plist_version", "app_plist_build",
    "sim_device", "app_installed", "screenshot_bytes",
    "ws_status", "frames", "sent_seq", "recv_seq", "ios_link", "ios_echo",
)


def run(cmd: list[str], timeout: int = 900, input_text: str | None = None) -> tuple[int, str]:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, input=input_text)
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
    """从门禁输出里抽 `key=value` 读数（值取到该行其余部分，数值判定时再取首个整数）。

    纯函数 —— `--selftest` 直接喂样例文本证明它认绿也认红。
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
    results.append(("artifact_present", bin_bytes > 0,
                    f"app_bin_bytes={bin_bytes}" + ("" if bin_bytes else "（构建未产出读数）")))

    plist_v = readings.get("app_plist_version", "")
    plist_b = readings.get("app_plist_build", "")
    parity = bool(version) and plist_v == version and plist_b == build
    results.append(("version_parity", parity,
                    f"app_plist={plist_v}/{plist_b} repo={version or '?'}/{build or '?'}"))

    sim = readings.get("sim_device", "")
    installed = readings.get("app_installed", "")
    results.append(("simulator_install", bool(sim) and installed == "true",
                    f"sim_device={sim or '<无>'} app_installed={installed or '<无>'}"))

    shot = _first_int(readings.get("screenshot_bytes", ""))
    results.append(("screenshot_captured", shot > 0, f"screenshot_bytes={shot}"))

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
    print(f"BLOCKED ios_runs_on_mini1_sim — {reason}")
    if detail:
        for line in detail.strip().splitlines()[-8:]:
            print("   " + line)
    print("fails=0 blocked=1")
    print("BLOCKED: " + reason)
    return 4


def _read_creds_file(source_host: str, creds_path: str) -> str | None:
    rc, out = run(SSH + [source_host, f'cat "$HOME/{creds_path}" 2>/dev/null'], timeout=60)
    text = out.strip()
    if rc == 0 and text.startswith("{") and '"secret"' in text and '"deviceId"' in text:
        return text
    return None


def fetch_creds() -> tuple[str | None, str]:
    """返回 (credentials JSON 文本, 来源标签)；取不到返回 (None, 原因)。

    优先级：显式 env → 靶机自己的 credentials.json → `HL_IOS_CREDS_HOST`（默认 m1，带重试：
    m1 走 frp stcp 隧道，推包/大流量时会周期性被重置，见 ops/docs/device-targets.md）。
    """
    import time

    explicit_id = os.environ.get("HERMESLINK_DEVICE_ID", "")
    explicit_secret = os.environ.get("HERMESLINK_DEVICE_SECRET", "")
    if explicit_id and explicit_secret:
        return json.dumps({"deviceId": explicit_id, "secret": explicit_secret}), "env"

    creds_path = os.environ.get(
        "HERMESLINK_CREDS_FILE",
        "Library/Application Support/HermesLink/credentials.json",
    )
    if (text := _read_creds_file(HOST, creds_path)) is not None:
        return text, HOST
    creds_host = os.environ.get("HL_IOS_CREDS_HOST", "m1")
    for attempt in range(3):
        if (text := _read_creds_file(creds_host, creds_path)) is not None:
            return text, creds_host
        time.sleep(2 * (attempt + 1))
    return None, "credentials_missing"


def resolve_udid() -> tuple[str, str]:
    """SIM_UDID 优先；否则按 SIM_NAME 从 `simctl list devices available` 找。"""
    udid = os.environ.get("HL_IOS_SIM_UDID", "")
    if udid:
        return udid, "env"
    rc, out = ssh(
        f'xcrun simctl list devices available 2>/dev/null | grep -F "{SIM_NAME} ("'
    )
    if rc != 0 or not out.strip():
        return "", ""
    m = re.search(r"\((?:[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12})\)", out)
    if not m:
        return "", ""
    return m.group(0)[1:-1], out.strip().splitlines()[0].strip()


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
                       "见 ops/docs/env-facts.md §7（mini 机队缺完整 Xcode；mini1/mini3 2026-12-04 已有 Xcode 27.2）")

    # 2) 同步 iOS 源码到靶机临时目录（ios/ 自成一份；VERSION/BUILD 一并给到）。
    rc, out = ssh(f"rm -rf {REMOTE_DIR} && mkdir -p {REMOTE_DIR}/ios")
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

    # 4) 模拟器：boot → install → launch → listapps | grep bundle-id → screenshot
    udid, sim_line = resolve_udid()
    if not udid:
        if os.environ.get("HL_IOS_KEEP") != "1":
            ssh(f"rm -rf {REMOTE_DIR}")
        return blocked(f"simulator_not_found[{SIM_NAME}]",
                       sim_line or f"xcrun simctl list devices available 里没有 {SIM_NAME}")
    print(f"  目标模拟器：{sim_line or SIM_NAME} → {udid}")
    rc, out = ssh(
        f'set -e; '
        f'xcrun simctl boot {udid} >/dev/null 2>&1 || true; '
        f'xcrun simctl bootstatus {udid} -b >/dev/null 2>&1 || true; '
        f'xcrun simctl install {udid} {REMOTE_DIR}/ios/build/HermesLink.app; '
        f'xcrun simctl launch {udid} {BUNDLE_ID} >/dev/null 2>&1 || true; '
        f'sleep 2; '
        f'echo "sim_device={udid}"; '
        f'if xcrun simctl listapps {udid} | grep -q "{BUNDLE_ID}"; then echo "app_installed=true"; '
        f'else echo "app_installed=false"; fi; '
        f'xcrun simctl io {udid} screenshot {REMOTE_DIR}/screenshot.png >/dev/null 2>&1 || true; '
        f'echo "screenshot_bytes=$(wc -c < {REMOTE_DIR}/screenshot.png 2>/dev/null | tr -d " \\n")"; '
        f'xcrun simctl listapps {udid} | grep -A6 "{BUNDLE_ID}" | head -12',
        timeout=600,
    )
    print("---- install ----")
    print(out.strip()[-1500:])
    text += out

    # 5) 建链 + 收发一条（凭据经 stdin 流入靶机自测脚本：不打印、不落盘）
    creds, creds_src = fetch_creds()
    if creds is None:
        if os.environ.get("HL_IOS_KEEP") != "1":
            ssh(f"rm -rf {REMOTE_DIR}")
        return blocked("credentials_missing",
                       f"靶机 {HOST} 无 credentials.json，且 HL_IOS_CREDS_HOST 也没有（见 ios/README.md 的凭据口径）")
    base = os.environ.get("HERMESLINK_GATEWAY_BASE", "http://127.0.0.1:18890")
    print(f"  凭据来源={creds_src} gateway_base={base}")
    rc, out = run(
        SSH_STDIN + [HOST,
                     f'cd {REMOTE_DIR} && HERMESLINK_GATEWAY_BASE="{base}" SIM_DEVICE="{udid}" '
                     f'SKIP_BUILD=1 python3 ios/tools/run_link_selftest_with_creds.py'],
        timeout=900, input_text=creds,
    )
    print("---- run ----")
    print(out.strip()[-2000:])
    text += out

    if "BLOCKED credentials_missing" in out:
        return blocked("credentials_missing", out)

    if os.environ.get("HL_IOS_KEEP") != "1":
        ssh(f"xcrun simctl shutdown {udid} >/dev/null 2>&1 || true")
        ssh(f"rm -rf {REMOTE_DIR}")

    readings = parse_readings(text)
    results = judge(readings, version, build)
    fails = 0
    for name, ok, detail in results:
        print(f"  {'PASS' if ok else 'FAIL'}  {name} — {detail}")
        if not ok:
            fails += 1
    total = len(results)
    print(f"ios_runs_on_mini1_sim: {total - fails}/{total} checks passed")
    print(f"fails={fails}")
    return 1 if fails else 0


# ---- 自检：合成读数夹具，逐条证明判据能红能绿（纯函数，不碰机台）----

GREEN_FIXTURE = """host=mini1 xcode-select=/Applications/Xcode.app/Contents/Developer xcodebuild=Xcode 27.2 sims=12 repo=0.7.102/419
app_bin_bytes=482840
app_plist_version=0.7.102
app_plist_build=419
sim_device=10A0ED69-5DC0-49AF-84A0-7AB2F88A9748
app_installed=true
screenshot_bytes=127812
subscriptions=13 _favorites/favorites,m1/default
selftest_target=_favorites/ios-selftest
ws_status=online
frames=13 ops=hello.ack,message,replay
sent_seq=126974
recv_seq=126974
ios_link=PASS（连接/认证/hello/收帧都通）
ios_echo=PASS（发送 seq=126974 → 收到回显 seq=126974）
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
    expect("模拟器未装应用", dict(good, sim_device="", app_installed="false"), want_red=True)
    expect("截图缺读数", dict(good, screenshot_bytes="0"), want_red=True)
    expect("未建链", dict(good, ws_status="connecting", ios_link="FAIL"), want_red=True)
    expect("发送失败", dict(good, sent_seq="0", ios_echo="FAIL"), want_red=True)
    expect("没收到回显", dict(good, recv_seq="0", ios_echo="FAIL"), want_red=True)
    print(f"\nselfcheck: {8 - fails}/{8} passed")
    print(f"fails={fails}")
    return 1 if fails else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="ios_runs_on_mini1_sim 判据（M-867）")
    ap.add_argument("--selftest", action="store_true",
                    help="合成读数夹具自证能红能绿（不碰机台）")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    return report()


if __name__ == "__main__":
    sys.exit(main())
