#!/usr/bin/env python3
"""Device check: notifications arrive with the app backgrounded, and tapping one opens the chat.

Covers report P0-1's acceptance minus the 30-minute Doze soak (that needs wall-clock time, not a
script): the foreground service keeps the socket, a message lands while the app is not on screen,
a notification appears, and tapping it deep-links into that conversation.

前置：靶上 App 必须已配对并**真正连上**网关（握手完成：日志 `linked (hello.ack)`，而不是只在
拨号期打了 `endpoint …` 行），且订阅到本次夹具的 (node, profile)。未连上时（重装 / 冷启动后未配对 /
网关不可达）通知路径整条走不通 —— 这是**夹具/环境未就绪**，记 SKIP(77) 不判产品红（M-471；与
device_forward / device_handoff_stop_first 同口径）。

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_notification.py
"""

import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import aiohttp

import devhost

HOST = devhost.HOST  # "" = 本机 adb；远端由 HERMESLINK_DEV_HOST 指定（见 devhost.py）
BASE = os.environ.get("HERMESLINK_GW_BASE", "http://127.0.0.1:9890")
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
RUN = str(int(time.time()))
NODE = f"notif-node-{RUN}"
PROFILE = f"notif-{RUN}"

results = []


def check(label, ok, detail=""):
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def tokens():
    """Gateway config for the fixture: the staging env file first, then the process environment.

    Reading ENV_FILE with a bare `read_text()` crashes with FileNotFoundError *before the first
    assertion* wherever the config is injected as HERMESLINK_* (or the sandbox does not mount the
    file) — the runner then records a red that judged nothing (run 20261120-105206-ed24; same class
    as device_forward / device_handoff_gate / device_diagnostics, M-521 / M-522 / M-517).
    devhost.env_value() is the suite's one source with that file-then-environment fallback.
    """
    out = {}
    try:
        for line in ENV_FILE.read_text().splitlines():
            if "=" in line and line.startswith("HERMESLINK_"):
                k, v = line.split("=", 1)
                out[k] = v.strip()
    except OSError:
        pass
    for key in ("HERMESLINK_APP_TOKEN", "HERMESLINK_DB_URL"):
        out.setdefault(key, devhost.env_value(key))
    return out


def adb(*args: str, timeout: int = 60) -> str:
    """设备侧 adb；本机还是远端由 devhost 决定。"""
    return devhost.shell("adb " + " ".join(args), timeout).strip()


def dev(*args: str, timeout: int = 90) -> str:
    cmd = " ".join(f'"{a}"' if " " in a else a for a in args)
    out = devhost.run(f'export PATH=$HOME/android-sdk/platform-tools:$PATH; cd /tmp && python3 emu_ui.py {cmd}', timeout)
    return (out.stdout or "").strip()


def notifications() -> str:
    return adb("shell", "dumpsys", "notification", "--noredact")


def app_foreground() -> bool:
    """Is the App under test the resumed activity? (fixture precondition, not an assertion)

    消息必须在 App 退到后台之后送达；Home 落在冷启动拨号（m1 经 Cloudflare 连 staging）期间会被
    系统丢掉时 App 仍在前台，于是消息被**正确**抑制，却读成产品红。用同一份 dumpsys 判「现在是否
    真的退到后台」，与 device_send_follow 的 M-759 抖动守卫同口径。
    """
    out = adb("shell", "dumpsys", "activity", "activities")
    for line in out.splitlines():
        if "topResumedActivity" in line or "mResumedActivity" in line:
            return "cd.hermes.hermeslink" in line
    return False


def app_linked(timeout: float = 45.0) -> str:
    """等靶上 App 与网关**真正握手成功**（前置，不是断言）；命中返回证明行，超时返回 ''。

    `endpoint …` 行在**拨号阶段**就会打（网关不可达时也打：`endpoint chosen` 只是"选了哪个
    候选"，不代表握上手）。旧版拿它当"已连上"，于是 staging 经 Cloudflare 抖动、设备根本没连上
    时也照走后面的通知断言，把**环境**读成产品红 —— 实测 run 20261202-235124-16a7：gate 跑完
    （23:53:09）App 日志里仍无 `hello.ack`（反复 `no hello.ack within 25000ms; dropping socket`），
    直到 23:54:58 才 `linked (hello.ack)`。这里只认握手完成的行；超时由调用方按夹具/环境 SKIP(77)
    （M-471），与 device_forward 的 app_linked 同一口径（它两个信号二选一，这里只要真握手）。
    """
    deadline = time.time() + timeout
    while True:
        logs = devhost.shell("adb logcat -d -s HermesLink:V", 45)
        if "linked (hello.ack)" in (logs or ""):
            return "linked (hello.ack)"
        if time.time() >= deadline:
            return ""
        time.sleep(2.0)


def _subscribed_pair(pair: str, app_tok: str) -> bool | None:
    """网关视角（/api/v1/diagnostics）下这一对 `node/profile` 的订阅态。

    True=有 App 连接订阅了它；False=网关答了但没人订阅；None=探针取不到读数（鉴权/网络/格式），
    此时**不**据此 SKIP（探针自己坏了不该掩盖产品，同 device_forward 的「别把真缺陷遮成 SKIP」）。
    """
    import urllib.request

    try:
        req = urllib.request.Request(
            BASE + "/api/v1/diagnostics",
            headers={"Authorization": f"Bearer {app_tok}"},
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            inv = json.loads(resp.read() or b"{}")
    except Exception:  # noqa: BLE001 —— 探针故障 = unknown，不是「未订阅」
        return None
    return any(pair in (c.get("profiles") or []) for c in (inv.get("clients") or []))


def ensure_subscribed(pair: str, app_tok: str, attempts: int = 3) -> str:
    """确认本次夹具的 `(node, profile)` 已在网关订阅表里；返回 `ok`/`absent`/`unknown`。

    探针消息只扇出到**订阅了该 pair** 的 App 连接。冷启动的 hello 带的是进程内存里的旧联系人，
    新 seed 的那一对要等一次 `pushSubscriptions` 才上报；点联系人列表的「刷新」是用户本来就会做
    的动作（`refreshContacts(force=true)`）。点完仍上报不上 = 设备没订阅上（夹具/环境未就绪）→
    `absent`，调用方 SKIP(77)，与 device_notification_quiet 的 ensure_subscribed 同一口径；
    探针取不到读数 → `unknown`，调用方**继续判**（不掩盖）。
    """
    for _ in range(attempts):
        dev("desc", "Refresh")
        time.sleep(3.0)
        st = _subscribed_pair(pair, app_tok)
        if st is True:
            return "ok"
        if st is None:
            return "unknown"
    return "absent"


# 夹具 WS 的超时上界（staging 在本机，正常握手 <2s）。没有它时一次握不上的 `/node` 会按
# aiohttp 默认上限（total≈300s）吊死：本体在任何第一条断言之前就崩，账本只拿到壳兜底的
# `fails=1`，看起来像产品红（实测 run 20261202-221709-3635：274.3s、reading=fails=1、
# 设备 App 进程未被 force-stop、logcat 未被清 —— 本体死在播种那一步）。M-471：夹具/传输
# 未就绪不许读成产品红。
NODE_TIMEOUT = aiohttp.ClientTimeout(total=20, sock_connect=10)


async def node_action(node_tok: str, frames: list[dict]) -> None:
    async with aiohttp.ClientSession(timeout=NODE_TIMEOUT) as session:
        ws = await session.ws_connect(
            BASE.replace("http", "ws") + "/node",
            headers={"Authorization": f"Bearer {node_tok}"},
        )
        await ws.send_str(json.dumps({
            "op": "hello", "protocol": 1, "node": NODE,
            "profiles": [PROFILE], "since_seq": 0,
        }))
        await asyncio.sleep(0.3)
        for frame in frames:
            await ws.send_str(json.dumps(frame))
            await asyncio.sleep(0.2)
        await asyncio.sleep(0.3)
        await ws.close()


async def seed(node_tok: str, frames: list[dict]) -> bool:
    """把 hello + frames 送进网关；传输抖动重试一次，返回是否送达。

    抖动记账：staging 的 `/node` 偶尔握不上手（本机 frp / Cloudflare 路径），旧版无超时 +
    无重试 → 要么吊死到 aiohttp 默认上限、要么直接 traceback；两种情况本体都**零断言行**，
    账本只记壳兜底的 `fails=1`（读成产品红）。这里给超时 + 重试一次；仍失败由调用方按
    **夹具/环境**收尾（SKIP 77，M-471），断言一条不动。
    """
    for attempt in range(2):
        try:
            await node_action(node_tok, frames)
            return True
        except Exception as exc:  # noqa: BLE001 —— 传输层异常都是夹具，不当断言红
            print(f"seed attempt {attempt + 1}/2 failed: {type(exc).__name__}: {exc}", flush=True)
            if attempt == 0:
                await asyncio.sleep(1.0)
    return False


async def main():
    env = tokens()
    app_tok = env.get("HERMESLINK_APP_TOKEN", "")
    # 夹具 env 读不到（app token / DB 缺失）时本体会在 mint/建夹具那步 traceback，被账本兜底记成
    # 产品红（run 20261120-105206-ed24 的 `PASS count: 0` 就是这种「判据没判成」的形状）。这是
    # **夹具/环境未就绪**，按 runner 约定记 SKIP(77)，与 device_forward / device_handoff_* 同口径
    # （M-471：夹具/工具故障不许读成产品红）。
    if not app_tok:
        print("SKIP  网关夹具 env 缺失（HERMESLINK_APP_TOKEN 读不到）：夹具/环境未就绪，"
              "不判产品红（见 devhost.require_gateway_env / infra runbook staging.md）", flush=True)
        return 77
    # 共享 node token 在 STRICT=1 下被网关拒绝（401）；给本次一次性节点自己 mint。
    # mint 与播种都是**夹具前置**：mint 失败（401 / 网关不可达）或种子上不了网，都属环境/夹具
    # 未就绪 → SKIP(77) 不判产品红（M-471，同 device_forward / device_list 的 env SKIP 口径）。
    # 旧版把这两步放在 try 外：一次传输抖动直接 traceback、本体零断言行，账本只拿到壳兜底的
    # `fails=1`，读成产品红（run 20261202-221709-3635 即此）。
    try:
        node_tok = devhost.node_credential(NODE)
        seeded = await seed(node_tok, [
            {"op": "message", "target": {"profile": PROFILE},
             "msg_id": f"seed-{RUN}", "text": "seed line"},
        ])
    except Exception as exc:  # noqa: BLE001 —— 夹具前置，不当断言红
        print(f"SKIP  mint 一次性节点凭据失败：{type(exc).__name__}: {exc} —— 夹具/环境未就绪，"
              f"不判产品红（先备好 staging env / 网关，见 devhost.node_credential）", flush=True)
        return 77
    if not seeded:
        print("SKIP  种子消息未能送达网关（/node 连接或握手失败，重试一次仍失败）—— 夹具/环境"
              "未就绪，不判产品红（抖动记账见 seed() 注释）", flush=True)
        return 77

    dev("force-stop")
    # 干净日志窗口：下面用 App 自己的 `linked (hello.ack)` 行判「靶上客户端有没有连上网关」，
    # 旧会话残留的行会把「未配对」误读成「已连接」（logcat 不随重装清）。
    adb("shell", "logcat", "-c")
    dev("start")
    # 前置：靶上 App 必须已配对并**真正连上**网关（握手完成）。未配对 / 网关不可达时通知路径整条
    # 走不通 —— 这是**夹具/环境未就绪**，记 SKIP(77) 不判产品红（M-471；与 device_forward /
    # device_handoff_stop_first 同口径）。旧版只认 `endpoint …` 行（拨号阶段就打、网关不可达也打），
    # 于是设备没连上也照样往下判，把环境抖动读成产品红（run 20261202-235124-16a7）。
    if not app_linked():
        print("SKIP  靶上 App 未连上网关（未配对 / 未链接）：等 45s 设备日志里都没有 "
              "`linked (hello.ack)`（只有拨号期的 `endpoint …` 行不算连上；staging 经 Cloudflare "
              "可达性抖动是环境问题）；属夹具/环境未就绪，不判产品红（先 prepare_device 重配靶 / "
              "查 staging 可达性）", flush=True)
        return 77
    # 订阅确认：App 必须订阅到本次夹具的 (node, profile)，探针消息才会被扇出到这台设备。
    # 冷启动的 hello 带的是旧联系人，点一次「刷新」才会把新 pair 推给网关；点完仍没订阅上 = 设备
    # 没连上网关（夹具/环境），SKIP 不判产品红（M-471）。与 device_notification_quiet 同口径。
    pair = f"{NODE}/{PROFILE}"
    sub = ensure_subscribed(pair, app_tok)
    if sub == "absent":
        print(f"SKIP  靶上 App 未订阅本次夹具会话（网关 /api/v1/diagnostics 里没有 {pair}）："
              "点「刷新」后仍无该订阅，属夹具/环境未就绪（App 未连上网关 / 联系人没同步），"
              "不判产品红", flush=True)
        return 77
    if sub == "unknown":
        # 探针自己不可达：不据此 SKIP（否则探针故障会静默掩盖真红），继续按已连上网关判。
        print("NOTE  网关订阅探针取不到读数（/api/v1/diagnostics 不可达）—— 按「已连上网关」"
              "继续判，不因探针故障掩盖产品", flush=True)
    dump = notifications()
    check("foreground service posts its connection notification",
          "connection" in dump and "hermeslink" in dump.lower(),
          f"channels={sorted(set(line.split()[0] for line in dump.splitlines() if 'hermeslink' in line.lower()))[:4]}")

    # Background it: Home, not a back press (back would leave the task). 抖动守卫（M-789）：Home
    # 在冷启动拨号期间会被系统丢掉，App 仍在前台 → 探针消息被正确抑制 → 假红（实测：种子回放
    # 被 `notify: skipped (app-visible)`、探针无通知）。先确认真的退到后台再发探针；断言
    # （后台消息必须出通知）一字不改。
    for _ in range(6):
        dev("home")
        time.sleep(2.0)
        if not app_foreground():
            break
    # 探针播种同样走 seed()：绑定超时 + 重试一次。仍送不到就是夹具/环境未就绪，SKIP 收尾，
    # 不把「发不出去」读成「后台消息不出通知」（断言本身一字不改，只是这一轮没法判）。
    if not await seed(node_tok, [
        {"op": "message", "target": {"profile": PROFILE},
         "msg_id": f"notify-{RUN}", "text": f"notification probe {RUN}"},
    ]):
        print("SKIP  探针消息未能送达网关（/node 连接或握手失败，重试一次仍失败）—— 夹具/环境"
              "未就绪，不判产品红", flush=True)
        return 77
    # 通知可能晚到（网关扇出 + 系统通知服务），轮询而不是单拍 sleep；断言不变。
    dump = notifications()
    posted = f"notification probe {RUN}" in dump or PROFILE in dump
    post_deadline = time.time() + 16
    while not posted and time.time() < post_deadline:
        time.sleep(2)
        dump = notifications()
        posted = f"notification probe {RUN}" in dump or PROFILE in dump
    check("a background message raises a notification", posted,
          f"title/profile present={PROFILE in dump}")

    # Tap it: open the shade, find our text, tap, expect the chat. 抖动守卫（M-789）：一次
    # `expand-notifications` 在系统忙时会落空（通知不在 a11y 树里 → tap-contains NOT-FOUND，读数
    # 变成「没进聊天」）。先确认我们的通知在树里再点，落空就再展开一次（最多 3 次）；断言仍是
    # 「点了通知要进那个聊天」，点中但进不去照样红。
    tapped = False
    for _ in range(3):
        adb("shell", "cmd", "statusbar", "expand-notifications")
        time.sleep(2.0)
        rows = [t for t in dev("dump").splitlines() if t.strip()]
        if any(f"notification probe {RUN}" in t or PROFILE in t for t in rows):
            tapped = dev("tap-contains", "notification probe") == "tapped" or \
                dev("tap-contains", PROFILE) == "tapped"
            if tapped:
                break
    time.sleep(3.0)
    # The chat opens cold — history needs a beat to render. Poll for the bubble, don't
    # screenshot a single moment (measured: 3s in, the composer was there but no rows yet).
    rows: list[str] = []
    settle_deadline = time.time() + 20
    while time.time() < settle_deadline:
        rows = [t for t in dev("dump").splitlines() if t.strip()]
        if any("notification probe" in t or "seed line" in t for t in rows):
            break
        time.sleep(2)
    check("tapping the notification opens that chat",
          tapped and any("notification probe" in t or "seed line" in t for t in rows),
          f"screen={rows[:10]}")

    # Store comes from the tree under test, not a hardcoded path to the main repo: a lane runs this
    # body out of its worktree (and a sandbox does not even mount the main worktree -> the literal
    # "/home/user/hermes_space/hermeslink/gw" raised ModuleNotFoundError). Same 口径 as
    # device_forward / device_handoff_stop_first.
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from hermeslink_gateway.store import Store
    store = Store(env.get("HERMESLINK_DB_URL", ""))
    await store.connect()
    try:
        async with store.pool.acquire() as conn:
            await conn.execute("DELETE FROM messages WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM profiles WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM nodes WHERE node_id = $1", NODE)
        print(f"cleanup: rows for {NODE} deleted")
    finally:
        await store.close()
    dev("back")
    dev("desc", "Refresh")

    ok = all(results)
    print("\n", "✅ NOTIFICATIONS OK" if ok else "❌ FAILURES ABOVE")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
