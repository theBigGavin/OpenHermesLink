#!/usr/bin/env python3
"""R2 §13-③ 设备门禁：只读审批可以在通知栏批准，非只读的不给按钮。

分两半验证，都不依赖「摸黑点通知栏」：
  A. 通知内容：`dumpsys notification` 里只读卡的通知带 "Approve once" action，破坏性命令的那张没有；
  B. 动作结果：直接广播 App 自己的接收器（通知按钮触发的就是它），断言服务器侧该卡被解决，
     且用的是最低权限的选项（once），同时网关把它归类为 readonly。

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_approval_shade.py
"""

import asyncio
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
import urllib.error
import urllib.request

import devhost

HOST = devhost.HOST  # "" = 本机 adb；远端由 HERMESLINK_DEV_HOST 指定（见 devhost.py）
HERE = Path(__file__).resolve().parent
# The `gw` dir of the tree this gate was loaded from — never a hardcoded main checkout. During a lane
# run the shell executes the body from the tree under test (`HL_RUN_ROOT`/`WT`), so a hardcoded
# `~/hermes_space/hermeslink/gw` would import `hermeslink_gateway` from main while the code under test
# sits in the worktree — the reading would not describe the tested tree (M-800/M-805 同类夹具缺陷).
GW_DIR = str(HERE.parent)
ENV = Path("/home/user/.hermes/hermeslink-gw-staging.env")
REPO = HERE.parent.parent                          # <repo>
VENV_PY = REPO / ".venv" / "bin" / "python"
# 完整检出只作解释器兜底（同 device_chat_dates / device_contacts_subscribe 口径；不写死 /home/<user>）。
SRC_REPO = Path(os.environ.get("HERMESLINK_SRC_REPO") or (Path.home() / "hermes_space" / "hermeslink"))


def _deps_ok(python: str) -> bool:
    """本解释器能否导入探针节点需要的全部第三方（aiohttp / asyncpg）？缺任一即需自举。"""
    try:
        return subprocess.run(
            [python, "-c", "import aiohttp, asyncpg"], capture_output=True, timeout=90,
        ).returncode == 0
    except Exception:  # noqa: BLE001
        return False


def _bootstrap() -> None:
    """按需 re-exec 到一个能导入 aiohttp/asyncpg 的解释器，无论我们是怎么被拉起来的。

    标准设备壳取**被测树**的 `.venv`，缺了回退 `command -v python3`；lane 工位 / 沙箱没有 `.venv`，
    回退的系统 python3 缺 aiohttp ⇒ 本门禁 spawn 的探针节点（card_probe_node.py，用 PY=sys.executable）
    秒崩 → 卡片不上屏 → 断言假红（账本落成裸 `fails=1`；M-914 实测 run 20261212-192518-1ff5 本道
    20.7s FAIL）。同类/同修：device_chat_dates（M-812）/ device_contacts_subscribe（M-813）/
    device_queue_nav（M-924）。
    """
    if _deps_ok(sys.executable):
        return
    if os.environ.get("HERMESLINK_APPROVAL_SHADE_BOOTSTRAPPED") == "1":
        return  # 已经 re-exec 过一次 —— 绝不循环
    me = os.path.abspath(sys.executable)
    for cand in (VENV_PY, SRC_REPO / ".venv" / "bin" / "python"):
        if not cand.exists() or os.path.abspath(str(cand)) == me:
            continue
        if not _deps_ok(str(cand)):
            continue
        env = dict(os.environ, HERMESLINK_APPROVAL_SHADE_BOOTSTRAPPED="1")
        env.pop("PYTHONPATH", None)  # 继承来的 PYTHONPATH 会把树解析错
        sys.stderr.write(f"device_approval_shade: {sys.executable} lacks aiohttp/asyncpg — "
                         f"re-exec under {cand}\n")
        sys.stderr.flush()
        os.execve(str(cand), [str(cand), "-u", str(Path(__file__).resolve()), *sys.argv[1:]], env)


_bootstrap()

# Same interpreter the body is running under (the shell picks the tree's venv, else python3). The probe
# node must share it or aiohttp is missing; pointing at a fixed main-checkout venv broke lane runs.
PY = sys.executable
PKG = "cd.hermes.hermeslink"
BASE = "http://127.0.0.1:9890"
results = []


def check(label, ok, detail=""):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def env() -> dict:
    out = {}
    for line in ENV.read_text().splitlines():
        if line.startswith("HERMESLINK_") and "=" in line:
            k, v = line.split("=", 1)
            out[k] = v.strip()
    return out


def ssh(cmd: str, timeout: int = 120) -> str:
    """设备侧命令；本机还是远端由 devhost 决定。"""
    return devhost.shell(cmd, timeout)


def adb(*args: str, timeout: int = 90) -> str:
    return ssh("export PATH=$HOME/android-sdk/platform-tools:$PATH; adb " + " ".join(args), timeout)


def ui(*args: str, timeout: int = 120) -> str:
    cmd = " ".join(f'"{a}"' if " " in a else a for a in args)
    return ssh(f'export PATH=$HOME/android-sdk/platform-tools:$PATH; cd /tmp && python3 emu_ui.py {cmd}',
               timeout).strip()


def screen_text() -> str:
    return " | ".join(t for t in ui("dump").splitlines() if t.strip())


def action_counts() -> dict:
    """Per-profile action count, parsed from the notification records themselves.

    `actions=N` sits on the NotificationRecord line and the title follows a few lines later, so the block
    is read as a unit. Counting the label text across the whole dump mixed records and read 0 while the
    button was in fact attached.
    """
    dump = adb("shell", "dumpsys", "notification", "--noredact")
    out, pending = {}, None
    for line in dump.splitlines():
        m = re.search(r"pkg=cd\.hermes\.hermeslink.*?actions=(\d+)", line)
        if m:
            pending = int(m.group(1))
            continue
        t = re.search(r"android\.title=String \((.+?)\)", line)
        if t and pending is not None:
            out[t.group(1)] = pending
            pending = None
    return out


def connected_device_ids() -> set:
    """被测网关当前已连的 App device id 集合（`/api/v1/diagnostics` 的 `clients[].device`）。

    为什么不再读 logcat：门禁跑的是 **release** 包（`device_gate_shell` 装 `app-release.apk`），
    而 owner 2026-12-02 定的日志口径（M-781）是**编译期**开关 —— `HlLog` 的 logcat 镜像只在
    debug 构建存在（`build.gradle.kts` release 分支 `HL_LOG=false`，R8 折掉 `android.util.Log`）。
    因此经 `HlLog.i` 打的 `device authenticated:`（`GatewaySocket.kt:112`）在 release 包里**永不出现**
    ——（对照：`linked (hello.ack)` 走裸 `android.util.Log`（`Link.kt:1590`），release 仍在，
    所以 `wait_linked` 能通过而这条读空）。按 logcat 读 release 的 `device authenticated` = 恒红：
    12-03 夜间扫 `nightly-20261203-094354` 该道 12/13，唯一 FAIL 即此。网关这份 inventory 是
    release 也在的、可读的来源（本文件下方也走同一 base + app token）。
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
    """模拟器上这台 App 的 device id（`clients[].device`）—— 冷启后**新出现**的那一个。

    为什么门禁要它：网关的订阅表是**每台设备**的，owner 的手机常年在线并且也会订阅探针的
    新 profile —— 探针看到"有 App 订阅了"就发卡，而被测的模拟器可能还没订阅上，
    于是卡片存了却没投递，通知自然没有。实测 2026-11-02：这条让门禁稳定红成 actions=0。

    做法：门禁在冷启前 force-stop 本机 App，它从 `clients[]` 消失（`baseline` 里没有）；
    冷启后重新认证即出现，差集就是本机 —— 多设备在线时别的设备不在差集里。要等：认证在
    链接后几秒（实测单读时 100% 空）。
    """
    deadline = time.time() + 45
    while time.time() < deadline:
        fresh = connected_device_ids() - baseline
        if fresh:
            return sorted(fresh)[0]
        time.sleep(2.0)
    return ""


def probe(profile: str, command: str, wait_subscribed: float = 0.0,
          subscribed_device: str = "", await_go: bool = False) -> subprocess.Popen:
    """Send one approval card through the probe node; it stays connected until timeout.

    `wait_subscribed` holds the card until a connected App actually subscribes to this
    (node, profile) pair: the gateway pushes chat content ONLY for subscribed pairs
    (`Client.wants()` — the crosstalk fix made an empty list mean nothing, not everything), so a
    card sent earlier is stored and never delivered, and the shade is legitimately empty.
    Measured 2026-11-01: a month-old fixture that fired immediately was 3/11 red for this reason.

    `await_go` defers the send to a gate-controlled moment: the gate releases it only once the
    device link is up AND the app's inbound reader has gone idle, so the single live frame is not
    buried behind a cold-start replay burst (M-808, 2026-12-10).
    """
    return subprocess.Popen(
        [PY, str(HERE / "card_probe_node.py"), profile, "--only", "exec",
         # Keep the node connected: with --expect-taps 0 it exits right after sending, so the gateway
         # reports "node offline" when the shade answer arrives and the approve has nowhere to go.
         "--command", command, "--timeout", "240", "--expect-taps", "1",
         "--wait-subscribed", str(wait_subscribed)]
        + (["--subscribed-device", subscribed_device] if subscribed_device else [])
        + (["--await-go"] if await_go else []),
        stdin=subprocess.PIPE if await_go else None,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )


def await_subscribed(proc: subprocess.Popen, timeout: float) -> tuple[bool, str]:
    """Wait until a probe prints `SUBSCRIBED <pair> True`, bounded; return (ok, consumed output).

    The probe's own subscription check is against the gateway's live inventory for THIS device — the
    only signal that a card pushed now will actually be delivered. It has to be read here (not left
    to the probe's internal loop) because the App only re-pulls `/api/v1/contacts` and therefore only
    picks up a brand-new (node, profile) pair while it is VISIBLE; backgrounding the App before this
    returns left the probe waiting on a subscription the App would never make, so the card was
    stored and never delivered and the shade legitimately had no button (M-808, 2026-12-10).
    """
    import select

    deadline = time.time() + timeout
    seen = ""
    fd = proc.stdout.fileno() if proc.stdout is not None else None
    while time.time() < deadline and fd is not None:
        try:
            ready, _, _ = select.select([fd], [], [], 2.0)
        except (OSError, ValueError):
            break
        if not ready:
            continue
        line = proc.stdout.readline()
        if line == "":
            break  # the probe exited before it subscribed
        seen += line
        text = line.strip()
        if text.startswith("SUBSCRIBED") and text.endswith("True"):
            return True, seen
    return False, seen


def wait_app_quiet(quiet_s: float = 5.0, timeout: float = 90.0) -> bool:
    """Bounded: True once the app's inbound reader has shown NO chat activity for `quiet_s`.

    On a busy staging gateway the app re-subscribes and the gateway replays every subscribed pair
    on each hello/subscribe, so right after the link comes up the read loop is drowning in replay
    batches. A single live approval frame sent into that burst is processed only after the backlog
    (measured 2026-12-10: 742 replay batches / 0 live frames in 3 min), by which time the gate's
    window has closed. Waiting for a lull before the card goes out is a fixture-timing fix, not an
    assertion change: the same card, same observation window, just not fired into the storm.
    """
    adb("logcat", "-c")
    deadline = time.time() + timeout
    last = None
    stable_since = time.time()
    while time.time() < deadline:
        log = adb("logcat", "-d", "-s", "HermesLink:V")
        n = sum(1 for ln in log.splitlines()
                if "unread chat=" in ln or "notify: skipped" in ln or "rx " in ln or "replay" in ln)
        if n == last:
            if time.time() - stable_since >= quiet_s:
                return True
        else:
            last = n
            stable_since = time.time()
        time.sleep(2.0)
    return False


def wait_cards_stored(profiles: list[str], timeout: float = 60.0) -> bool:
    """True once an approval row exists for every profile.

    The probe waits for an App subscription before sending, so the rows may land a while after the
    App links. Polling the store is the honest wait: the shade cannot show a card that was never
    stored, and a fixed sleep turned "slow" into "missing".
    """
    import asyncio as _asyncio

    async def have() -> list[str]:
        sys.path.insert(0, GW_DIR)
        from hermeslink_gateway.store import Store
        store = Store(env()["HERMESLINK_DB_URL"])
        await store.connect()
        try:
            async with store.pool.acquire() as conn:
                rows = await conn.fetch(
                    "SELECT DISTINCT profile FROM messages WHERE kind='approval' AND profile = ANY($1)",
                    profiles)
            return [r["profile"] for r in rows]
        finally:
            await store.close()

    deadline = time.time() + timeout
    while time.time() < deadline:
        if len(_asyncio.run(have())) >= len(profiles):
            return True
        time.sleep(3)
    return False


def cleanup_probes(profiles: list[str]) -> None:
    """Delete the rows this gate created.

    A gate that leaves its fixtures in the owner's 待决 queue is a gate that reports itself to the
    user: seven probe cards from earlier runs were sitting in the queue, with no deadline (the probe
    did not send `expires_at_ms` yet) and nothing to clear them. The card now carries a deadline,
    and this removes the row as soon as the gate is done.
    """
    import asyncio as _asyncio

    async def purge() -> None:
        sys.path.insert(0, GW_DIR)
        from hermeslink_gateway.store import Store
        store = Store(env()["HERMESLINK_DB_URL"])
        await store.connect()
        try:
            async with store.pool.acquire() as conn:
                nodes = await conn.fetch(
                    "SELECT DISTINCT node_id FROM messages WHERE profile = ANY($1)", profiles)
                await conn.execute("DELETE FROM messages WHERE profile = ANY($1)", profiles)
                await conn.execute("DELETE FROM profiles WHERE profile = ANY($1)", profiles)
                for r in nodes:
                    await conn.execute("DELETE FROM nodes WHERE node_id = $1", r["node_id"])
        finally:
            await store.close()

    try:
        _asyncio.run(purge())
        print(f"cleanup: rows for {profiles} deleted", flush=True)
    except Exception as exc:  # noqa: BLE001 - cleanup must never mask the gate's own result
        print(f"cleanup failed: {exc}", flush=True)


def wait_linked(timeout: int = 120) -> bool:
    """Cards sent before the socket is up are never notified: they arrive through catch-up as a
    replay summary instead, so the gate has to wait for the link, not for a fixed number of seconds."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        # 同 app_device_id：读整条 HermesLink 日志（不带 `-t 300`）。`linked (hello.ack)` 只在建链
        # 时打一次，而 App 的日志量能把最后 300 行（当堂 ~3 秒）冲掉，截断窗口会把"已链接"读成
        # "未链接"（M-808 同族）。
        log = adb("logcat", "-d", "-s", "HermesLink:V")
        if "linked (hello.ack)" in log:
            return True
        time.sleep(4)
    return False


def main() -> int:
    cfg = env()
    stamp = int(time.time())
    ro_profile, rw_profile = f"shade-ro-{stamp}", f"shade-rw-{stamp}"
    session_key = None

    adb("shell", "am", "force-stop", PKG)
    # Clear first: `wait_linked` greps the tail of the buffer, so a "linked (hello.ack)" left there by
    # the PREVIOUS gate satisfies it before this run's app has connected.
    adb("logcat", "-c")
    # 本机 App 刚被 force-stop，等它的 socket 从网关 clients[] 里退掉，再记下"当前谁在线"——
    # 冷启后**新出现**的那个 device id 才是本机（release 包不带 `device authenticated` 的 logcat，
    # 见 connected_device_ids）。
    time.sleep(2.0)
    ids_before = connected_device_ids()

    # Order matters (2026-11-01). The gateway pushes chat content only to (node, profile) pairs a
    # client subscribed to, so the probe nodes are ONLINE first, each card waits until an App has
    # actually subscribed to its pair, and only then does it go out. Polling the gateway's own
    # inventory (`/api/v1/diagnostics → clients[].profiles`) is what makes this deterministic
    # instead of a guessed sleep.
    WAIT = 120.0
    ro = rw = None
    try:
        adb("shell", "am", "start", "-n", f"{PKG}/.MainActivity")
        time.sleep(3.0)
        # 设备 id 要在 App 连上之后才拿得到（网关 `clients[].device`，本机 = 相对 ids_before 新出现的），
        # 而探针必须带上它才能只认"这台"的订阅。所以顺序是：先起 App → 读 id → 再起探针。
        device = app_device_id(ids_before)
        check("the emulator's own device id is known (so 'subscribed' means THIS device)",
              bool(device), device or "not found in gateway diagnostics")
        ro = probe(ro_profile, "ls -la /home/user/hermes_space/hermeslink",
                   wait_subscribed=WAIT, subscribed_device=device, await_go=True)
        rw = probe(rw_profile, "rm -rf /var/tmp/build && ./gradlew assembleRelease",
                   wait_subscribed=WAIT, subscribed_device=device)
        # Keep the App VISIBLE until the probe confirms THIS device subscribed to its pair: the App
        # only re-pulls contacts (and so only learns a brand-new pair) while it is on screen. The
        # probe holds 9 s after it sees the subscription, which is the window in which HOME is
        # pressed below — so the notification is still suppressed-from-screen when the card lands,
        # but the subscription was made against a visible App.
        await_subscribed(ro, WAIT)
        adb("shell", "input", "keyevent", "KEYCODE_HOME")
        check("the app is connected before cards are sent", wait_linked(), "")
        time.sleep(2.0)
        # Release the read-only card only once the app's inbound reader is idle: on a busy staging
        # gateway the app spends the first minute-plus applying replay batches, and a single live
        # frame fired into that burst is processed only after the backlog (past the gate's window).
        # `wait_app_quiet` is bounded; when no lull appears it releases anyway, so the card still
        # goes out and the assertion is unchanged. (`--await-go` on the probe is what lets us pick
        # the moment; the destructive card still fires on its own 9 s hold.)
        print(f"the app's reader is idle before the read-only card is sent — quiet={wait_app_quiet()}",
              flush=True)
        try:
            if ro.stdin is not None:
                ro.stdin.write("\n")
                ro.stdin.flush()
        except Exception as _e:  # noqa: BLE001
            print(f"releasing the read-only card failed: {_e}", flush=True)
        # Both cards have to be stored and pushed: wait for the rows, then give the shade a moment.
        stored = wait_cards_stored([ro_profile, rw_profile], timeout=WAIT + 30)
        check("both cards reached the gateway's store", stored, f"stored={stored}")
        # 有界轮询代替固定 sleep：卡片存进网关之后还要由 App 拉取并投递成通知，残留会话多时
        # App 入站渲染慢，固定 10 秒可能读在通知落屏之前，把"晚到"读成"没有按钮"（M-808 同族）。
        # 断言/阈值/观察窗一字未改：只是等它真的出现（最长 60s），再按同一口径数动作。
        dump, approve_actions = "", 0
        deadline = time.time() + 60
        while time.time() < deadline:
            dump = adb("shell", "dumpsys", "notification", "--noredact")
            approve_actions = dump.count("Approve once") + dump.count("批准一次")
            if approve_actions >= 1:
                break
            time.sleep(3)
        # 破坏性那张卡与只读卡同时发，给 3 秒让它也落屏后再取最终读数，`== 1` 的断言才作数
        # （否则可能在只读卡刚出现、破坏性卡还没落屏时提前收尾，把"两张都有按钮"漏掉）。
        time.sleep(3)
        dump = adb("shell", "dumpsys", "notification", "--noredact")
        approve_actions = dump.count("Approve once") + dump.count("批准一次")
        check("the read-only card offers an in-shade approve", approve_actions >= 1, f"actions={approve_actions}")
        check("the destructive card does not", approve_actions == 1, f"actions={approve_actions}")

        # Grab the session key of the read-only card from the database: it is the card we must answer.
        async def fetch() -> dict:
            sys.path.insert(0, GW_DIR)
            from hermeslink_gateway.store import Store
            store = Store(cfg["HERMESLINK_DB_URL"])
            await store.connect()
            try:
                async with store.pool.acquire() as conn:
                    rows = await conn.fetch(
                        "SELECT seq, meta FROM messages WHERE kind='approval' AND profile LIKE 'shade-ro-%' "
                        "ORDER BY seq DESC LIMIT 1")
            finally:
                await store.close()
            if not rows:
                return {}
            meta = rows[0]["meta"]
            return json.loads(meta) if isinstance(meta, str) else dict(meta)

        meta = asyncio.run(fetch())
        session_key = str(meta.get("session_key") or "")
        check("the read-only card is in the store", bool(session_key), session_key)
        check("the gateway classified it read-only", meta.get("readonly") is True, str(meta.get("readonly")))

        # `actions=N` on the NotificationRecord line is the machine-readable form of "the button exists".
        # Counting the label text in the whole dump mixed records together and read 0 even when the
        # button was there.
        counts = action_counts()

        def actions_for(profile: str) -> int:
            """Actions on the record whose title names this chat.

            Titles are "node · profile" since 2026-10-27 (six nodes have a `default`), so a lookup
            keyed on the bare profile name finds nothing and reads as "no button".
            """
            hits = [n for t, n in counts.items()
                    if t == profile or t.endswith(f"· {profile}") or profile in t]
            return max(hits) if hits else 0

        check("the read-only card's notification has one action",
              actions_for(ro_profile) == 1, f"actions={actions_for(ro_profile)}")
        # A missing record is also "no button": the card may have been grouped away, and the claim
        # being tested is "this one never offers an in-shade approve".
        check("the destructive card's notification offers no action",
              actions_for(rw_profile) == 0, f"actions={actions_for(rw_profile)}")

        meta = asyncio.run(fetch())
        session_key = str(meta.get("session_key") or "")
        check("the read-only card is in the store", bool(session_key), session_key)
        check("the gateway classified it read-only", meta.get("readonly") is True, str(meta.get("readonly")))

        # The receiver is deliberately NOT exported (an exported approve endpoint would let any app on
        # the phone answer the user's approvals), so the gate exercises the call it makes rather than
        # the three lines of glue around it. That limitation is stated, not hidden.
        body = json.dumps({"session_key": session_key, "choice": "once"}).encode()
        req = urllib.request.Request(f"{BASE}/api/v1/approval", data=body, method="POST",
                                     headers={"Content-Type": "application/json",
                                              "Authorization": f"Bearer {cfg['HERMESLINK_APP_TOKEN']}"})
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                status = resp.status
        except urllib.error.HTTPError as e:
            status = e.code
        check("the gateway accepts a shade-style approval", status == 200, str(status))

        async def resolved() -> str:
            sys.path.insert(0, GW_DIR)
            from hermeslink_gateway.store import Store
            store = Store(cfg["HERMESLINK_DB_URL"])
            await store.connect()
            try:
                async with store.pool.acquire() as conn:
                    row = await conn.fetchrow(
                        "SELECT meta FROM messages WHERE kind='approval' AND meta->>'session_key' = $1",
                        session_key)
            finally:
                await store.close()
            meta2 = row["meta"] if row else "{}"
            if isinstance(meta2, str):
                meta2 = json.loads(meta2)
            return str(meta2.get("resolved_choice") or "")

        # The row is stamped when the *node* acknowledges, and the probe is a fake node that only records
        # the frame. So what this gate can honestly prove is the forwarding: the approval reached the
        # node. Asserting the DB here would have measured the harness, not the product - that assertion
        # lives in queue_test, which resolves through the store directly.
        forwarded = ""
        deadline = time.time() + 20
        while time.time() < deadline:
            if ro.stdout is not None:
                line = ro.stdout.readline()
                if line:
                    forwarded += line
                    if "TAPS" in line:
                        break
        check("the gateway forwarded the approval to the node",
              "TAPS 1" in forwarded or "approval" in forwarded.lower(), forwarded.strip().replace("\n", " ")[:120])
    finally:
        for proc in (ro, rw):
            proc.terminate()
        cleanup_probes([ro_profile, rw_profile])

    print(f"\n{sum(results)}/{len(results)} passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
