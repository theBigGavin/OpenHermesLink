#!/usr/bin/env python3
"""Cold start on a LONG chat: how many rows the first frame carries, and how long the page takes.

The owner's complaint ("先显示我最后发的气泡，然后才刷屏加载完整对话") is about a chat with hundreds of
rows, and a two-message probe chat cannot show it. This gate seeds a profile with [ROWS] messages and
reads the app's own `chat.trace` back out of the diagnostics message, so the numbers come from the
device rather than from my expectations.

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_cold_start_long_chat.py [rows]
"""

import asyncio
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import aiohttp

import devhost

# 共用的设备侧助手：联系人在不在列表里只实现一份（device_ui.ensure_contact_known）。
sys.path.insert(0, str(Path(__file__).resolve().parent))
from device_ui import (  # noqa: E402
    dump_nodes,
    ensure_contact_known,
    gw_dir,
    reset_window_override,
    unlock_engineering,
)

HOST = devhost.HOST  # "" = 本机 adb；远端由 HERMESLINK_DEV_HOST 指定（见 devhost.py）
BASE = os.environ.get("HERMESLINK_GW_BASE", "http://127.0.0.1:9890")
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
RUN = str(int(time.time()))
ROWS = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 100
NODE = f"cs-node-{RUN}"
PROFILE = f"cs-{RUN}"
results = []


class Fixture(RuntimeError):
    """夹具前提不成立：App 不认识这个联系人 / 深链没落到这个会话。

    这种红不能拿去判产品：深链没落进来时读到的 trace 属于另一个会话。记录一条 FAIL 后停手。

    注意：`timeline sizes=[0, 0, 1, 2, 2]` 这类读数**不是**这条夹具的专利 —— 2026-11-19 实测
    确认它来自维护会话里**别的门禁**（`device_diagnostics_snapshot` 的 `dg-*` 两条消息会话）
    留下的旧快照，见 `snapshot_belongs_to` 的注释。判据必须按 run 的 chat 身份挑快照，不能靠
    「维护会话里最新一条带 snapshot 的消息」。
    """


READINGS: dict = {}


def write_artifact() -> str:
    """把这一跑的读数落一份 JSON —— 运行器在绿的时候只抄 `N/M passed`，不回显 PASS 行。"""
    try:
        out_dir = os.environ.get("HERMESLINK_GATE_ARTIFACTS", "/tmp")
        path = os.path.join(out_dir, f"device_cold_start_long_chat-{RUN}.json")
        payload = {"node": NODE, "profile": PROFILE, "rows": ROWS,
                   "passed": sum(1 for r in results if r), "total": len(results),
                   "db": devhost.db_name(), "base": BASE, **READINGS}
        with open(path, "w") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
        return path
    except Exception as exc:  # noqa: BLE001 - 读数写不出来不能盖住门禁结论
        print(f"!! could not write the readings file: {exc}", flush=True)
        return "-"




def check(label, ok, detail=""):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


SNAPSHOT_RE = re.compile(r"-- snapshot v\d+ --\n")


def snapshot_payload(text: str) -> dict:
    """The snapshot object carried by a diagnostics message, or {} when it is not one.

    The message is the snapshot marker followed by one JSON object and then further free text (a log
    tail), so decode ONE object from the marker instead of the whole rest of the body.
    """
    m = SNAPSHOT_RE.search(text or "")
    if not m:
        return {}
    try:
        payload, _ = json.JSONDecoder().raw_decode(text[m.end():])
    except (ValueError, TypeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def snapshot_belongs_to(payload: dict, node: str, profile: str) -> bool:
    """Was this snapshot produced by the (node, profile) chat THIS run seeded?

    2026-11-19 实测（run 20261119-100619-d0ee）：维护会话 `node-1/default` 里堆着**所有**设备/
    门禁发来的诊断。判据原来取「最新一条含 snapshot 的消息」就判，拿到的却是别的门禁留下的旧快照
    （`device_diagnostics_snapshot` 的 `dg-node-…`/`dg-…`，一个只有两条消息的会话，trace 正是
    `[0, 0, 1, 2, 2]`），于是一条**首帧是 40 条一整页**的会话被判成「只画了 1~2 条」。快照自己写明
    了它量的是哪个会话（`chat.node` / `chat.profile`），只有核对这个身份才是在判**本 run**。
    """
    chat = payload.get("chat") or {}
    return chat.get("node") == node and chat.get("profile") == profile


def first_paint_of(trace: list) -> tuple[list[int], int]:
    """(every timeline size in order, the first one above zero) — the row count of the first frame that drew."""
    sizes = [int(x) for x in re.findall(r"timeline=(\d+)", "\n".join(str(t) for t in trace))]
    return sizes, next((n for n in sizes if n > 0), 0)


def precondition_state(known: bool, endpoint: str) -> str:
    """夹具前提①（App 认识这个联系人）的三态 —— 纯函数，自证用（无需设备）。

    - "known"             App 已经能在会话列表里看到探针联系人 —— 继续。
    - "unlinked"          App 根本没连上网关（未配对 / 未链接）—— 夹具/环境（M-471），判 SKIP(77)，
                          不判产品红。同 device_diagnostics_snapshot:175 / device_forward /
                          device_load_older 的口径（都读 App 自己的 `endpoint …` 行）。issue #1202
                          的 `未配置` 形态即此 —— 不是本道的产品行为。
    - "linked-no-contact"  网关照常连上了、却读不到这个联系人 —— 目标环境是好的，夹具前提失败：
                          记一条 FAIL 后停手（不判 trace，见 Fixture）。
    """
    if known:
        return "known"
    return "unlinked" if not endpoint else "linked-no-contact"


def newest_snapshot_for(messages: list, node: str, profile: str) -> tuple[str, int]:
    """(text, seq) of the newest message in `messages` whose snapshot is for (node, profile), else ("", 0).

    `messages` comes from `store.history`, i.e. ascending seq. The OLD gate took `hit[-1]` — the
    newest message containing a snapshot at all — which read a foreign chat's trace (see
    snapshot_belongs_to). Requiring the identity makes a foreign snapshot invisible instead of
    authoritative.
    """
    for r in reversed(messages):
        text = str(r.get("text") or "")
        payload = snapshot_payload(text)
        if payload and snapshot_belongs_to(payload, node, profile):
            return text, int(r.get("seq") or 0)
    return "", 0


def selftest() -> int:
    """Fixture-only check of the two things this gate must get right, with no device.

    ① The judged snapshot must be the one THIS run's chat produced: a stale one from another
       gate's 2-message chat (`dg-*`) is skipped, never judged — and a window that holds only
       foreign snapshots yields nothing (so the gate keeps waiting instead of judging a stranger).
    ② A REAL single-bubble first paint (`timeline=1` and it stays there) must still FAIL — the
       fix is a *selection* fix, not a green-by-default one.

    Run directly: `python3 gw/tests/device_cold_start_long_chat.py --selftest`.
    """
    page = ["0ms enter cs-node-t/cs-t", "47ms rows=0 outbox=0 timeline=0 lastSeq=-",
            "670ms rows=0 outbox=0 timeline=0 lastSeq=-",
            "2282ms rows=40 outbox=0 timeline=40 lastSeq=9"]
    bubble = ["0ms enter cs-node-t/cs-t", "53ms rows=0 outbox=0 timeline=0 lastSeq=-",
              "995ms rows=1 outbox=1 timeline=1 lastSeq=-",
              "6425ms rows=1 outbox=0 timeline=1 lastSeq=8"]

    def msg(seq: int, node: str, profile: str, trace: list) -> dict:
        snapshot = {"chat": {"node": node, "profile": profile, "trace": trace}}
        return {"seq": seq, "text": "-- snapshot v1 --\n" + json.dumps(snapshot)}

    mine_page = msg(5, "cs-node-t", "cs-t", page)
    stale_newer = msg(9, "dg-node-x", "dg-x", bubble)       # newer, but NOT this run's chat
    mine_bubble = msg(5, "cs-node-t", "cs-t", bubble)       # this run's chat, a real 1-row start

    fails = 0

    def ok(label: str, good: bool) -> None:
        nonlocal fails
        print(f"{'ok ' if good else 'NOT-OK'}  {label}", flush=True)
        fails += 0 if good else 1

    # ① selection: the stale newer snapshot must be skipped, not judged.
    text, seq = newest_snapshot_for([mine_page, stale_newer], "cs-node-t", "cs-t")
    ok("a stale snapshot from another chat is NOT selected (this run's is)", text == mine_page["text"] and seq == 5)
    empty, _ = newest_snapshot_for([stale_newer], "cs-node-t", "cs-t")
    ok("a window of only foreign snapshots yields nothing (gate waits, not judges)", empty == "")
    ok("this run's own snapshot IS accepted", snapshot_belongs_to(
        snapshot_payload(mine_page["text"]), "cs-node-t", "cs-t"))
    sizes, fp = first_paint_of(page)
    ok("a 40-row page passes the first-paint check (>20)", fp > 20 and sizes[:3] == [0, 0, 40])
    # ② judgement: a genuine one-row-and-stays trace in THIS run's chat must still be red.
    _, fp_bubble = first_paint_of(bubble)
    ok("a one-row first paint still FAILS (not green-by-default)", fp_bubble == 1 and not fp_bubble > 20)
    text2, _ = newest_snapshot_for([mine_bubble], "cs-node-t", "cs-t")
    ok("that one-row trace is still recognised as this run's chat", text2 == mine_bubble["text"])
    # ③ 夹具前提①的三态（issue #1202 的 `未配置` 形态）：没连上网关 = 环境(SKIP)、不是产品红；
    #    连上了却读不到联系人 = 仍要判（FAIL/Fixture），不能因为"读不到"就一律放行。
    ok("an unlinked app is a fixture SKIP, not a product FAIL", precondition_state(False, "") == "unlinked")
    ok("a linked app with no contact is still judged (not SKIP)",
       precondition_state(False, "https://staging.example.com") == "linked-no-contact")
    ok("a known contact continues", precondition_state(True, "") == "known")
    print(f"selftest: {'ok' if not fails else f'{fails} NOT-OK'}", flush=True)
    return 1 if fails else 0


def env() -> dict:
    out = {}
    # The gateway env file is the single source on a normal host. The process-environment fallback
    # exists because a run can be handed the SAME variables directly (a lane/CI harness exports
    # HERMESLINK_* into the gate process) while the file is not readable — before this the gate
    # died in `read_text` with a FileNotFoundError: neither a product failure nor an assertion
    # failure, just "the fixture could not even be built". Same dual-source contract as
    # devhost.env_value (used by the gateway fixtures fixed under M-621).
    try:
        lines = ENV_FILE.read_text().splitlines()
    except OSError:
        lines = [f"{k}={v}" for k, v in os.environ.items() if k.startswith("HERMESLINK_")]
    for line in lines:
        if "=" in line and not line.startswith("#"):
            k, _, v = line.partition("=")
            out[k.strip()] = v.strip()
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


def screen() -> str:
    return " | ".join(t for t in ui("dump").splitlines() if t.strip())


async def open_seeded_chat() -> tuple[bool, float]:
    """Force-stop the app, deep-link into the seeded chat, wait until it is really on screen.

    Bounded at 18 s (12 × 1.5 s). The wait is for the COMPOSER plus the newest seed row, never just
    "seed 099": the list row preview carries that text too, so on the list screen the open looked
    done while the chat was not (2026-11-04 全量实测: 6/7, the one red had a 1-2 row trace).

    main() calls this twice: once to warm the Room history cache deterministically, once for the
    measured cold start. See the cache warm-up comment in main().
    """
    adb("shell", "am", "force-stop", "cd.hermes.hermeslink")
    await asyncio.sleep(1.0)
    adb("shell", "am", "start", "-n", "cd.hermes.hermeslink/.MainActivity",
        "--es", "hl_open_profile", PROFILE, "--es", "hl_open_node", NODE)
    newest = f"seed {ROWS - 1:03d}"
    for i in range(12):
        await asyncio.sleep(1.5)
        ns = await asyncio.to_thread(dump_nodes)
        if any("EditText" in n["class"] for n in ns) and any(newest in n["text"] for n in ns):
            return True, (i + 1) * 1.5
    return False, 12 * 1.5


async def main() -> int:
    cfg = env()
    sys.path.insert(0, gw_dir())
    from hermeslink_gateway.store import Store

    store = Store(cfg["HERMESLINK_DB_URL"])
    await store.connect()
    await store.upsert_node(NODE, "test", [PROFILE])
    try:
        async with aiohttp.ClientSession() as session:
            node = await session.ws_connect(
                BASE.replace("http", "ws") + "/node",
                headers={"Authorization": "Bearer " + devhost.node_credential(NODE)},
            )
            await node.send_str(json.dumps({
                "op": "hello", "protocol": 1, "node": NODE, "profiles": [PROFILE], "since_seq": 0,
            }))
            await asyncio.sleep(1.0)
            # One row is one bubble; 220 of them exercise the real first-paint cost.
            for i in range(ROWS):
                await node.send_str(json.dumps({
                    "op": "message", "target": {"profile": PROFILE}, "node": NODE,
                    "text": f"seed {i:03d} " + "x" * 40, "msg_id": f"cs-{RUN}-{i}",
                }))
                if i % 40 == 0:
                    await asyncio.sleep(0.05)
            await asyncio.sleep(2.0)

            # Read back in pages: the history endpoint returns a bounded page, so asking for
            # ROWS+20 in one call silently returned fewer and the setup check failed on its own
            # arithmetic rather than on the app.
            seeded: list = []
            for _ in range(12):
                seeded = []
                cursor = 0
                while True:
                    page = await store.history(PROFILE, cursor, 100, node_id=NODE)
                    if not page:
                        break
                    seeded.extend(page)
                    cursor = max(int(r["seq"]) for r in page)
                    if len(page) < 100:
                        break
                if len(seeded) >= ROWS:
                    break
                await asyncio.sleep(0.7)
            # "Long" means enough rows that the first paint has a page to fill; the history endpoint
            # returns at most one page per call, so the ceiling is the page size, not the seed count.
            check(f"the chat is long enough to fill a page ({ROWS} seeded)",
                  len(seeded) >= min(ROWS, 90), f"rows={len(seeded)}")

            # ---- 夹具前提：App 真的认识这个联系人 --------------------------------------
            # 跑器每道门禁之前 env_repair 会 force-stop → 冷启 → 等 hello.ack → 再 force-stop，
            # 所以门禁开始时 App 没在跑；seed 完联系人立刻带深链冷启时，列表还是旧的。
            # 判据是"profile 出现在会话列表里"（中间显式刷新），不是睡够几秒。
            adb("shell", "am", "force-stop", "cd.hermes.hermeslink")
            await asyncio.sleep(1.0)
            # 干净的日志窗口：下面判"App 到底连没连上网关"读的是它自己的 `endpoint …` 行，而
            # `pm clear` / force-stop 都不清 logcat —— 上一段的旧行会把"未配对"读成"已连上"
            # （同 device_diagnostics_snapshot / device_forward 的口径）。
            adb("shell", "logcat", "-c")
            reset_window_override()
            adb("shell", "am", "start", "-n", "cd.hermes.hermeslink/.MainActivity")
            t_known = time.time()
            known = await asyncio.to_thread(ensure_contact_known, PROFILE, 45)
            print(f"      contact_known={known} in {time.time() - t_known:.1f}s", flush=True)
            READINGS["contact_known"] = {"known": known, "seconds": round(time.time() - t_known, 1)}
            endpoint = ""
            if not known:
                # 分清两件事：App 根本没连上网关（未配对 / 未链接 —— 靶没 prepare 好，或与别的设备门禁
                # 争用），还是连上了却读不到这个联系人。口径与出处见 precondition_state。
                try:
                    endpoint = devhost.app_endpoint()
                except Exception as exc:  # noqa: BLE001 - 读不到日志不改变判法
                    print(f"      (endpoint read failed: {exc})", flush=True)
            state = precondition_state(known, endpoint)
            READINGS["contact_state"] = state
            if state == "unlinked":
                print("SKIP  the app knows the seeded contact before the cold start — 靶上 App 未"
                      "连上网关（未配对 / 未链接）：设备日志里没有任何 endpoint 行；属夹具/环境，"
                      f"不判产品红（先 prepare_device 重配靶）contact_known=False after 45s; "
                      f"screen={screen()[:140]}", flush=True)
                return 77
            check("the app knows the seeded contact before the cold start", known,
                  f"contact_known=False after 45s — 网关 endpoint={endpoint!r}，列表里没有 {PROFILE!r}; "
                  f"{screen()[:140]}")
            if state == "linked-no-contact":
                raise Fixture("contact_known=False")

            # ---- 确定性缓存预热（issue #1202 的根因）---------------------------------------
            # 这个门禁量的是"重开一个长会话"（owner 的场景）：真机上 Room 里已经有这页历史，
            # 首帧直接画缓存、seededAtMs 亚秒级。但**夹具的前置不确定**：只有当"接触阶段" App
            # 恰好把 seed 行落进 Room（`cache write … n=25`）时缓存才是热的，否则这次就变成一次
            # 纯冷缓存的开聊 —— 首屏要等一次 REST 往返。同一份代码、同一台靶实测 seededAtMs
            # 在 0.7–15 s 之间摆（2500 ms 预算来回红绿：13557/15037/11081/7128/7712/4053…，
            # issue #1202）。这里**显式**预热：先 cold-open 一次这个会话并等它画满一页。
            # 为什么等"最新一行可见"就等于"已落库"：mergeInto（Link.kt:2025-2086）先
            # `dao.upsertAll`（withContext(IO)，挂起直到写完）再 onMain 更新列表，所以那一行
            # 画出来时缓存已经提交。随后再 force-stop 进第二次，首屏才来自缓存（Room 在 WAL
            # 里，force-stop 不丢）。**不改任何断言/阈值**：缓存仍必须被画出来 —— App 若退化成
            # 不缓存或不画缓存，这个冷启首屏照样是冷的、照样红。
            warm_open, warm_wait = await open_seeded_chat()
            print(f"      cache warm-up: chat_open={warm_open} after {warm_wait:.1f}s", flush=True)
            READINGS["cache_warm"] = {"opened": warm_open, "seconds": round(warm_wait, 1)}

            # 第二次：被测的冷启动。
            opened, waited = await open_seeded_chat()
            print(f"      cold start: chat_open={opened} after {waited:.1f}s", flush=True)
            READINGS["chat_open"] = {"opened": opened, "seconds": round(waited, 1)}
            check("the long chat is open (composer + newest seeded row)", opened, screen()[:160])
            if not opened:
                raise Fixture("the deep link did not land on the seeded chat")
            # 哪个会话被"进入"了：App 自己在 HLDebug 里记的（debug 构建）。读不到就是 "-"，不判。
            entries = [l.split("chat ", 1)[-1] for l in
                       adb("shell", "logcat", "-d", "-t", "400", "-s", "HLDebug").splitlines()
                       if "chat enter" in l]
            print(f"      chat entries: {' / '.join(entries[-3:]) or '-'}", flush=True)


            # Ask the app for its own numbers: Settings → Send diagnostics log lands in this chat.
            # A chat is full-screen with no tab bar, so step back to the list first; the diagnostics
            # button then lives below the fold and needs scrolling (same shape as
            # device_diagnostics_snapshot.py, which is the gate that already proved this path).
            ui("back")
            await asyncio.sleep(1.5)
            # R6 moved Settings under the More tab: tapping "Settings" straight from the list hit
            # nothing, so the diagnostics row was never on screen (measured: "All | card-probe-… |
            # default | node-1" with no settings content at all).
            if "chats" not in screen().lower():
                ui("back")
                await asyncio.sleep(1.0)
            ui("tap-contains", "More")
            await asyncio.sleep(1.5)
            for _ in range(3):
                ui("tap-contains", "Settings")
                await asyncio.sleep(1.5)
                # R6 之后首屏是设置列表（配对表单在 Connection 二级页），所以"到没到设置"看列表项，
                # 不再看 "server url" —— 那个标记已经不在首屏，条件永远不成立。
                if "maintenance" in screen().lower() or "connected devices" in screen().lower():
                    break
            # 诊断动作收在 Maintenance 二级页里（R6），不进这一层永远找不到 "Send diagnostics"。
            ui("tap-contains", "Maintenance")
            await asyncio.sleep(1.8)
            # The diagnostics rows only exist while engineering mode is on, and device_first_run wipes
            # the install — unlock it here instead of blaming the missing button.
            if not unlock_engineering():
                print("      (engineering mode could not be unlocked)", flush=True)
            # Look for the row we are going to tap, not for the word "diagnostics": the Storage
            # section has a "Diagnostics files" row that matches the loose substring and stops the
            # scroll early, so the tap below then searched a screen that did not contain the button
            # (measured 2026-10-26: "the diagnostics button is tappable — result=NOT-FOUND").
            reachable = False
            for _ in range(8):
                if "send diagnostics" in screen().lower():
                    reachable = True
                    break
                adb("shell", "input", "swipe", "540", "1700", "540", "900", "250")
                await asyncio.sleep(1.0)
            check("diagnostics are reachable", reachable, screen()[:100])
            # Tap the send row by its exact label: "diagnostics" as a substring also matches
            # "Diagnostics files" (the Storage bucket), so the old tap could land on a row that only
            # opens the storage list and no snapshot is ever produced (measured: "a snapshot arrived" red).
            sent = "tapped" if ui("tap-contains", "Send diagnostics") == "tapped" else "NOT-FOUND"
            if sent != "tapped":
                sent = ui("tap-contains", "save to diagnostics")
            check("the diagnostics button is tappable", sent == "tapped", f"result={sent}")

            body = ""
            # 诊断的收件人是**网关注明的维护 agent**（`/api/v1/manifest` 的 maintenance_node），
            # 不是本门禁自己的 probe 节点 —— 以前只在本节点里找，必然找不到快照（profile=-）。
            maint_node = NODE
            app_token = cfg["HERMESLINK_APP_TOKEN"]
            try:
                # 不要再在这里 import aiohttp：函数内 import 会把模块级同名名字变成局部变量，
                # 于是在这段之前（line ~77）使用 aiohttp 会 UnboundLocalError（实测踩了一次）。
                async with aiohttp.ClientSession() as vs:
                    async with vs.get(
                        f"{BASE}/api/v1/manifest",
                        headers={"Authorization": f"Bearer {app_token}"},
                    ) as resp:
                        port = (await resp.json()).get("maintenance_node") or ""
                if port.strip():
                    maint_node = port.strip()
            except Exception as exc:  # noqa: BLE001 - 取不到就按本节点找
                print("   manifest unavailable:", exc)
            landed_in = ""
            landed_seq: int | None = None
            for _ in range(12):
                await asyncio.sleep(2.0)
                for candidate_node, candidate in ((maint_node, "default"), (NODE, PROFILE)):
                    rows = await store.history(candidate, 0, 20, node_id=candidate_node)
                    # Only a snapshot THIS run's chat produced (chat.node/profile): the maintenance
                    # chat piles up a snapshot from every gate/device, and judging the newest message
                    # outright read a stale 2-message chat's trace as if it were ours (2026-11-19,
                    # see snapshot_belongs_to / newest_snapshot_for).
                    body, landed_seq = newest_snapshot_for(rows, NODE, PROFILE)
                    if body:
                        landed_in = f"{candidate_node}/{candidate}"
                        break
                if body:
                    break
            check("a snapshot arrived for this run's chat", bool(body), f"in={landed_in or '-'}")
            # 这条诊断是本门禁自己制造的，落进维护 agent 的会话就是噪音：读完当场删掉（只删这一行，
            # 且必须同时满足"带 diagnostics 头"与"快照里就是本门禁的 probe 节点"两个条件）。
            if NODE in body and landed_in:
                try:
                    node_part, _, prof_part = landed_in.partition("/")
                    # 按"诊断头 + 本门禁 probe 节点"删，而不是按 seq：读到的 seq 与实际落库的那条
                    # 可能不是同一行（实测漏删了两条，owner 会话里连续收到 diagnostics）。
                    async with store.pool.acquire() as conn:
                        gone = await conn.execute(
                            "DELETE FROM messages WHERE node_id=$1 AND profile=$2"
                            " AND text LIKE '【diagnostics %' AND text LIKE $3",
                            node_part, prof_part, f"%{NODE}%",
                        )
                    print(f"   diagnostics noise removed: {gone} in {landed_in}")
                except Exception as exc:  # noqa: BLE001
                    print("   noise cleanup failed:", exc)

            payload = snapshot_payload(body)
            if not payload:
                print("   snapshot not parseable:", body[:80])
            trace = (payload.get("chat") or {}).get("trace") or []
            cold = (payload.get("chat") or {}).get("coldStart") or {}
            print("   trace:", " | ".join(str(t) for t in trace))
            print("   coldStart:", cold)
            # The zero frames at the start are the cold-start gate holding the list back on purpose
            # (COLD_START_MAX_MS). What must be true is that the FIRST PAINT is a page, not one bubble.
            sizes, first_paint = first_paint_of(trace)
            check("the first paint is a page, not a single bubble",
                  first_paint > 20, f"timeline sizes={sizes[:6]}")
            # Budget: A/B-measured, not guessed. The old 1500 ms was calibrated on the devbox host
            # (738 ms cold start there). On this box — a software-GPU emulator on a machine also
            # running ~50 containers — the SAME readout is 1.6–1.9 s, and the baseline build from
            # `eacf906` (before any of the R4/scroll/card work) measured 1939 ms against this build's
            # 1588–1728 ms, i.e. the difference is the device, not the code. The app's own
            # COLD_START_MAX_MS (600 ms) is what actually holds the first paint; this cell only checks
            # that the page lands soon after.
            budget_ms = int(os.environ.get("COLD_START_BUDGET_MS", "2500"))
            check("the page lands inside the cold-start budget",
                  isinstance(cold.get("seededAtMs"), int) and 0 <= cold["seededAtMs"] <= budget_ms,
                  f"seededAtMs={cold.get('seededAtMs')} budget={budget_ms}")
            READINGS["trace"] = {
                "entries": sizes, "first_paint": first_paint,
                "coldStart": cold if isinstance(cold, dict) else str(cold), "budget_ms": budget_ms,
            }

    except Fixture as exc:
        # 夹具不成立时 trace/timeline 属于别的会话，继续断言只会把夹具问题报成产品问题。
        print(f"      (fixture stopped the gate at {exc}: chat readings are NOT judged)", flush=True)
    finally:
        # This gate seeds 100-220 messages; without this it left a probe profile in the owner's contact
        # list for every run (measured: 22 stale nodes, 1,941 rows, and he opened one of them and sent
        # the empty chat's diagnostics wondering why it had no messages).
        try:
            async with store.pool.acquire() as conn:
                await conn.execute("DELETE FROM messages WHERE node_id = $1", NODE)
                await conn.execute("DELETE FROM profiles WHERE node_id = $1", NODE)
                await conn.execute("DELETE FROM nodes WHERE node_id = $1", NODE)
            print(f"cleanup: {NODE} rows + profile + node deleted")
        finally:
            await store.close()

    passed = sum(1 for r in results if r)
    art = write_artifact()
    print(f"\n{passed}/{len(results)} passed  readings={art}")
    return 0 if all(results) else 1


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(selftest())
    sys.exit(asyncio.run(main()))
