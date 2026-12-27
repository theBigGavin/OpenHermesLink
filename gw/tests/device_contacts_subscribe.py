#!/usr/bin/env python3
"""Device gate: a freshly-seeded (node, profile) is auto-subscribed by the cold-start refresh
(issue #2 / T-8).

The bug: `Link.refreshContacts` called `pushSubscriptions()` BEFORE `applyContactsDiff()`. On a
cold start the process-memory contact list (`contacts`) is rebuilt from the Room cache, so the
hello carries the OLD pairs; the fresh pair fetched by the post-hello.ack refresh was drawn on
screen (the diff ran) but never pushed to the gateway — the gateway logged ``-> 0 client(s)``
and the chat stayed deaf until the user tapped the list's Refresh button
(`refreshContacts(force = true)`). The fix swaps the order so the new pair is part of the
snapshot `pushSubscriptions` sends, and no manual refresh is needed.

This gate reproduces the exact shape and asserts the fix directly, in two rounds so it does not
depend on the emulator already holding cached conversations:

  round 1 (warm-up)  — seed a pair, cold start, and wait for it to be subscribed. This is both a
                       harness sanity check and the thing that writes a row into the app's Room
                       cache, so the round-2 cold start has a NON-empty in-memory contact list
                       (the precondition that ever made the old order drop the fresh pair).
  round 2 (the test) — seed a SECOND, never-seen pair, cold start again, and require the gateway's
                       subscription table to contain it WITHOUT any tap on Refresh.

Readings come from `/api/v1/diagnostics → clients[].profiles` filtered to THIS emulator's
`device` id (owner's phone is subscribed to the same probe pairs and would otherwise satisfy
"some app subscribed" — measured 2026-11-02).

A-342 (precondition hardening): "the App is linked to the gateway (hello.ack)" is now a
**precondition**, not a product assertion — a cold start that never links (screen shows
`Tunnel · offline`) or a revoked credential made the gate report the subscription as a product
failure. `ensure_linked` restarts the App (bounded), re-pairs through the real flow on a rejected
credential, and names `not paired` / `offline` / `not linked` separately before stopping.

M-813: when the precondition still cannot be established (the target's App is not paired to the
staging gateway — measured 2026-12-09 on m1-avd: cold start stays on `Configure the server address
first`, `logcat` has no `linked (hello.ack)` and no `dialing`), the gate exits **77 (SKIP)** instead
of red: a fixture/environment condition, not a product failure (device shell maps 77 → skip/not-red,
same as device_catchup_poll / device_chat_dates / device_choice_card). The subscription assertions
themselves are unchanged and still run whenever the App is linked.

    python3 gw/tests/device_contacts_subscribe.py
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent          # <repo>/gw/tests
REPO = HERE.parent.parent                        # <repo>
VENV_PY = REPO / ".venv" / "bin" / "python"
# 完整检出只作解释器兜底（同 device_catchup_poll / device_chat_dates 口径；不写死 /home/<user>）。
SRC_REPO = Path(os.environ.get("HERMESLINK_SRC_REPO") or (Path.home() / "hermes_space" / "hermeslink"))


def _deps_ok(python: str) -> bool:
    """本解释器能否导入这条门禁需要的全部第三方？缺任一即需自举。"""
    try:
        return subprocess.run(
            [python, "-c", "import aiohttp, asyncpg"], capture_output=True, timeout=90,
        ).returncode == 0
    except Exception:
        return False


def _bootstrap() -> None:
    """按需 re-exec 到一个能导入 aiohttp/asyncpg 的解释器，无论我们是怎么被拉起来的。

    设备壳取**被测树**的 `.venv`，缺了回退 `command -v python3`；lane 工位 / 沙箱没有 `.venv`，
    回退的系统 python3 缺 aiohttp，于是本体以 `ModuleNotFoundError` 秒败 —— 一道形如产品红、
    实为启动解释器的假红（M-813 实测：工位 run 20261211-005227-b95b，本体 import 期即 `fails=1`）。
    同类/同修：device_chat_dates（M-812）、device_catchup_poll（M-811）、device_bubble_menu（M-810）。
    """
    if _deps_ok(sys.executable):
        return
    if os.environ.get("HERMESLINK_CONTACTS_SUBSCRIBE_BOOTSTRAPPED") == "1":
        return  # 已经 re-exec 过一次 —— 绝不循环
    me = os.path.abspath(sys.executable)
    for cand in (VENV_PY, SRC_REPO / ".venv" / "bin" / "python"):
        if not cand.exists() or os.path.abspath(str(cand)) == me:
            continue
        if not _deps_ok(str(cand)):
            continue
        env = dict(os.environ, HERMESLINK_CONTACTS_SUBSCRIBE_BOOTSTRAPPED="1")
        env.pop("PYTHONPATH", None)  # 继承来的 PYTHONPATH 会把树解析错
        sys.stderr.write(f"device_contacts_subscribe: {sys.executable} lacks aiohttp/asyncpg — "
                         f"re-exec under {cand}\n")
        sys.stderr.flush()
        os.execve(str(cand), [str(cand), "-u", str(Path(__file__).resolve()), *sys.argv[1:]], env)


_bootstrap()

try:
    import aiohttp  # noqa: E402
except Exception as exc:  # noqa: BLE001 — 缺依赖 = 夹具/工具未就绪，不判产品红
    # 标准壳（device_gate_shell.sh）认「带理由的 SKIP（runner 约定 exit 77）」为 skip、不当红：
    # 打 SKIP 行 + exit 77 即绿（**不**打 `fails=`，否则壳会按 rc=77 兜底成 FAIL）。
    print(f"SKIP  device_contacts_subscribe: 缺运行依赖（aiohttp：{exc}）—— 夹具/工具未就绪，"
          "不判产品红（先给被测树接上 .venv）", flush=True)
    sys.exit(77)

import devhost  # noqa: E402
import ui_dump  # noqa: E402

PKG = "cd.hermes.hermeslink"
BASE = devhost.gw_base()
GW = Path(__file__).resolve().parent.parent   # gw/ —— 只为 import store 做清理
RUN = str(int(time.time()))
NODE = f"sub-node-{RUN}"
WARM_PROFILE = f"sub-warm-{RUN}"
TEST_PROFILE = f"sub-test-{RUN}"

# 夹具卫生（M-813，2026-12-11）：多个设备门禁/夹具每跑一次就往**共享 staging DB** 的 `profiles`
# 表里漏一个 (node, profile) 且从不删 —— App 的整张联系人表被顶到 ~1764 对（实测 logcat
# `unread counts n=1764`），而 App 把订阅集塞进**一个** hello/subscribe 帧，超过网关 `/app` 的
# MAX_TEXT_LEN=65536 就被 1009 关链、什么都订不上（每 ~5s `link ended: closed 1009`）。那是**累积的
# 夹具残留**，不是本道要验的产品行为（「新 pair 无需手动刷新即被订阅」）。跑断言前清一次泄漏残留。
#
# 判定谓词 = 测试夹具的命名约定：`<name>-<10 位 epoch>`（设备门禁 `...-node-1796949974`、
# `card-probe-1794813898-ab12cd` 等；真节点 m1/m4/node-3/devbox/node-1/hub-swarm/_favorites 都不含
# `-<9+ 位数字>`）。设备门禁串行执行（单消费者），真节点名不会被命中；残留清零后本道量的是正常
# 规模的会话表。**断言/阈值/观察窗一字未改**。
LEAKED_FIXTURE_WHERE = "node_id ~ '-[0-9]{9,}'"

# One cold-start link budget and a bounded number of App restarts before "the App is linked
# (hello.ack)" is called a broken precondition (never just a longer sleep).
LINK_TIMEOUT = 45.0
LINK_ATTEMPTS = 2

# How long to wait for THIS device to appear subscribed to a fresh pair. A cold start first runs a
# REST `contacts()` (3-20s through the tunnel) before it can push the new pair, so 30s sat right at
# the edge: run 20261120-175843-a022 timed the round-2 poll out (contacts red, the other three
# green). 60s is bounded and does NOT weaken the assertion — the test is still "subscribed with no
# manual refresh"; only the tolerated auto-subscribe latency is larger.
SUBSCRIBE_WAIT_S = 60.0

results: list[bool] = []
assertions: list[dict] = []
failed_labels: list[str] = []
# 前置（M-471）：靶上 App 未与网关握手（未配对/未链接）时本道判不了 —— 记 SKIP 交回（exit 77），
# 不把它读成产品红。见 ensure_linked()。
skipped_precondition = False


def check(label: str, ok: bool, detail: str = "") -> None:
    results.append(bool(ok))
    assertions.append({"label": label, "ok": bool(ok), "detail": detail})
    if not ok:
        failed_labels.append(label)
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f" — {detail}" if detail else ""), flush=True)


def env() -> dict:
    """The two config items this gate needs, from the gateway env file or the process environment.

    `devhost.env_value` prefers the file (normal host) and falls back to an exported variable, so a
    run without a readable env file no longer dies in `read_text` before measuring anything.
    """
    return {k: devhost.env_value(k) for k in ("HERMESLINK_APP_TOKEN", "HERMESLINK_DB_URL")}


def adb(*args: str, timeout: int = 60) -> str:
    return devhost.shell("adb " + " ".join(args), timeout).strip()


def applog(tail: int = 400) -> str:
    return adb("logcat", "-d", "-t", str(tail), "-s", "HermesLink")


def screen_text() -> str:
    """On-screen text (text OR content-desc), visual order, via the multi-strategy reader.

    `ui_dump.read_nodes()` deletes first and tries several transports; emu_ui's single transport can
    return the previous screen. `text or desc` keeps content-descriptions too.
    """
    rows = [(n["box"][1], n["box"][0], n["text"] or n["desc"])
            for n in ui_dump.read_nodes() if (n["text"] or n["desc"])]
    return " | ".join(t for _, _, t in sorted(rows))


def wait_linked(timeout: float = LINK_TIMEOUT) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        if "linked (hello.ack)" in applog(600):
            return True
        time.sleep(1.0)
    return False


def link_state() -> tuple[str, str]:
    """Classify the App↔gateway link: linked / not_paired / offline / not_linked + evidence.

    The three failure classes are kept apart (A-342): 'not paired' (the credential was rejected —
    only a re-pair fixes it), 'offline' (the App is up but shows its offline state) and 'not linked'
    (no hello.ack landed in the window). Collapsing them into one `FAIL` hid which precondition broke.
    """
    log = applog(800)
    if "linked (hello.ack)" in log:
        return "linked", "logcat: linked (hello.ack)"
    if "device credential rejected" in log or "HTTP 401" in log:
        return "not_paired", "logcat: device credential rejected (HTTP 401) — the App is not paired"
    s = screen_text()
    if "unconfigured" in s or "未配置" in s or "Server URL" in s:
        return "not_paired", f"the App shows the unconfigured/pairing screen: {s[:120]}"
    if "no hello.ack" in log or "handshake timeout" in log:
        return "not_linked", "logcat: handshake timeout (no hello.ack)"
    if "offline" in s:
        return "offline", f"the App shows an offline state: {s[:120]}"
    return "not_linked", "no 'linked (hello.ack)' in logcat"


def repair_pairing() -> tuple[bool, str]:
    """Re-pair the App through the real pairing flow (device_pairing.py) when the credential was
    rejected — the one case a restart cannot fix.

    Output is captured so the pairing gate's own FAIL lines do not leak into THIS gate's readings
    (hlopd reads any `^FAIL` line as this gate's red). No bypass: it drives the real UI flow.
    """
    script = Path(__file__).resolve().with_name("device_pairing.py")
    if not script.is_file():
        return False, f"no pairing script at {script}"
    try:
        proc = subprocess.run([sys.executable, str(script)], capture_output=True, text=True,
                              timeout=360)
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"pairing script failed: {exc}"
    tail = [ln for ln in (proc.stdout or "").strip().splitlines() if ln.strip()][-1:]
    return proc.returncode == 0, f"device_pairing exit={proc.returncode} {tail[0] if tail else ''}"


def ensure_linked(tag: str, attempts: int = LINK_ATTEMPTS) -> bool:
    """Make 'the App is linked to the gateway (hello.ack)' a PRECONDITION.

    Polls the fresh logcat (launch() cleared it) and, on failure, restarts the App (bounded) and
    re-polls instead of just waiting longer. A revoked credential is the one case a restart cannot
    fix: there the real pairing flow is run once. Returns True only when linked; otherwise names
    'not paired' / 'offline' / 'not linked' and records a **SKIP** (M-471): a precondition that is
    not met is a fixture/environment condition, never a product red (the caller returns exit 77, the
    device shell maps it to skip/not-red, same as device_catchup_poll / device_chat_dates).
    """
    global skipped_precondition
    for attempt in range(1, attempts + 1):
        if wait_linked():
            check(f"{tag}: the app is linked to the gateway (hello.ack) (precondition)", True)
            return True
        state, detail = link_state()
        if state == "not_paired":
            ok, note = repair_pairing()
            print(f"      ({tag}: re-pairing via device_pairing.py — {note})", flush=True)
            if ok and wait_linked():
                check(f"{tag}: the app is linked to the gateway (hello.ack) (precondition)", True,
                      "after re-pairing")
                return True
            skipped_precondition = True
            print(f"SKIP  {tag}: 靶上 App 未连上网关（未配对，app 未与 staging 握手）—— {detail}；"
                  f"re-pairing: {note}。属夹具/环境未就绪，本道判不了，不判产品红"
                  f"（先 prepare_device 重配靶）", flush=True)
            return False
        print(f"      ({tag}: link not up ({state}: {detail}); restarting the App — "
              f"attempt {attempt}/{attempts})", flush=True)
        launch()
    state, detail = link_state()
    skipped_precondition = True
    print(f"SKIP  {tag}: 靶上 App 未连上网关（未配对/未链接）：冷启后日志里没有 `linked (hello.ack)`"
          f" —— {state}: {detail}。探针会话同步不进来，本道判不了，属夹具/环境未就绪，"
          f"不判产品红（先 prepare_device 重配靶）", flush=True)
    return False


def subscribe_evidence() -> str:
    """App-side evidence for why the fresh pair did not show as subscribed (A-342 #336).

    `pushSubscriptions` logs `subscribe push n=<k>` on a successful send and
    `subscribe push FAILED n=<k>: <reason>` when the socket refused it (recorded in `subscribedPairs`
    only on success). `refreshContacts` records a REST failure under `OpFailures.CONTACTS_REFRESH`.
    Name the tail so the red separates "the App never pushed" (refresh failed / no new pair fetched)
    from "it pushed but the gateway has not recorded it" (a gateway/diagnostics reading).
    """
    log = applog(1200)
    lines = [ln.strip() for ln in log.splitlines()
             if "subscribe" in ln or "CONTACTS_REFRESH" in ln or "contacts" in ln.lower()]
    if not lines:
        return "logcat: no subscribe/contacts line"
    return "logcat: " + " ⟂ ".join(ln[:120] for ln in lines[-4:])


def connected_device_ids() -> set:
    """被测网关当前已连的 App device id 集合（`/api/v1/diagnostics` 的 `clients[].device`）。

    为什么不再读 logcat：门禁跑的是 **release** 包（设备壳装 `app-release.apk`），owner 2026-12-02
    定的日志口径（M-781）是**编译期**开关 —— `HlLog` 的 logcat 镜像只在 debug 构建存在
    （`build.gradle.kts` release 分支 `HL_LOG=false`，R8 折掉 `android.util.Log`）。经 `HlLog.i` 打的
    `device authenticated:`（`GatewaySocket.kt:112`）在 release 包里**永不出现**（对照：`linked
    (hello.ack)` 走裸 `android.util.Log`（`Link.kt:1590`），release 仍在，故 `wait_linked` 能过）。
    按 logcat 读 release 的 `device authenticated` = 恒红（12-12 夜间扫该道 2/5，FAIL 即此）。网关这份
    inventory 是 release 也在的、可读的来源（同一 base + app token）。同修 / 同口径：`device_approval_shade.py`
    （M-808 d0cf686）与 `device_card_regression.py`。
    """
    token = env().get("HERMESLINK_APP_TOKEN", "")
    if not token:
        return set()
    req = urllib.request.Request(f"{BASE}/api/v1/diagnostics",
                                 headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            inv = json.loads(resp.read() or b"{}")
    except (urllib.error.URLError, OSError, ValueError):  # noqa: BLE001 - one poll failed = "not yet"
        return set()
    return {c.get("device") for c in (inv.get("clients") or []) if c.get("device")}


def app_device_id(baseline: set) -> str:
    """THIS emulator's device id —— 冷启后 `clients[].device` 里**新出现**的那一个。

    订阅是**每台设备**的：owner 的其它安装也订阅同一 (node, profile)，所以「有 App 订阅了」不等于
    「**这台**订阅了」（2026-11-02 实测）。做法：`launch()` 先 force-stop 本机 App，它从 `clients[]` 里
    退掉（不在 `baseline`），冷启后重新认证即出现，差集就是本机 —— 多设备在线时别的设备不在差集里。
    要等：认证在链接后几秒（实测单读时 100% 空）。
    """
    deadline = time.time() + 45
    while time.time() < deadline:
        fresh = connected_device_ids() - baseline
        if fresh:
            return sorted(fresh)[0]
        time.sleep(2.0)
    return ""


# ---------------------------------------------------------------- 一次性节点


class NodeLink:
    """一条 `/node` WS：hello 建 nodes/profiles 行，之后 `say` 逐条发并等 ack。"""

    def __init__(self, token: str, profiles: list[str]) -> None:
        self.token = token
        self.profiles = profiles
        self.session: aiohttp.ClientSession | None = None
        self.ws: aiohttp.ClientWebSocketResponse | None = None

    async def open(self) -> None:
        self.session = aiohttp.ClientSession()
        self.ws = await self.session.ws_connect(
            BASE.replace("http", "ws") + "/node",
            headers={"Authorization": f"Bearer {self.token}"},
            heartbeat=30,
        )
        await self.ws.send_str(json.dumps({
            "op": "hello", "protocol": 1, "node": NODE,
            "profiles": self.profiles, "since_seq": 0,
        }))
        await asyncio.sleep(0.3)

    async def pump(self, budget: float = 0.05) -> list[dict]:
        frames: list[dict] = []
        if self.ws is None or self.ws.closed:
            return frames
        end = time.time() + budget
        while True:
            remain = end - time.time()
            if remain <= 0:
                return frames
            try:
                msg = await asyncio.wait_for(self.ws.receive(), remain)
            except asyncio.TimeoutError:
                return frames
            if msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED,
                            aiohttp.WSMsgType.ERROR):
                return frames
            if msg.type != aiohttp.WSMsgType.TEXT:
                continue
            try:
                frames.append(json.loads(msg.data))
            except ValueError:
                continue

    async def say(self, profile: str, text: str, wait_ack: float = 2.0) -> bool:
        """发一条并等网关 `ack` —— 播种必须确认落库，否则联系人表拿不到这一对。"""
        await self.pump(0.05)
        assert self.ws is not None
        msg_id = f"m-{time.time_ns()}"
        await self.ws.send_str(json.dumps({
            "op": "message", "target": {"profile": profile},
            "msg_id": msg_id, "text": text,
        }))
        end = time.time() + wait_ack
        while time.time() < end:
            for frame in await self.pump(min(0.3, max(0.01, end - time.time()))):
                if frame.get("op") == "ack" and frame.get("msg_id") == msg_id:
                    return True
        return False

    async def close(self) -> None:
        if self.ws is not None and not self.ws.closed:
            await self.ws.close()
        if self.session is not None and not self.session.closed:
            await self.session.close()


# ---------------------------------------------------------------- 读数


async def subscribed_by_device(session: aiohttp.ClientSession, token: str,
                               pair: str, device: str, timeout: float = 30.0) -> bool:
    """等**这台** App 订阅了这一对。诊断里的订阅表是每台设备的，owner 手机常年在线，
    只按 pair 找会命中他的订阅而假绿（2026-11-02 实测踩过）。"""
    end = time.time() + timeout
    while time.time() < end:
        try:
            async with session.get(BASE + "/api/v1/diagnostics",
                                   headers={"Authorization": f"Bearer {token}"}) as resp:
                inv = await resp.json()
        except Exception:  # noqa: BLE001 - 一次失败的轮询只是「还没到」
            await asyncio.sleep(0.5)
            continue
        for c in inv.get("clients") or []:
            if c.get("device") == device and pair in (c.get("profiles") or []):
                return True
        await asyncio.sleep(0.5)
    return False


def launch() -> set:
    """Force-stop → 记下当前在线 device id（本机 App 已退，不在集合里）→ 冷启。

    返回的 baseline 供 `app_device_id()` 取差集认本机（见其 docstring）——release 包不带
    `device authenticated` 的 logcat，只能从网关 inventory 的**前后差**认这台。
    """
    adb("shell", "am", "force-stop", PKG)
    time.sleep(1.5)  # 等本机 App 的 socket 从网关 clients[] 里退掉，baseline 才不含它
    baseline = connected_device_ids()
    adb("logcat", "-c")
    adb("shell", "am", "start", "-n", f"{PKG}/.MainActivity")
    return baseline


# ---------------------------------------------------------------- 清理


async def cleanup(store, profiles: list[str]) -> None:
    async with store.pool.acquire() as conn:
        m = await conn.execute("DELETE FROM messages WHERE node_id = $1", NODE)
        p = await conn.execute("DELETE FROM profiles WHERE node_id = $1", NODE)
        n = await conn.execute("DELETE FROM nodes WHERE node_id = $1", NODE)
    print(f"cleanup: messages={m} profiles={p} nodes={n} for {NODE} "
          f"(db={devhost.db_name()})", flush=True)


async def purge_leaked_fixtures(store) -> int:
    """删掉别的设备门禁泄漏进共享 staging DB 的夹具行（谓词见 LEAKED_FIXTURE_WHERE）。

    返回删掉的行数 —— 这是个**读数**（诊断覆盖）：>0 说明环境曾被污染，本道是在清理后的
    （而非累积污染的）联系人表上量的产品行为。
    """
    total = 0
    async with store.pool.acquire() as conn:
        for table in ("messages", "profiles", "nodes"):
            status = await conn.execute(f"DELETE FROM {table} WHERE {LEAKED_FIXTURE_WHERE}")
            try:
                total += int(status.split()[-1])
            except (ValueError, IndexError):
                pass
    return total


async def main() -> int:
    # 靶丢了 APK 时先报环境类 FAIL（见 devhost.require_app_installed），别对着空屏扫 240 s 报产品红。
    if not devhost.require_app_installed():
        return 1
    # 网关夹具 env 读不到（app token / DB）时同样先报环境类 FAIL：旧行为打一句 `!! …missing`
    # 后 exit 1，产不出可判读数，hlopd 只能记 fails=1 当成产品红。
    if not devhost.require_gateway_env():
        return 1
    cfg = env()
    app_tok = cfg.get("HERMESLINK_APP_TOKEN", "")
    if not app_tok:
        print("!! HERMESLINK_APP_TOKEN missing — cannot read diagnostics / mint a node")
        return 1
    if not devhost.db_name().strip():
        print("!! cannot determine the database under test (devhost.db_name())")
        return 1
    print(f"setup: node={NODE} base={BASE} db={devhost.db_name()}", flush=True)

    node_tok = devhost.node_credential(NODE)

    sys.path.insert(0, str(GW))
    from hermeslink_gateway.store import Store

    store = Store(cfg["HERMESLINK_DB_URL"])
    await store.connect()

    purged = await purge_leaked_fixtures(store)
    print(f"fixture hygiene: purged {purged} leaked device-gate rows "
          f"({LEAKED_FIXTURE_WHERE}) from {devhost.db_name()}", flush=True)

    nl = NodeLink(node_tok, [WARM_PROFILE, TEST_PROFILE])
    async with aiohttp.ClientSession() as session:
        try:
            await nl.open()
            assert nl.session is not None

            # ---- round 1: warm-up —— 塞一对 + 冷启 + 等订阅（同时给 Room 缓存种一行）----
            # 「App 已 linked」是**前置**：链路没起来就量订阅，只会把「App 没链上」报成产品红
            # （4/5 passed / 「屏上 Tunnel · offline」就是这么来的）。ensure_linked 会有限重启并
            # 点名 offline / 未配对 / 没链接；前置不过就停手，不用坏状态再量。
            await store.ensure_profile(NODE, WARM_PROFILE)
            warm_seeded = await nl.say(WARM_PROFILE, f"warm seed {RUN}")
            warm_baseline = launch()
            warm_linked = ensure_linked("warm-up")
            if warm_linked:
                device = app_device_id(warm_baseline)
                warm_subscribed = await subscribed_by_device(
                    session, app_tok, f"{NODE}/{WARM_PROFILE}", device, timeout=SUBSCRIBE_WAIT_S)
                check("warm-up: the emulator's own device id is known "
                      "(so 'subscribed' means THIS device)",
                      bool(device), device or "not found in logcat")
                check("warm-up: the first fresh pair is subscribed after cold start",
                      warm_seeded and warm_subscribed,
                      f"seeded={warm_seeded} subscribed={warm_subscribed}"
                      + ("" if warm_subscribed else f" · {subscribe_evidence()}"))
                adb("shell", "am", "force-stop", PKG)
                time.sleep(1.0)

                # ---- round 2: the test —— 一个从未见过的新 pair，冷启后不许再点刷新 ----
                await store.ensure_profile(NODE, TEST_PROFILE)
                test_seeded = await nl.say(TEST_PROFILE, f"test seed {RUN}")
                test_baseline = launch()
                test_linked = ensure_linked("test")
                if test_linked:
                    device = app_device_id(test_baseline) or device
                    test_subscribed = await subscribed_by_device(
                        session, app_tok, f"{NODE}/{TEST_PROFILE}", device, timeout=SUBSCRIBE_WAIT_S)
                    check("test: the NEW pair is subscribed with no manual refresh "
                          "(pushSubscriptions ran after applyContactsDiff)",
                          test_seeded and test_subscribed,
                          f"seeded={test_seeded} subscribed={test_subscribed} device={device or '?'}"
                          + ("" if test_subscribed else f" · {subscribe_evidence()}"))
        except Exception as exc:  # noqa: BLE001 - 门禁的失败要出现在断言里，不是 traceback 里
            check("the two rounds ran to completion", False,
                  f"{type(exc).__name__}: {exc} — nothing was measured, see setup lines above")
        finally:
            await nl.close()
            try:
                await cleanup(store, [WARM_PROFILE, TEST_PROFILE])
            except Exception as exc:  # noqa: BLE001 - 清理失败不能盖住门禁自己的结论
                print(f"cleanup failed: {exc}", flush=True)

    await store.close()
    # 前置未成立（App 未与网关握手）时记 SKIP(77)：设备壳按 runner 约定转成 skip、不计产品红
    # （见 ensure_linked）。判据本体一格未动 —— 只是不再把夹具/环境未就绪当产品红。
    if skipped_precondition:
        print("SKIP  device_contacts_subscribe: 靶上 App 未连上网关（未配对/未链接）—— 属夹具/环境"
              "未就绪，不计产品红（先 prepare_device 重配靶）", flush=True)
        return 77
    passed = sum(1 for r in results if r)
    if passed != len(results):
        print(f"FAIL verdict — {len(failed_labels)} assertion(s) failed: "
              + " | ".join(failed_labels), flush=True)
    print(f"\n{passed}/{len(results)} passed", flush=True)
    return 0 if passed == len(results) and results else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
