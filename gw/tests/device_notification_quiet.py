#!/usr/bin/env python3
"""设备门禁：静音时段只在窗口内静音 —— 两向都测，每向都有一条能归属到「这一条消息」的回执。

为什么设备侧只剩「设状态 + 读两处回执」：判定已经拆成 `QuietHours.decide` 的纯函数（JVM 单测
覆盖），MainActivity 开了 intent 钩子（`hl_quiet_on` / `hl_quiet_from` / `hl_quiet_to`，仅 DEBUG
包或私有目录 `files/gate_hook` 存在时生效）。旧版靠 UI 导航拨开关、改设备时钟，慢且不稳。

**时序是这个门禁唯一的难点，四步顺序不能换：**

  1) 播种：冷启动**之前**先往该 profile 发一条 seed（`/node` WS，与 device_notification.py 同模式）。
     没有它，这个 (node, profile) 在网关里只是个空 profile 行；有了它，App 冷启动那次
     `GET /api/v1/contacts` 才拿得到这一对；
  2) 冷启动：force-stop → `am start` 带三个 extra → 等 `gate hook: quiet …` 与 `linked (hello.ack)`；
  3) 订阅：App 的 hello 带的是**进程内存里**的联系人（冷启动刚 seed 的那一对还不在里面），
     而 `refreshContacts` 里 `pushSubscriptions()` 跑在 `applyContactsDiff()` **之前** —— 所以
     hello.ack 触发的那次刷新会把新联系人画上屏，却不会把新 pair 推给网关（实测 2026-11-04：
     网关日志 `-> 0 client(s) [-]`，28 s 后才有另外的 client 回放）。用户侧等价动作是点一下
     联系人列表的「刷新」（`refreshContacts(force = true)`），下一次 push 才带上新 pair。
     这里就点这一下，并且**以网关 /api/v1/diagnostics 的订阅表为准**确认订阅成立；
  4) 测量：HOME 置后台（不是 back，back 会退栈）→ 清日志 → 才发被测消息 → 等该 profile 的
     `quiet window:` 行。

判据（每向一个独立 profile：上一条的通知行不能污染下一条）：

  甲）窗口包住当前时间（from=now-60m，to=now+60m；跨午夜由 from>to 表示，decide 自己会绕）：
      `quiet window: … active=true profile=<p>`，且通知栏里没有这条水印；
  乙）`hl_quiet_on=false`：`active=false`，且通知栏里出现这条水印。

三种失败读数的含义（detail 里直接写出来，免得下次又要靠猜）：

  app_saw=False       —— 消息根本没走到 App 的通知路径（pair 没订阅上 / fan-out 漏了），
                         是夹具或投递的问题，不是静音规则错；
  decision=None       —— App 处理了这条，却没为本 profile 跑静音规则（`skip=` 会说明它在哪一步
                         就被挡下了：app-visible 是 App 还在前台，notifications-disabled 是权限）；
  stamp_in_shade=True —— 规则说静音，通知栏却有这一行（真的响了）。

    python3 gw/tests/device_notification_quiet.py
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
import time
from pathlib import Path

import aiohttp

import devhost

PKG = "cd.hermes.hermeslink"
PERM = "android.permission.POST_NOTIFICATIONS"      # pm grant 用的是清单里的权限名
OP = "POST_NOTIFICATION"                            # appops 用的是 op 名，少一个 S
HOOK = f"/data/data/{PKG}/files/gate_hook"
HERE = Path(__file__).resolve().parent
GW = HERE.parent                      # gw/ —— 只为 import store 做清理
RUN = str(int(time.time()))
NODE = f"quiet-node-{RUN}"
BASE = devhost.gw_base()
results: list[bool] = []
assertions: list[dict] = []
stats = {"dumps": 0, "refreshes": 0}


def check(label: str, ok: bool, detail: str = "") -> None:
    results.append(bool(ok))
    assertions.append({"label": label, "ok": bool(ok), "detail": detail})
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f" — {detail}" if detail else ""), flush=True)


def adb(*args: str, timeout: int = 60) -> str:
    return devhost.shell("adb " + " ".join(args), timeout).strip()


def applog(tail: int = 400) -> str:
    """App 自己的日志。tail 只为限制读取量：一次冷启动的 HermesLink 行数远小于 400。"""
    return adb("logcat", "-d", "-t", str(tail), "-s", "HermesLink")


def ui(*args: str, timeout: int = 60) -> str:
    """UI 驱动器（`app/tools/emu_ui.py`，devhost 每次运行前同步到 /tmp）。

    只用一个动作：点联系人列表右上角的「刷新」。它走的是 `refreshContacts(force = true)`，
    会绕过 30 s 的 TTL —— 也就是 App 自己认的「用户手动刷新」，不是门禁偷偷改状态。
    """
    cmd = " ".join(f'"{a}"' if " " in a else a for a in args)
    out = devhost.run(f'cd /tmp && python3 emu_ui.py {cmd}', timeout)
    return (out.stdout or "").strip()


# ---------------------------------------------------------------- 夹具：钩子的开关


def ensure_gate_hook() -> tuple[bool, bool]:
    """(present, created_by_us) —— `files/gate_hook` 让 release 包也认那三个 extra。

    先按「adbd 已经是 root」直接写（模拟器多数如此，省掉一次 adbd 重启 ~1.5 s）；不行再
    `adb root`；再不行赌一把 `run-as`（debuggable 包）。第三个返回值让清理只删自己造的那个，
    不把部署预置的夹具一起收走。

    device 侧的复合命令要整条加引号：devhost 走 `bash -c`，不引的话 `;` 会在**宿主机**上断开，
    `touch` 落在本机而设备上什么都没发生（这种「夹具假成功」最贵）。
    """
    if "gate_hook" in adb("shell", f"'ls {HOOK}'"):
        return True, False
    adb("shell", f"'mkdir -p /data/data/{PKG}/files; touch {HOOK}'")
    if "gate_hook" in adb("shell", f"'ls {HOOK}'"):
        return True, True
    # adbd 重启期间发的命令会被静默丢掉 → 按身份等到 root 再写（不要再 `adb root` + 固定 sleep）。
    devhost.adb_root()
    adb("shell", f"'mkdir -p /data/data/{PKG}/files; touch {HOOK}'")
    if "gate_hook" in adb("shell", f"'ls {HOOK}'"):
        return True, True
    adb("shell", "run-as", PKG, "touch", "files/gate_hook")
    return "gate_hook" in adb("shell", "run-as", PKG, "ls", "files"), True


def ensure_notifications() -> str:
    """通知权限是前置条件，不是断言对象：`device_notif_denied` 会 revoke 再 grant，
    全量扫描里它跑在前面，漏恢复一次就变成「根本没走到通知这条路径」。"""
    adb("shell", "pm", "grant", PKG, PERM)
    out = adb("shell", "appops", "get", PKG, OP)
    if "allow" not in out:
        adb("shell", "cmd", "appops", "set", PKG, OP, "allow")
        out = adb("shell", "appops", "get", PKG, OP)
    return out


# ---------------------------------------------------------------- 窗口：只用设备时钟换算


def _hhmm(minute: int) -> str:
    minute %= 1440
    return f"{minute // 60:02d}:{minute % 60:02d}"


def window_now() -> tuple[str, str, str]:
    """(from, to, now) —— 包住当前时间的两小时窗口。

    从设备读时钟（App 的 decide 用的就是它），但**不改**它。跨午夜时 from > to，
    `QuietHours.decide` 把这种窗口当「绕一圈」处理，正是它单测里覆盖的形状。
    """
    now = adb("shell", "date", "+%H:%M")
    m = re.match(r"(\d{1,2}):(\d{2})", now)
    if not m:
        raise RuntimeError(f"device clock unreadable: {now!r}")
    cur = int(m.group(1)) * 60 + int(m.group(2))
    return _hhmm(cur - 60), _hhmm(cur + 60), _hhmm(cur)


# ---------------------------------------------------------------- 读数


def shade() -> str:
    stats["dumps"] += 1
    return adb("shell", "dumpsys", "notification", "--noredact")


def parse_quiet(line: str) -> dict:
    fields = dict(re.findall(r"(enabled|valid|from|to|now|active)=([^\s]+)", line))
    fields["active"] = fields.get("active") == "true"
    fields["enabled"] = fields.get("enabled") == "true"
    return fields


def read_app(profile: str) -> tuple[dict | None, bool, str]:
    """(decision, app_saw, skip_reason) —— 只看能归属到这个 profile 的行。

    `quiet window:` 行带 `profile=`，是「这一条真的进了通知路径并跑过规则」的回执；
    `notify: skipped (…) profile=` 是它在规则之前就被挡下时的说法（app-visible / 权限）。
    两者都没有 = App 没见过这条消息，与规则无关。
    """
    decision, saw, skip = None, False, ""
    for line in applog(300).splitlines():
        if "gate hook:" in line or f"profile={profile}" not in line:
            continue
        saw = True
        if "quiet window:" in line:
            decision = parse_quiet(line.split("HermesLink", 1)[-1].strip())
        m = re.search(r"notify: skipped \((\S+)\)", line)
        if m:
            skip = m.group(1)
    return decision, saw, skip


async def wait_quiet(nl: "NodeLink", profile: str, timeout: float = 8.0):
    """等这一条的回执。只轮询 logcat（0.3 s 一次），不 dump 页面。"""
    end = time.time() + timeout
    decision, saw, skip = None, False, ""
    while time.time() < end:
        await nl.drain(0.05)  # 顺手把节点 socket 的缓冲读掉，别让连接卡住
        decision, saw, skip = read_app(profile)
        if decision is not None:
            return decision, saw, skip
        await asyncio.sleep(0.3)
    return decision, saw, skip


def shade_poll(stamp: str, tries: int = 4, gap: float = 1.0) -> bool:
    """通知栏里有没有这一行；最多 dump `tries` 次。"""
    for i in range(tries):
        if stamp in shade():
            return True
        if i + 1 < tries:
            time.sleep(gap)
    return False


# ---------------------------------------------------------------- 一次性节点


class NodeLink:
    """一条 `/node` WS 走完两半：hello 先建 nodes 行（profiles 有 FK 指向它），之后逐条发。"""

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
        """把缓冲里已有的帧读掉并返回（心跳 / presence 之类没有 op 的帧直接忽略在调用方）。"""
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
                continue  # ping/pong 由 aiohttp 处理，别因为一帧 PING 就放弃等 ack
            try:
                frames.append(json.loads(msg.data))
            except ValueError:
                continue

    async def drain(self, budget: float = 0.05) -> None:
        await self.pump(budget)

    async def say(self, profile: str, text: str, wait_ack: float = 1.5) -> bool:
        """发一条并等网关的 `ack` —— 播种必须**确认落库**，否则冷启动读到的联系人不含它。

        发出去就不管的话，失败会以 `app_saw=False` 的形状出现，看起来像静音规则坏了
        （实测 2026-11-04：两半都红，日志 `0 client(s)`）。
        """
        await self.drain(0.05)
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


async def subscribed_pairs(session: aiohttp.ClientSession, token: str) -> set[str]:
    """网关视角下**所有** App 连接订阅的 `node/profile` 集合。"""
    try:
        async with session.get(BASE + "/api/v1/diagnostics",
                               headers={"Authorization": f"Bearer {token}"}) as resp:
            inv = await resp.json()
    except Exception:  # noqa: BLE001 - 一次失败的轮询只是「还没到」
        return set()
    return {p for c in inv.get("clients") or [] for p in (c.get("profiles") or [])}


async def wait_subscribed(session: aiohttp.ClientSession, token: str, pair: str,
                          timeout: float = 4.0) -> bool:
    end = time.time() + timeout
    while True:
        if pair in await subscribed_pairs(session, token):
            return True
        if time.time() >= end:
            return False
        await asyncio.sleep(0.25)


async def ensure_subscribed(session: aiohttp.ClientSession, token: str, profile: str,
                            log: list[str]) -> bool:
    """确认**这一对**已经在网关的订阅表里；不在就点一次「刷新」，最多两次。

    冷启动的 hello 带的是进程内存里的联系人，新 seed 的那一对要等一次 `pushSubscriptions`
    才会上报；而 App 的首次刷新发生在 `applyContactsDiff` 之前，所以只靠冷启动是不够的。
    点「刷新」是用户本来就会做的动作，代价 ~1 s，比等 30 s 的 TTL 轮询便宜。
    """
    pair = f"{NODE}/{profile}"
    if await wait_subscribed(session, token, pair, timeout=1.5):
        return True
    for attempt in range(2):
        stats["refreshes"] += 1
        out = ui("desc", "Refresh")
        log.append(f"refresh[{attempt + 1}]={out or 'no-output'}")
        if await wait_subscribed(session, token, pair, timeout=4.0):
            return True
    return False


# ---------------------------------------------------------------- 一「半」：播种 → 冷启 → 订阅 → 后台 → 发 → 读


def start_app(on: bool, frm: str = "", to: str = "") -> None:
    cmd = f"am start -n {PKG}/.MainActivity --ez hl_quiet_on {'true' if on else 'false'}"
    if on:
        cmd += f" --es hl_quiet_from {frm} --es hl_quiet_to {to}"
    adb("shell", cmd)


def wait_hook_and_link(timeout: float = 10.0) -> tuple[bool, bool, bool | None]:
    """等两行日志：钩子生效（`gate hook: quiet …`）与 App 上线（`linked (hello.ack)`）。

    第三个返回值是钩子写进去的 `enabled=`：失败退出时靠它决定要不要把开关收回默认值。
    """
    end = time.time() + timeout
    hook = linked = False
    enabled: bool | None = None
    while time.time() < end:
        log = applog(400)
        hook = hook or "gate hook: quiet" in log
        linked = linked or "linked (hello.ack)" in log
        m = re.findall(r"gate hook: quiet enabled=(\w+)", log)
        if m:
            enabled = m[-1] == "true"
        if hook and linked:
            break
        time.sleep(0.4)
    return hook, linked, enabled


async def run_half(nl: NodeLink, session: aiohttp.ClientSession, token: str, tag: str,
                   profile: str, on: bool, stamp: str, state: dict) -> dict:
    t0 = time.time()
    frm = to = now = ""
    if on:
        frm, to, now = window_now()
        print(f"setup: window now={now} from={frm} to={to}", flush=True)

    # 1) 播种：先让它成为网关里的一个真会话（有消息行），冷启动的联系人表才带得上它。
    seed = f"seed-{tag}-{RUN}"
    seeded = await nl.say(profile, seed)
    print(f"setup[{tag}]: seed acked={seeded} text={seed}", flush=True)

    # 2) 冷启动（钩子要在这之前摆好；`applyQuietGateHook` 必须在 ChatLinkService.start 之前跑）。
    adb("shell", "am", "force-stop", PKG)
    adb("logcat", "-c")           # 上一半/上一道门禁的 hello.ack 不能冒充这一次
    start_app(on, frm, to)
    hook, linked, hook_enabled = wait_hook_and_link()
    state["hook_enabled"] = hook_enabled   # 失败退出时靠它决定要不要把开关收回默认值

    # 3) 订阅：点刷新把新 pair 推给网关，并以网关的订阅表为准。
    notes: list[str] = []
    subscribed = await ensure_subscribed(session, token, profile, notes)
    print(f"setup[{tag}]: hook={hook} enabled={hook_enabled} linked={linked} "
          f"subscribed={subscribed} {' '.join(notes)}", flush=True)

    # 4) 置后台：`Notify.message` 第一行就是 `if (Link.appVisible) return`，前台时消息只上屏。
    #    HOME 而不是 back：back 会把 App 退栈（任务被结束，socket 也跟着没了）。
    adb("shell", "input", "keyevent", "KEYCODE_HOME")
    await asyncio.sleep(0.8)
    adb("logcat", "-c")
    await nl.say(profile, stamp)

    decision, saw, skip = await wait_quiet(nl, profile)
    if on:
        # 静音分支在 post 之前 return；日志行出现就意味着这条已经被处理完，拍一次 dump 够。
        time.sleep(0.4)
        in_shade = stamp in shade()
    else:
        time.sleep(0.3)
        in_shade = shade_poll(stamp, tries=4, gap=0.7)

    return {
        "tag": tag, "profile": profile, "stamp": stamp,
        "decision": decision, "saw": saw, "skip": skip,
        "in_shade": in_shade, "hook_enabled": hook_enabled,
        "seeded": seeded, "subscribed": subscribed,
        "secs": round(time.time() - t0, 1),
    }


def why(r: dict) -> str:
    """把「哪一半、哪一步」说清楚 —— 这三种读数过去都被笼统地写成「门禁红」。"""
    if not r["seeded"]:
        return ("app_saw=False: the SEED was never acked by the gateway, so the cold-start contact "
                "list could not contain this pair — fixture, not the rule")
    if not r["subscribed"]:
        return ("app_saw=False: no app client subscribed to this (node, profile) when the message "
                "was sent — the gateway logged `-> 0 client(s)`; the message is stored and only "
                "replayed on a later subscribe. fixture/transport, not the rule")
    if not r["saw"]:
        return ("app_saw=False: the message never reached the app's notify path "
                "(pair not subscribed / fan-out missed it) — fixture or transport, not the rule")
    if r["decision"] is None:
        if r["skip"] == "app-visible":
            return ("decision=None skip=app-visible: the app was still on screen when the message "
                    "landed, so it updated the list instead of notifying — HOME did not take effect")
        if r["skip"] == "notifications-disabled":
            return ("decision=None skip=notifications-disabled: POST_NOTIFICATION is off on this "
                    "device, so Notify.message returned before the rule")
        return ("decision=None: the app handled this message but never ran the quiet rule for this "
                "profile (wrong notify path)")
    if r["in_shade"] and r["decision"] is not None and r["decision"].get("active"):
        return "stamp_in_shade=True: the rule decided quiet and a banner was posted anyway"
    return ""


def detail(r: dict | None) -> str:
    if r is None:
        return "half did not run"
    d = r["decision"]
    head = (f"app_saw={r['saw']} decision="
            + ("None" if d is None else
               f"enabled={d['enabled']} from={d.get('from')} to={d.get('to')} "
               f"now={d.get('now')} active={d['active']}")
            + f" stamp_in_shade={r['in_shade']} seeded={r['seeded']} "
              f"subscribed={r['subscribed']} ({r['secs']}s)")
    if r["skip"]:
        head += f" skip={r['skip']}"
    reason = why(r)
    return head + (f" :: {reason}" if reason else "")


# ---------------------------------------------------------------- 清理


def write_artifact(extra: dict) -> Path:
    """把逐条读数落一份 JSON。

    运行器在**绿**的时候只把 `N/M passed` 抄进 run log（`^PASS` 行只在红时回显），
    于是「绿了」这一步没有可引用的读数。门禁自己写一份，路径同时出现在汇总行里。
    """
    import os as _os

    out_dir = Path(_os.environ.get("HERMESLINK_GATE_ARTIFACTS", "/tmp"))
    path = out_dir / f"device_notification_quiet-{RUN}.json"
    payload = {"node": NODE, "run": RUN, "db": devhost.db_name(), "base": BASE,
               "passed": sum(1 for r in results if r), "total": len(results),
               "assertions": assertions, **extra}
    try:
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2))
        (out_dir / "device_notification_quiet.last.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2))
    except OSError as exc:  # noqa: BLE001 - 落盘失败不该改变判定
        print(f"artifact write failed: {exc}", flush=True)
    return path


async def cleanup(store, created_hook: bool) -> None:
    async with store.pool.acquire() as conn:
        m = await conn.execute("DELETE FROM messages WHERE node_id = $1", NODE)
        p = await conn.execute("DELETE FROM profiles WHERE node_id = $1", NODE)
        n = await conn.execute("DELETE FROM nodes WHERE node_id = $1", NODE)
    print(f"cleanup: {m} / {p} / {n} for {NODE} (db={devhost.db_name()})", flush=True)
    if created_hook:
        adb("shell", f"rm -f {HOOK}")  # 只收自己造的那份夹具


async def main() -> int:
    t0 = time.time()
    # 走 devhost 的唯一入口（env 文件优先，读不到回退进程环境）—— 不要再直接 read_text env 文件：
    # lane 沙箱不回挂 staging env 时那会崩在"夹具没建起来"，看起来像产品红（A-503 同类）。
    token = devhost._app_token()
    if not token:
        print("!! HERMESLINK_APP_TOKEN missing — cannot read diagnostics / mint a node")
        return 1
    try:
        db_url = devhost.db_url()
    except RuntimeError as exc:
        print(f"!! cannot determine the database under test (devhost.db_url()): {exc}")
        return 1

    print(f"setup: node={NODE} base={BASE} db={devhost.db_name()}", flush=True)
    present, created_hook = ensure_gate_hook()
    print(f"setup: gate_hook={'present' if present else 'MISSING (hook inert on release)'} "
          f"created_by_us={created_hook}", flush=True)
    print(f"setup: notifications={ensure_notifications()}", flush=True)

    node_tok = devhost.node_credential(NODE)

    sys.path.insert(0, str(GW))
    from hermeslink_gateway.store import Store

    store = Store(db_url)
    await store.connect()
    inside, outside = f"quiet-{RUN}-in", f"quiet-{RUN}-out"
    stamp_a, stamp_b = f"quiet-a-{RUN}", f"quiet-b-{RUN}"
    nl = NodeLink(node_tok, [inside, outside])
    state: dict = {}
    a: dict | None = None
    b: dict | None = None
    try:
        await nl.open()
        assert nl.session is not None
        sess = nl.session
        # 联系人行先建好：App 在 hello.ack 后跑 refreshContacts → pushSubscriptions，
        # 订阅表里必须有这一对，fan-out 才会投给这台设备。
        await store.ensure_profile(NODE, inside)
        await store.ensure_profile(NODE, outside)

        a = await run_half(nl, sess, token, "inside", inside, True, stamp_a, state)
        check("inside the window the rule decides quiet (active=true for this message)",
              a["decision"] is not None and a["decision"]["active"] is True, detail(a))
        check("inside the window nothing is posted for this message",
              a["decision"] is not None and a["decision"]["active"] is True and not a["in_shade"],
              detail(a))

        b = await run_half(nl, sess, token, "outside", outside, False, stamp_b, state)
        check("outside the window the rule decides 'not quiet' (active=false)",
              b["decision"] is not None and b["decision"]["active"] is False, detail(b))
        check("outside the window the message is posted",
              b["saw"] and b["in_shade"], detail(b))
    except Exception as exc:  # noqa: BLE001 - 门禁的失败要出现在断言里，不是 traceback 里
        check("the two halves ran to completion", False,
              f"{type(exc).__name__}: {exc} — nothing was measured, see the setup lines above")
    finally:
        # 只有确认「最后一次钩子写的是 off」才放过；未知也按 on 处理 —— 静音开着的设备会让
        # 后面每一道通知门禁都红，收回去的 4 秒只在失败路径上付。
        if state.get("hook_enabled") is not False:
            adb("shell", "am", "force-stop", PKG)
            start_app(False)
            time.sleep(2.0)
        await nl.close()
        try:
            await cleanup(store, created_hook)
        except Exception as exc:  # noqa: BLE001 - 清理失败不能盖住门禁自己的结论
            print(f"cleanup failed: {exc}", flush=True)
        await store.close()

    passed = sum(1 for r in results if r)
    art = write_artifact({"halves": {"inside": a, "outside": b},
                          "dumps": stats["dumps"], "refreshes": stats["refreshes"],
                          "wall_s": round(time.time() - t0, 1)})
    print(f"readings: notification dumps={stats['dumps']} (budget 6), "
          f"contact refreshes={stats['refreshes']}, wall={round(time.time() - t0, 1)}s",
          flush=True)
    print(f"{passed}/{len(results)} passed  readings={art}", flush=True)
    return 0 if passed == len(results) and results else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
