#!/usr/bin/env python3
"""R1 acceptance: the pending badge, the queue page and the server must agree, and a row must route.

Three readings, one fact:
  * `/api/v1/contacts` from the gateway (the per-(node,profile) count the badge is built from),
  * the top-bar chip on the chat list (what the user sees while reading something else),
  * the queue page it opens, whose rows must be tappable through to their source chat.

Why a gate and not a look: "badge says 3, list shows 2" is the failure mode that makes the whole surface
distrustworthy, and it is invisible unless the numbers are compared by machine.

Why the badge is compared against the per-profile count, not `/api/v1/pending.count` (#192): the chip is
`Link.pendingTotal` = sum of each contact's `pending` (Link.kt:223), and a contact's `pending` is the
server's `pending_approvals` column (GatewayApi.kt:492). `/api/v1/pending.count` is the GLOBAL row count:
it also counts a card whose (node, profile) no longer has a `profiles` row — a node cleaned up while its
message stayed behind. A queue the app renders perfectly (3/3) then read as 3 != 6 and the gate went red
for a non-bug. Both numbers come from the SAME server predicate (store.pending_cards vs store.contacts'
`pending_approvals`); the gate must sum the same field the chip sums, not a different one.

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_queue_nav.py
"""

import asyncio
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent          # <repo>/gw/tests
REPO = HERE.parent.parent                        # <repo>
VENV_PY = REPO / ".venv" / "bin" / "python"
# 完整检出只作解释器兜底（同 device_bubble_menu / device_favorites_attachment_send 口径；不写死 /home/<user>）。
SRC_REPO = Path(os.environ.get("HERMESLINK_SRC_REPO") or (Path.home() / "hermes_space" / "hermeslink"))


def _deps_ok(python: str) -> bool:
    """本解释器能否导入这条门禁需要的第三方（种子卡的 aiohttp）？缺即需自举。"""
    try:
        return subprocess.run([python, "-c", "import aiohttp"],
                              capture_output=True, timeout=90).returncode == 0
    except Exception:
        return False


def _bootstrap() -> None:
    """按需 re-exec 到能 `import aiohttp` 的解释器，无论我们是怎么被拉起来的。

    标准设备壳（device_gate_shell.sh）取**被测树**的 `.venv`，缺了回退 `command -v python3`；lane
    工位 / 沙箱没有可用的 `.venv`，回退的系统 python3 缺 aiohttp ⇒ 本体在 `import aiohttp` 处秒崩
    （假产品红，账本落成裸 `fails=1`）。同类/同修：device_bubble_menu（M-810）/
    device_attachment_save（M-809）/ device_chat_dates（M-812）/ device_composer_typing（M-813）/
    device_favorites_attachment_send（M-909）。
    """
    if _deps_ok(sys.executable):
        return
    if os.environ.get("HERMESLINK_QUEUE_NAV_BOOTSTRAPPED") == "1":
        return  # 已经 re-exec 过一次 —— 绝不循环
    me = os.path.abspath(sys.executable)
    for cand in (VENV_PY, SRC_REPO / ".venv" / "bin" / "python"):
        if not cand.exists() or os.path.abspath(str(cand)) == me:
            continue
        if not _deps_ok(str(cand)):
            continue
        env = dict(os.environ, HERMESLINK_QUEUE_NAV_BOOTSTRAPPED="1")
        env.pop("PYTHONPATH", None)  # 继承来的 PYTHONPATH 会把树解析错
        sys.stderr.write(f"device_queue_nav: {sys.executable} lacks aiohttp — "
                         f"re-exec under {cand}\n")
        sys.stderr.flush()
        os.execve(str(cand), [str(cand), "-u", str(Path(__file__).resolve()), *sys.argv[1:]], env)


_bootstrap()

try:
    import aiohttp  # noqa: E402
except Exception as exc:  # noqa: BLE001 — 缺依赖 = 夹具/工具未就绪，不判产品红
    # 标准壳（device_gate_shell.sh）认「带理由的 SKIP（runner 约定 exit 77）」为 skip、不当红：
    # 打 SKIP 行 + exit 77 即绿（**不**打 `fails=`，否则壳会按 rc=77 兜底成 FAIL）。
    print(f"SKIP  device_queue_nav: 缺运行依赖（aiohttp：{exc}）—— 夹具/工具未就绪，"
          "不判产品红（先给被测树接上 .venv）", flush=True)
    sys.exit(77)

import devhost  # noqa: E402
import ui_dump  # noqa: E402
import ui_xml  # noqa: E402

HOST = devhost.HOST  # "" = 本机 adb；远端由 HERMESLINK_DEV_HOST 指定（见 devhost.py）
BASE = os.environ.get("HERMESLINK_GW_BASE", "http://127.0.0.1:9890")
RUN = str(int(time.time()))
# The gate seeds its own card when the queue is empty. Without that, "no pending anywhere" made the
# whole row-routing half untested — which is exactly how the swapped-navigation bug survived a
# green 8/8 (owner: 点击待决列表项跳转有问题).
# Node and profile MUST differ: the bug this gate hunts was (profile, node) passed in the wrong
# order, and with identical names a swap is invisible (it "passed" 9/9 that way once).
#
# Cleanup is scoped by this PREFIX, not by the current run's NODE. A run killed before its own
# cleanup (or one whose `docker exec psql` delete silently failed — its return code was discarded)
# left a `queue-node-*` card behind, and because main() seeds only when `expected == 0`, the NEXT run
# then reused that stale card's node id instead of seeding its own. That is the reuse A-279b measured
# (run4/run5 both `queue-node-1794813898`): the gate never cleaned anything it did not seed this run.
SEED_NODE_PREFIX = "queue-node-"
NODE = f"{SEED_NODE_PREFIX}{RUN}"
PROFILE = f"queue-probe-{RUN}"
results = []


def check(label, ok, detail=""):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def env() -> dict:
    """App token from the gateway env file, else the process environment (devhost.env_value).

    The direct `read_text` on the staging env file died with FileNotFoundError on a run that was
    handed the same variables in the environment but has no readable file, before any assertion.
    """
    return {k: devhost.env_value(k) for k in ("HERMESLINK_APP_TOKEN",)}


def ssh(cmd: str, timeout: int = 120) -> str:
    """设备侧命令；本机还是远端由 devhost 决定。"""
    return devhost.shell(cmd, timeout)


def adb(*args: str, timeout: int = 90) -> str:
    return ssh("export PATH=$HOME/android-sdk/platform-tools:$PATH; adb " + " ".join(args), timeout)


def ui(*args: str, timeout: int = 120) -> str:
    cmd = " ".join(f'"{a}"' if " " in a else a for a in args)
    return ssh(f'export PATH=$HOME/android-sdk/platform-tools:$PATH; cd /tmp && python3 emu_ui.py {cmd}',
               timeout).strip()


def screen() -> str:
    """On-screen text, visual order. Falls back to the multi-strategy reader when emu_ui reads nothing.

    `emu_ui.py dump` has one transport; on the ROM where that is unreadable (ZTE A2023P, story
    A-293) it answered nothing and every `screen()` assertion read blank. Re-read here only when it
    is empty, so the common path (and its y-order) is unchanged.
    """
    text = " | ".join(t for t in ui("dump").splitlines() if t.strip())
    if text:
        return text
    rows = [(n["box"][1], n["box"][0], ui_xml.fold_fullwidth(n["text"]))
            for n in ui_dump.read_nodes() if n["text"]]
    return " | ".join(t for _, _, t in sorted(rows))


def seed_card() -> bool:
    """Register a throwaway node with one approval card (deadline from the node, like real ones)."""
    tok = devhost.node_credential(NODE)
    now_ms = int(time.time() * 1000)

    async def run():
        async with aiohttp.ClientSession() as session:
            async with session.ws_connect(
                BASE.replace("http", "ws") + "/node",
                headers={"Authorization": f"Bearer {tok}"},
            ) as ws:
                await ws.send_str(json.dumps({
                    "op": "hello", "protocol": 1, "node": NODE,
                    "profiles": [PROFILE], "since_seq": 0,
                }))
                await asyncio.sleep(0.4)
                await ws.send_str(json.dumps({
                    "op": "approval", "target": {"profile": PROFILE},
                    "node": NODE, "msg_id": f"queue-nav-{RUN}",
                    "session_key": f"queue-nav-{RUN}",
                    "command": "rm -rf /tmp/queue-nav-probe",
                    "text": "Approval required: queue nav probe",
                    "subkind": "exec",
                    "expires_at_ms": now_ms + 900_000,
                    "actions": [{"label": "Approve once", "choice": "once", "style": "primary"},
                                {"label": "Deny", "choice": "deny", "style": "danger"}],
                }))
                await asyncio.sleep(1.0)

    try:
        asyncio.run(run())
        return True
    except Exception as exc:
        print(f"!! seeding failed: {exc}")
        return False


def _psql(sql: str) -> subprocess.CompletedProcess:
    """One statement against the gateway's own Postgres, named the way that gateway names it.

    `devhost.db_name()` follows `HERMESLINK_GW_BASE` (#7c92617), so this hits the DB behind the
    gateway under test, not production. The return code is handed back rather than discarded: a
    delete that did not take effect must be printable, because "assumed it worked" is exactly how
    the `queue-*` residue survived A-279b's runs.
    """
    return subprocess.run(
        ["docker", "exec", "hermeslink-pg", "psql", "-U", "hermeslink",
         "-d", devhost.db_name(), "-qtA", "-c", sql],
        capture_output=True, text=True, timeout=60,
    )


def drop_seed() -> dict:
    """Delete every fixture this gate created and print `/api/v1/pending` on both sides.

    Scoped by `queue-node-%`, so it clears THIS run's node AND any leftover from an earlier run that
    never reached its own cleanup — a leftover is what makes the next run skip seeding and reuse the
    stale id (A-279c). Reads the server before and after so "cleaned" is a printed reading, not an
    assumption. Returns the after-reading for the caller to assert no residue.
    """
    before = server_pending()
    print(f"-- drop_seed: server_pending before count={before.get('count')} "
          f"by_profile={list(before.get('by_profile', {}))}", flush=True)
    for table in ("messages", "profiles", "nodes", "node_credentials", "audit", "manifest"):
        proc = _psql(f"delete from {table} where node_id like '{SEED_NODE_PREFIX}%'")
        if proc.returncode != 0:
            last = (proc.stderr or "").strip().splitlines()[-1:] or [""]
            print(f"!! drop_seed: delete {table} rc={proc.returncode}: {last[0][:200]}", flush=True)
    after = server_pending()
    print(f"-- drop_seed: server_pending after  count={after.get('count')} "
          f"by_profile={list(after.get('by_profile', {}))}", flush=True)
    return after


def server_pending() -> dict:
    tok = env()["HERMESLINK_APP_TOKEN"]
    req = urllib.request.Request(f"{BASE}/api/v1/pending", headers={"Authorization": f"Bearer {tok}"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read())


def server_contacts() -> list:
    """The chat list the app derives its badge from (`/api/v1/contacts`)."""
    tok = env()["HERMESLINK_APP_TOKEN"]
    req = urllib.request.Request(f"{BASE}/api/v1/contacts", headers={"Authorization": f"Bearer {tok}"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read()).get("contacts", [])


def profile_pending_total() -> int:
    """The chip's own number, summed from the same server field the chip is built from.

    `Link.pendingTotal` sums each contact's `pending`; the app fills that field from
    `pending_approvals` (GatewayApi.kt:492). This is that same per-(node,profile) column — NOT
    `/api/v1/pending.count`, which is global and also counts cards whose profile is gone (#192).
    """
    return sum(int(c.get("pending_approvals", 0) or 0) for c in server_contacts())


def foreground() -> str:
    out = adb("shell", "dumpsys activity activities")
    # This ROM prints `topResumedActivity=ActivityRecord{... pkg/.Act ...}`, not `mResumedActivity`.
    m = re.search(r"(?:topResumed|mResumed)Activity.*?([a-z0-9_.]+)/", out)
    return m.group(1) if m else ""


def wait_for_chip(timeout: int = 180):
    """Poll the chat list until the pending chip appears.

    A cold start dials through the tunnel three times (~35 s here) and the badge is painted only after
    `/api/v1/contacts` lands, so a fixed 7 s read described a list that was still loading. Polling for the
    thing we are about to assert is both faster when it works and honest when it does not.
    """
    deadline = time.time() + timeout
    seen = ""
    while time.time() < deadline:
        seen = screen()
        m = re.search(r"(\d+)\s*(?:项待决|pending)", seen)
        if m:
            return m, seen
        time.sleep(5)
    return None, seen


def wait_until(predicate, timeout: float = 8.0, interval: float = 0.25):
    """Poll `screen()` until `predicate(page)` is truthy; return (value, last_page).

    The queue rows are painted asynchronously after the page opens, from the SAME
    `/api/v1/contacts` the chip waits on. A single read right after the tap therefore described a
    queue that was still loading, and both assertions below went red on a queue that opened fine
    (measured 2026-11-16: 5/7 by hand vs 7/7 through the ledger — same build, same target; #279 had
    already corrected the diagnosis). Wait for the reachable state instead: poll ≤8 s at 0.25 s/step,
    the budget device_pairing step 7 uses. The predicate is the assertion's own; a timeout still
    FAILs and the caller prints `last_page` verbatim — no assertion is loosened, only its timing.
    """
    page = ""
    value = None
    deadline = time.time() + timeout
    while True:
        page = screen()
        value = predicate(page)
        if value or time.time() >= deadline:
            return value, page
        time.sleep(interval)


def ensure_app(attempts: int = 3) -> None:
    """The app must actually be in front before anything is read.

    The first version pressed Back after launching, which landed on the launcher and made every reading
    describe the home screen instead of the app — six false failures in a row.
    """
    for _ in range(attempts):
        adb("shell", "am", "force-stop", "cd.hermes.hermeslink")
        adb("shell", "am", "start", "-n", "cd.hermes.hermeslink/.MainActivity")
        time.sleep(7)
        if foreground().startswith("cd.hermes.hermeslink"):
            return
    raise SystemExit("!! the app is not in the foreground")


def finalize() -> int:
    """Clean up after this run, assert nothing seeded was left, and print the tally.

    The residue assertion is a reading, not a loosening: if the delete did not take effect the gate
    goes red here instead of leaving a card that makes the NEXT run reuse this run's node id.
    """
    residue = drop_seed()
    leftover = [k for k in residue.get("by_profile", {})
                if k.split("/", 1)[0].startswith(SEED_NODE_PREFIX)]
    check("the gate leaves no seeded queue residue", not leftover,
          f"leftover={leftover} server_pending={residue.get('count')}")
    print(f"\n{sum(results)}/{len(results)} passed")
    return 0 if all(results) else 1


def main() -> int:
    # Start clean. A leftover `queue-node-*` from an earlier run that never reached cleanup would make
    # `expected > 0` below, and the gate would then skip seeding and reuse that stale node id instead
    # of seeding its own (A-279c). Purging by prefix first is what guarantees a fresh node each run.
    drop_seed()

    truth = server_pending()
    total = int(truth.get("count", 0))          # global: every card, orphaned profiles included
    expected = profile_pending_total()          # per-profile: exactly what the chip sums (#192)
    if expected == 0:
        # Seed one so the routing half is measured, not skipped. The card carries the node's own
        # deadline (15 min) so the read-time expiry pass cannot race the assertions.
        seeded = seed_card()
        time.sleep(2.0)
        truth = server_pending()
        total = int(truth.get("count", 0))
        expected = profile_pending_total()
        check("the gate could seed a pending card", seeded and expected > 0,
              f"per_profile={expected} global={total} by_profile={truth.get('by_profile')}")
    check("the server reports a queue", expected >= 0,
          f"per_profile={expected} global={total} by_profile={truth.get('by_profile')}")

    ensure_app()
    text = screen()

    m, text = wait_for_chip() if expected > 0 else (re.search(r"(\d+)\s*(?:项待决|pending)", text), text)
    if expected == 0:
        check("no queue means no chip", m is None, f"screen={text[:120]}")
        return finalize()

    check("the chat list shows a pending chip", m is not None,
          f"screen={text[:160]}" if text else f"<blank screen — read: {ui_dump.explain_last()}>")
    shown = int(m.group(1)) if m else -1
    check("the chip equals the server count", shown == expected,
          f"chip={shown} server_per_profile={expected} global={total}")

    # Tap the exact string that was matched: the emulator runs in English, so a hard-coded Chinese
    # label taps nothing and the next readings describe whatever was already on screen.
    chip_text = m.group(0)
    tapped = ui("tap-contains", chip_text)
    check("the chip is tappable", tapped == "tapped", f"target={chip_text!r} result={tapped!r}")
    time.sleep(2.5)
    page = screen()
    check("the queue page opened", ("待决事项" in page) or ("Pending decisions" in page), page[:140])

    # The rows load after the page opens (see wait_until): wait for the reachable state, then assert.
    # The predicate is the assertion's own; a timeout still FAILs with the last reading printed.
    found, page = wait_until(lambda p: "审批" in p or "选择" in p
                             or "approval" in p or "choice" in p)
    check("it lists at least one card", found, page[:160])

    # Tap a row: it must land in that chat. The profile comes from the server payload, not from a
    # regex over the screen - real profiles are names like "default", not fixture-shaped ids.
    # by_profile 的键是 "node/profile"（不是裸 profile）—— 页面只印 profile，
    # 所以按 "/" 切开再匹配，否则永远匹配不上，断言会误判成"行没写来源会话"
    # （实测 2026-11-02：page 上明明有 queue-probe-…，profiles 却是 []）。
    def source_row(p: str):
        """Which by_profile entry the page names — the profile part first, then the full key."""
        for k in truth.get("by_profile", {}):
            if "/" in k and k.split("/", 1)[1] in p:
                return k.split("/", 1)[1]
        for k in truth.get("by_profile", {}):
            if k in p:
                return k
        return None

    target, page = wait_until(source_row)
    if target:
        check("a row names its source chat", True, target)
        ui("tap-contains", target)
        time.sleep(3.5)
        landed = screen()
        # A chat screen alone is not proof: the row used to navigate with (profile, node) swapped,
        # which still landed on *a* chat — an empty one whose header carried the node id as the
        # profile. So the opened chat must name THIS profile in its header, not just exist.
        # (Owner: 点击待决列表项跳转有问题. The old assertion passed 8/8 while that bug was live.)
        opens_chat = ("Message" in landed) or ("Attach image" in landed) or ("Send" in landed)
        names_profile = target in landed
        check("tapping a row opens that chat", opens_chat and names_profile,
              f"target={target!r} opens={opens_chat} names={names_profile} · {landed[:160]}")
    else:
        check("a row names its source chat", False,
              f"by_profile={list(truth.get('by_profile', {}))} page={page[:200]}")

    return finalize()


if __name__ == "__main__":
    sys.exit(main())
