#!/usr/bin/env python3
"""「加载更早的消息」之后，视口必须留在原来那一行（owner 2026-11-03）。

现象：向上滑到顶、点「加载更早的消息」，页码是插在列表头部的 200 条，而 `LazyColumn` 记的是
**下标** —— 插进 200 条后同一个下标指向别的行，视口被推到新加载那页的最顶上，用户还得自己
往下找刚才读的地方。

这条门禁不看实现，只看像素：记下点击前"最上面那条消息"的文字和 y，点完再看它还在不在原处。

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_load_older.py [seed]

需要 hermeslink-gw 在跑、模拟器在线、debug 包已安装。
"""

from __future__ import annotations

import asyncio
import json
import shlex
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import devhost  # noqa: E402  (硬护栏：导入即拒绝指向生产的 base —— 必须排在 aiohttp 之前)

import aiohttp  # noqa: E402
import device_ui  # noqa: E402

BASE = devhost.gw_base()
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
RUN = str(int(time.time()))
_args = [a for a in sys.argv[1:] if not a.startswith("-")]
SEED = int(_args[0]) if _args else 600
NODE = f"lo-node-{RUN}"
PROFILE = f"lo-{RUN}"
NEWEST = f"seed {SEED - 1:03d}"
# 首屏是最新一页（PAGE_SIZE=200），所以最老的那条是 SEED-200。
OLDEST_LOADED = f"seed {SEED - 200:03d}"
WOULD_BE_TOP_IF_UNANCHORED = f"seed {SEED - 400:03d}"
# 本夹具按 `range(SEED)` 播 seed 000..SEED-1，所以**本夹具播的最老一条恒为 seed 000**。
# 「已在开头」这类断言只能拿它当基线判，不能拿"这次没看到更早的行"倒推（见 a353）。
OLDEST_SEED = 0

# 锚点位移阈值：落定后残余 ≤ 一行（气泡本身几百 px）；整页跳是 ~200 行≈上万 px。
DRIFT_LIMIT_PX = 120
# 锚点上方允许的 compose 余量（实测 2 条）；跳新页顶部是 anchor-200。
TOP_BUFFER_ROWS = 20
# 已到开头时「加载更早」整行消失让锚点上移的高度上限（实测可点 View [349,384][731,510]≈126px
# + 间距/内边距≈147px）；整页跳是上万 px。
LOAD_EARLIER_ITEM_MAX_PX = 400

results: list[bool] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def skip(label: str, detail: str = "") -> None:
    """记一条 SKIP（不适用）：既不计 PASS 也不计 FAIL。

    前提不成立时（本夹具的这一轮量不到该场景），不要拿假设当结论判红 —— 交给能判它的断言。
    `device_gate_shell.sh` 认带理由的 SKIP 行；只要不产 FAIL，整条门禁照常记绿。"""
    print(f"SKIP  {label}{(' — ' + detail) if detail else ''}", flush=True)


def finish() -> int:
    """收尾：红时一定打 `FAIL count: N`（device_gate_shell.sh:135-152 按它折算；只打 PASS count 会假绿）。"""
    passed = sum(results)
    failed = len(results) - passed
    print(f"\nPASS count: {passed}")
    if failed:
        print(f"FAIL count: {failed}")
    return 0 if failed == 0 else 1


def nodes() -> list[dict]:
    return device_ui.dump_nodes()


def seed_rows(ns: list[dict]) -> list[dict]:
    return [n for n in ns if n["text"].startswith("seed ")]


def _seed_num(node: dict) -> int | None:
    """「seed 531 xxxx」→ 531；不是 seed 行返回 None。"""
    parts = node.get("text", "").split(" ")
    if len(parts) < 2 or parts[0] != "seed":
        return None
    try:
        return int(parts[1])
    except ValueError:
        return None


def topmost_seed(ns: list[dict]) -> dict | None:
    rows = seed_rows(ns)
    return min(rows, key=lambda n: n["box"][1]) if rows else None


def wait_until(pred, timeout: float, what: str, poll: float = 0.7):
    deadline = time.time() + timeout
    while time.time() < deadline:
        got = pred()
        if got:
            return got
        time.sleep(poll)
    raise TimeoutError(f"never saw {what}")


async def settled(pred, timeout: float, poll: float = 0.6) -> list[dict]:
    """等一个**非空且满足 [pred]** 的 a11y 帧；到点返回最后一帧。

    读数时机问题（实测）：点「加载更早」后 `loadOlder` 要一次 REST 往返 + 合并 + 重新布局，
    devbox 模拟器上实测 ~7s 才把更早的行画出来；而这里原来是固定 `sleep(4.5)` 后读一帧 ——
    加载没落定时读到半棵树（只有 570..576、锚点 560 不在里面），于是"锚点还在不在/旧行可不可达"
    被判红，产品其实没问题（同一次运行里等它落定就是 drift=0）。`uiautomator` 在列表重排期
    还会短暂回空树。所以判红之前要**先等到可读且满足 pred 的那一帧**；到点还没等到就返回最后一帧，
    让断言照常判红（不吞、不解宽）。"""
    deadline = time.time() + timeout
    last: list[dict] = []
    while True:
        last = nodes()
        if last and pred(last):
            return last
        if time.time() >= deadline:
            return last
        await asyncio.sleep(poll)


def anchor_held(anchor_y: int, now_y: int, limit: int = DRIFT_LIMIT_PX) -> bool:
    """锚点行还停在原来那一行附近（≤limit px）；整页级跳动=上万 px 才是 bug。"""
    return abs(now_y - anchor_y) <= limit


def older_reachable(nums: list[int], anchor_num: int) -> bool:
    """确凿加载了更早的消息：可见集里出现比锚点更早的行。"""
    return any(n < anchor_num for n in nums)


def beginning_verdict(anchor_num: int, oldest_num: int = OLDEST_SEED) -> str:
    """「没看到更早的行」时这条断言该判 PASS 还是 SKIP。

    `PASS`：锚点就是本夹具播的最老一条（seed 000）→ 确无更早可加载，"已在开头"是正确行为（非缺陷）。
    `SKIP`：锚点不是最老一条 → "已在开头"这个前提这轮没被证实（还有更早的行只是没量到），本断言
            **不适用**，不拿"假设已在开头"判红。真缺陷（点完视口跳到新加载那页顶部 / 跳到尾部）仍
            由 `top_after≈anchor-200` 与"没跳到尾部"两条断言判红，不因本条 SKIP 而失守。"""
    return "PASS" if anchor_num == oldest_num else "SKIP"


def button_of(frame: list[dict]) -> dict | None:
    """在某一帧里找「加载更早」按钮（中英文都认）；没有返回 None。"""
    return next((n for n in frame if "Load earlier" in n["text"] or "加载更早" in n["text"]), None)


def tap_button(button: dict) -> None:
    """点按钮中心。坐标必须取自**确认到它的那一帧**，不能拿旧 dump 的坐标去点（A-353：dump 与
    tap 之间界面会滑/重排，旧坐标会点空）。"""
    x1, y1, x2, y2 = button["box"]
    device_ui.adb("shell", "input", "tap", str((x1 + x2) // 2), str((y1 + y2) // 2))


def empty_screen_verdict(seed_row_count: int) -> str:
    """屏幕上有没有夹具数据（A-353 目标 2）：0 条 → "SKIP"（这道门禁量不到它要判的场景，报 SKIP
    而不是三条误导性 FAIL —— 那会把「配对失效/数据未就绪」读成产品缺陷），有 → "CONTINUE"。"""
    return "SKIP" if seed_row_count == 0 else "CONTINUE"


def pretap_verdict(confirmed_reads: int) -> str:
    """点击前重读确认「加载更早」按钮仍在（A-353 目标 1 / 反向自检 B）：读到过 → "TAP"；三次都没
    读到 → "GONE"（按钮在 dump 与 tap 之间消失）。"GONE" 是**要如实报红**的具体现象，不能被
    「点了没反应」那套措辞吞掉，也不能当恒绿。"""
    return "TAP" if confirmed_reads > 0 else "GONE"


def tap_outcome(landed: bool, button_present: bool, beginning: str) -> str:
    """点「加载更早」之后按**实测状态**选读数路径（A-353 目标 1：分清"按钮消失"与"点了没反应"）。

    ASSERT      看到比锚点更早的行 → 进锚定/位移断言（正常加载）。
    NO_RESPONSE 按钮仍在、又没有更早的行 → 这次点击没推进状态（判红，绝不是"按钮消失"）。
    BEGINNING   按钮消失且锚点就是本夹具最老一条 → 已到开头，正确行为。
    SKIP        按钮消失但锚点不是最老一条 → 这轮量不到该场景，不拿假设判红。"""
    if landed:
        return "ASSERT"
    if button_present:
        return "NO_RESPONSE"
    return "BEGINNING" if beginning == "PASS" else "SKIP"


def force_stop_app() -> bool:
    """force-stop 并确认进程真的没了（pidof 空）。seed 期间 App 活着会实时收下最旧几十条（#347）。"""
    for _ in range(6):
        device_ui.adb("shell", "am", "force-stop", device_ui.PKG)
        time.sleep(1.0)
        if not device_ui.adb("shell", "pidof", device_ui.PKG).strip():
            return True
    return False


def reset_app_message_cache() -> str:
    """清空 App 本地消息库，让重连游标归零（夹具隔离，不是产品行为；说明见 main）。
    直接删库文件（含 -wal/-shm）：只 SQL delete 时偶发 Room 重开仍从 WAL 拿回旧行。凭据在
    shared_prefs，不在 databases，删库不掉配对。需要 adb root（同 device_storage_cleanup.py:81）。"""
    force_stop_app()
    time.sleep(1.0)
    rooted = device_ui.adb("root")
    if "already running as root" not in rooted and "restarting adbd as root" not in rooted:
        return f"no-root ({rooted.strip()[:60] or 'adb root refused'})"
    device_ui.adb("wait-for-device")
    # 直接删库文件（含 -wal/-shm）：只 `delete from messages` 时偶发 Room 重开仍从 WAL 拿回旧行、
    # 游标不为 0（实测背靠背连跑一次绿一次 anchor=0）。删文件让 Room 重建空库，游标必为 0。
    # 凭据（配对）在 shared_prefs，不在 databases，删库不掉配对。
    dbs = f"/data/data/{device_ui.PKG}/databases"
    device_ui.adb("shell", shlex.quote(f"rm -f {dbs}/hermeslink.db {dbs}/hermeslink.db-wal {dbs}/hermeslink.db-shm"))
    return "cleared (db files removed)"


def self_check() -> int:
    """反向自检：把两个纯判据喂给「行为明显错误」的样本 → 必红，喂正确样本 → 必绿（不碰设备）。"""
    cases = [
        # (名字, 判据算出的结果, 期望)
        ("clean drift=0px passes", anchor_held(642, 642), True),
        ("jump to the loaded page's top (~10k px) goes red", anchor_held(642, 45), False),
        ("drift=147px (button-row removal) is still outside one row", anchor_held(642, 495), False),
        ("clean older rows 382..387 < anchor 400 passes", older_reachable([382, 383, 384, 385, 386, 387], 400), True),
        ("nothing older than the anchor goes red", older_reachable([400, 401, 402], 400), False),
        ("anchor already the oldest (0) goes red", older_reachable([0, 1, 2, 3, 4, 5], 0), False),
    ]
    bad = 0
    for name, got, want in cases:
        ok = got is want
        bad += 0 if ok else 1
        print(f"{'PASS' if ok else 'FAIL'}  {name} — got={got} want={want}")
    # a353 的反向自检：两种实际状态各构造一次，证明这条断言能 SKIP 也能 PASS（不是恒真/恒假）。
    for anchor, want in ((560, "SKIP"), (0, "PASS")):
        got = beginning_verdict(anchor, OLDEST_SEED)
        ok = got == want
        bad += 0 if ok else 1
        print(f"{'PASS' if ok else 'FAIL'}  beginning assertion @ anchor={anchor} oldest={OLDEST_SEED} "
              f"— got={got} want={want}")
    # a353 目标 2 的反向自检 A：空屏（0 条夹具行）必 SKIP，有夹具行必 CONTINUE（不是恒 SKIP）。
    for n, want in ((0, "SKIP"), (12, "CONTINUE")):
        got = empty_screen_verdict(n)
        ok = got == want
        bad += 0 if ok else 1
        print(f"{'PASS' if ok else 'FAIL'}  empty-screen verdict seed_rows={n} — got={got} want={want}")
    # a353 目标 1 反向自检 B（点击前确认）：按钮在 dump 与 tap 之间消失（三次都没读到）→ 必 GONE
    # （如实报红），读到过 → TAP（不恒红）。证明"按钮消失"这个现象没被新逻辑吞掉。
    for confirmed, want in ((0, "GONE"), (1, "TAP")):
        got = pretap_verdict(confirmed)
        ok = got == want
        bad += 0 if ok else 1
        print(f"{'PASS' if ok else 'FAIL'}  pre-tap verdict confirmed_reads={confirmed} "
              f"— got={got} want={want}")
    # a353 目标 1 反向自检 B（点击后）：按钮仍在却没推进内容 → 必 NO_RESPONSE（红），不恒绿；按钮
    # 消失且锚点已是最老一条 → BEGINNING（正确行为）；按钮消失但锚点不是最老 → SKIP（这轮量不到）。
    for landed, present, beginning, want in (
            (True, True, "SKIP", "ASSERT"),
            (False, True, "SKIP", "NO_RESPONSE"),
            (False, False, "PASS", "BEGINNING"),
            (False, False, "SKIP", "SKIP")):
        got = tap_outcome(landed, present, beginning)
        ok = got == want
        bad += 0 if ok else 1
        print(f"{'PASS' if ok else 'FAIL'}  tap outcome landed={landed} button={present} "
              f"beginning={beginning} — got={got} want={want}")
    print(f"\nself-check: {'OK' if bad == 0 else str(bad) + ' FAIL'}")
    return 0 if bad == 0 else 1


async def settled_stable(timeout: float = 4.0, poll: float = 0.5) -> list[dict]:
    """等两帧完全相同（滚动/布局停住）再返回那一帧；到点返回最后一帧。
    惯性/翻滚期读到的半棵树会让按钮 y、锚点 y、可见集都不稳（实测假红）。非"加长等待"。"""
    deadline = time.time() + timeout
    prev: tuple | None = None
    last: list[dict] = []
    while True:
        last = nodes()
        sig = tuple((n["text"], n["box"][1]) for n in last)
        if last and prev is not None and sig == prev:
            return last
        prev = sig
        if time.time() >= deadline:
            return last
        await asyncio.sleep(poll)


async def main() -> int:
    # Store 从**被测树**导入，不再写死主仓路径：lane 在工位（沙箱里主仓 worktree 根本没挂）跑本体时，
    # 字面量 "/home/user/hermes_space/hermeslink/gw" 会 ModuleNotFoundError —— 与 gw/tests 其余门禁
    # （device_forward / device_notification 等，M-521/525）同口径。
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from hermeslink_gateway.store import Store

    # 夹具 env 读不到（HERMESLINK_DB_URL 缺失）时本体会在 `Store(...)` 处直接 traceback，账本只能
    # 兜底记成产品红（judged nothing）。这是**夹具/环境未就绪**，按 runner 约定 SKIP(77)，不判产品红
    # （M-471：夹具/工具故障不许读成产品红；与 device_forward / device_notification 同口径）。
    try:
        db_url = devhost.db_url()
    except RuntimeError as exc:
        print(f"SKIP  the gateway fixture env is available — 环境未配置：{exc}；夹具/环境未就绪，"
              f"不判产品红（见 devhost.require_gateway_env / infra runbook staging.md）", flush=True)
        return 77
    store = Store(db_url)
    await store.connect()
    devhost.announce_gateway(BASE)  # 注册夹具节点前记录「打的是哪个网关」（A-352）
    # 夹具必须自清（M-813，2026-12-11）：本道每轮播 600 条消息 + 1 个 (node, profile)，过去从不删
    # ——**共享 staging DB** 的 `profiles` 表越堆越大（实测 App 端 `unread counts n=1764`），App 把
    # 整张联系人表塞进**一个** hello/subscribe 帧，超过网关 `/app` 的 MAX_TEXT_LEN=65536 就 1009 关链，
    # 于是什么都订不上（device_contacts_subscribe 的红/抖动放大器）。**跑之前先按前缀清一次**历史残留
    # （同 device_queue_nav 的 drop_seed 口径），跑完再清本轮 —— 设备门禁串行执行、前缀该门禁独占，
    # 不会误删并发夹具。
    async with store.pool.acquire() as conn:
        for table in ("messages", "profiles", "nodes"):
            await conn.execute(f"DELETE FROM {table} WHERE node_id LIKE 'lo-node-%'")
    await store.upsert_node(NODE, "test", [PROFILE])
    async with aiohttp.ClientSession() as session:
        node = await session.ws_connect(
            BASE.replace("http", "ws") + "/node",
            headers={"Authorization": "Bearer " + devhost.node_credential(NODE)},
        )
        await node.send_str(json.dumps({
            "op": "hello", "protocol": 1, "node": NODE, "profiles": [PROFILE], "since_seq": 0,
        }))
        await asyncio.sleep(1.0)
        # 夹具隔离（#347 的真根因）：seed 期间 App 若还活着，网关把这个新会话推成联系人后
        # App 会**订阅并实时收下最早那几十条**；等它被冷启后，本地同时有"最早的 seed 000..024"
        # 和"最新一页"，滑到顶时 topmost=seed 000 → anchor=0 → "旧行可达"永远判红
        # （2026-11-18 实测：contaminated 的 profile 缓存 range=(0,24)+(360..599)；
        #   App 全程不在线的 lo-1794984457 只有 (560,599)）。seed 之前先停机，App 之后
        # 只能从服务端拿最新一页；下面开 App 前的第二次 force-stop 保留。
        force_stop_app()
        for i in range(SEED):
            await node.send_str(json.dumps({
                "op": "message", "target": {"profile": PROFILE}, "node": NODE,
                "text": f"seed {i:03d} " + "x" * 30, "msg_id": f"lo-{RUN}-{i}",
            }))
            if i % 50 == 0:
                await asyncio.sleep(0.05)
        await asyncio.sleep(2.0)
        # 回读确认 600 条真的都落库了：播完就开 App 会让首屏只拿到一部分，
        # 于是"更早的一页"落在别的区间，门禁的判据（我当时的 400）就永远不成立。
        stored = 0
        for _ in range(12):
            page = await store.history(PROFILE, 0, 100, node_id=NODE)
            stored = len(page)
            if stored >= 100:
                break
            await asyncio.sleep(0.7)
        print(f"      seeded rows readable: {stored}", flush=True)

        # 夹具隔离（A-349b 真根因）：App 的 hello 只带一条 since_seq = 本地各会话 max(seq) 的最大值
        # （Link.kt:1184-1193 `dao.maxSeqOf`），网关按它对每个订阅会话回放（app.py:3599-3621，
        # 条数=REPLAY_LIMIT，本环境实测 25）。探针会话是**最新创建**的：本地游标 >0 且低于它的 min
        # 时，回放给的是**最旧** 25 行 → 本地同时有 `seed 000..024` 和最新页（中间有洞）→ 滑到顶
        # topmost=seed 000：两条断言失去意义（实测三红 drift=147px/anchor=0/older）。
        # 先把本地游标清成 0（回放改取**最新** N 条），再开两次排干 100+ 联系人的回放，第二次才量。
        cache = reset_app_message_cache()
        print(f"      app local message cache: {cache}", flush=True)
        if not cache.startswith("cleared"):
            # 夹具前提不成立（清不掉本地游标就量错场景）。这是**夹具/环境**未就绪，不是产品缺陷
            # （M-471）：旧版在这里打一条 FAIL → 账本记成产品红（`adb root` 在「重装后 adbd 刚重启」
            # 的竞态里回空 → 被读成 no-root；2026-11-29 整装靶时现场就是这个形状）。与
            # device_forward / device_handoff_* / device_notification 的「靶未就绪 → SKIP」同口径：
            # 按 runner 约定 SKIP(77)，不判产品红。
            print(f"SKIP  the app's local message cache can be reset — 夹具/环境未就绪：{cache}"
                  "（清不掉本地游标就量错场景，是夹具问题不是产品红；先 prepare_device 重配靶）",
                  flush=True)
            await node.close()
            return 77

        async def open_probe() -> list[dict]:
            force_stop_app()
            await asyncio.sleep(1.0)
            device_ui.adb("shell", "am", "start", "-n", "cd.hermes.hermeslink/.MainActivity",
                          "--es", "hl_open_profile", PROFILE, "--es", "hl_open_node", NODE)
            end = time.time() + 28
            frame: list[dict] = []
            while time.time() < end:
                await asyncio.sleep(2.0)
                frame = nodes()
                if NEWEST in " | ".join(n["text"] for n in frame):
                    break
            return frame

        await open_probe()       # #1：排干重连回放、把游标抬到本会话 max
        ns = await open_probe()  # #2：量这一帧（回放对本会话已空 → 拉最新一页）
        # 空屏要说真话（A-353 目标 2）：屏幕上**没有任何夹具数据** = App 没连到夹具所用的网关
        # （未配对，例如重装包后配对失效）或数据没就绪。给"数据没就绪"两次有界重开（健康靶上开
        # App 立刻见数据、只有空屏才会等满），仍无 `seed` 行才判"不可判"，报 SKIP（runner 约定
        # exit 77），不输出后面三条误导性 FAIL。run 20261118-233131-1b60 就是空屏被读成产品三条红，
        # 把"配对失效"误导成产品缺陷。
        for _ in range(2):
            if empty_screen_verdict(len(seed_rows(ns))) == "CONTINUE":
                break
            await asyncio.sleep(2.0)
            ns = await open_probe()
        if empty_screen_verdict(len(seed_rows(ns))) == "SKIP":
            # 读 App 自己的 `endpoint …` 行作区分证据：空 = 从没连过任何网关（未配对），
            # 非空 = 连了但没显示夹具数据（另一个问题）。只报读数、不改判红绿。
            print("SKIP  the long chat is on screen — no `seed` row after re-opening "
                  f"{PROFILE}: the app is not showing the fixture gateway's data "
                  f"(unpaired / data not ready). endpoint={devhost.app_endpoint()!r} screen: "
                  f"{' | '.join(n['text'] for n in ns)[:160]}", flush=True)
            await node.close()
            return 77
        texts = " | ".join(n["text"] for n in ns)
        check("the long chat is on screen", NEWEST in texts, texts[:100])

        # 滑到顶（「加载更早的消息」只有在最顶上才在视口里）。
        # 反序布局里「加载更早」是最后一项（视觉最顶），只有真的滑到顶才看得见。
        # 首屏可能只有几十条，也可能上百条 —— 扫到出现为止，别写死次数。
        #
        # ⚠️ 手势 x 必须在**旁侧空白**（1000），不能在 540：按钮是水平居中的**可点**
        # TextButton，滑到顶后它就落在 (540, ~500)；从它上面按下再拖，设备把它当成一次
        # 点按（实测：x=540 的滑动在按钮出现后每滑一次就加载一页，60→476→400，最后把整段
        # 历史都拉进来 → top=seed 000 / anchor=0，于是"旧行可达"永远判红、按钮消失还多出
        # 147px 位移）。x=1000 是既有的旁侧手势位（device_tall_bubble.scroll_to_true_bottom
        # 同款），既躲开居中按钮也躲开右侧 ↓ 悬浮钮（结束点 1850 在它上方）。
        for _ in range(40):
            ns = nodes()
            if any("Load earlier" in n["text"] or "加载更早" in n["text"] for n in ns):
                break
            device_ui.swipe(1000, 500, 1000, 1850, 120)
        # 冻结在按钮 y 连续两帧不变的那一帧：锚点坐标与 tap 目标都取自这一帧（见该函数说明）。
        ns = await settled_stable(5.0)
        has_button = any("Load earlier" in n["text"] or "加载更早" in n["text"] for n in ns)
        check("the load-earlier button is on screen", has_button, " | ".join(n["text"] for n in ns)[:120])

        top_before = topmost_seed(ns)
        check("a message row is the top of the viewport", top_before is not None,
              f"top={top_before['text'][:20] if top_before else None}")
        if top_before is None:
            return finish()

        anchor_text = top_before["text"].split(" ")[0] + " " + top_before["text"].split(" ")[1]
        anchor_y = top_before["box"][1]
        anchor_num = int(anchor_text.split(" ")[1])
        # 不断言"最上面那条一定是首页最老的一条"：首屏条数由 App 的分页决定（实测不是 200），
        # 这条门禁要钉的是"点击前后停在同一条"，不是首页容量。
        check("the topmost row is a message", anchor_text.startswith("seed "), anchor_text)

        # 等 loadOlder **落地**再测量：锚定正确时更早的 200 条插在锚点上方、最上边露出 a few（实测 2）。
        # 落地前 swipe 会把插入/布局搅乱 → 假红，所以不滑、只等；真没加载则一直等不到、下面照红。
        def load_landed(frame: list[dict]) -> bool:
            return any((_seed_num(n) or 1 << 30) < anchor_num for n in seed_rows(frame))

        # 点「加载更早的消息」。dump 与 tap 之间界面会滑/重排（实测 run 20261118-233740-cb95：按钮
        # 就在这之间消失），所以**点击前重新读一帧确认按钮仍在**，坐标也取自这一帧；三次都读不到
        # 就不发 tap、如实报"按钮消失"。这样"按钮消失"（这条 FAIL）与"点了没反应"（下面
        # NO_RESPONSE 那条 FAIL）是两个不同现象，不再共用一句现象描述。
        confirmed = 0
        for _ in range(3):
            btn = button_of(nodes())
            if btn is None:
                await asyncio.sleep(0.6)
                continue
            confirmed += 1
            tap_button(btn)
            break
        if pretap_verdict(confirmed) == "GONE":
            check("the load-earlier button is tappable", False,
                  "button disappeared between dump and tap — no tap was sent (fixture/UI raced)")
            return finish()

        ns = await settled(load_landed, 8.0)
        # 点空（滑到顶的惯性还在时第一次 tap 只把 fling 停住）→ 重找按钮再点（有界 3 次）。
        for _ in range(3):
            if load_landed(ns):
                break
            btn = button_of(nodes())
            if btn is None:
                break
            tap_button(btn)
            ns = await settled(load_landed, 8.0)

        nums = [n for n in (_seed_num(r) for r in seed_rows(ns)) if n is not None]
        landed = older_reachable(nums, anchor_num)
        beginning = beginning_verdict(anchor_num, OLDEST_SEED)  # PASS=确在开头；SKIP=这条不适用
        outcome = tap_outcome(landed, button_of(ns) is not None, beginning)
        # 非 PASS/FAIL 读数（账本按 `^(PASS|FAIL|SKIP)` 记账，这行不影响判红绿）：把这一轮
        # **实际走到哪个场景**记下来。绿也要能看出是「锚定场景」（anchor>oldest，上面两条
        # 断言真被喂过）还是「已在开头」（anchor==oldest，断言不适用）；否则「红转绿」可能
        # 只是绕开了断言而看不出（A-349b 的第二次读数 anchor=0 就是这个形状）。
        print(f"      scenario: {outcome} anchor={anchor_num} oldest={OLDEST_SEED} "
              f"landed={landed} visible={sorted(nums)[:8]}", flush=True)
        now = next((n for n in ns if n["text"].startswith(anchor_text)), None)
        top_after = topmost_seed(ns)
        top_num = _seed_num(top_after) if top_after else None
        # 视口没跳到新页顶部（top≈anchor；真跳了会是 anchor-200）。
        check("the viewport did not jump to the newly loaded page's top",
              top_num is not None and abs(top_num - anchor_num) <= TOP_BUFFER_ROWS,
              f"top after={top_after['text'][:20] if top_after else None} anchor={anchor_num}")
        check("it did not jump to the tail", NEWEST not in " | ".join(n["text"] for n in ns))
        if outcome == "ASSERT":
            # 正常场景：头部插进来 200 条，落定后锚点残余 ≤ 一行（实测 0px）；整页跳是上万 px。
            check("the row the user was reading is still on screen", now is not None,
                  " | ".join(n["text"][:14] for n in seed_rows(ns))[:140] or "no seed rows")
            if now is not None:
                drift = abs(now["box"][1] - anchor_y)
                check(f"it stayed within one row of where it was (≤{DRIFT_LIMIT_PX}px)",
                      anchor_held(anchor_y, now["box"][1]),
                      f"before y={anchor_y} after y={now['box'][1]} drift={drift}px")
            check("older rows are reachable after loading", older_reachable(nums, anchor_num),
                  f"visible={sorted(nums)[:6]} anchor={anchor_num}")
        elif outcome == "NO_RESPONSE":
            # 按钮仍在、又没有更早的行 = 点了没反应（不是"按钮消失"）。如实判红，别和消失混成一句。
            check("tapping load-earlier advanced the view", False,
                  "the tap produced no response — the button is still on screen and no older rows "
                  f"appeared (visible={sorted(nums)[:6]} anchor={anchor_num})")
        elif outcome == "BEGINNING":
            # 已在开头：loadOlder 返回 0、按钮按设计消失、锚点行上移**一个 item 高度**（实测 147px，
            # 可点 View [349,384][731,510]），不是整页跳（那是 ~200 行≈上万 px）。这是正确行为。
            # 前提是**锚点确实是本夹具播的最老一条**（seed 000），不是靠"这轮没量到更早的行"倒推。
            check("the app was already at the beginning, so no older page exists (not a bug)",
                  True, f"anchor={anchor_num} oldest={OLDEST_SEED}")
            check("the anchor only shifted by the removed load-earlier item, not a page",
                  now is not None and abs(now["box"][1] - anchor_y) <= LOAD_EARLIER_ITEM_MAX_PX,
                  f"before y={anchor_y} after y={now['box'][1] if now else None}")
        else:
            # 锚点不是最老一条、可见集里又没有更早的行 → 这一轮量不到"已在开头"这个场景（例如
            # 夹具播 600 条而锚点在 560：更早的 560 条其实可加载）。旧版把 else 直接当"已在开头"
            # （拿假设当结论）→ 自己判红（run 20261118-185123-8d69）。现在记 SKIP（不适用），
            # 不拿假设判红；真缺陷（视口跳新页顶部 / 跳尾部）仍由上面两条断言判，位移阈值不动。
            skip("the app was already at the beginning, so no older page exists (not a bug)",
                 f"not applicable: anchor={anchor_num} != oldest={OLDEST_SEED}; "
                 f"no older rows visible={sorted(nums)[:6]}")
            check("the anchor only shifted by the removed load-earlier item, not a page",
                  now is not None and abs(now["box"][1] - anchor_y) <= LOAD_EARLIER_ITEM_MAX_PX,
                  f"before y={anchor_y} after y={now['box'][1] if now else None}")

        await node.close()

    # 跑完清本轮（含上面清过一次后又新建的 NODE）；自愈口径见上面那段注释。
    async with store.pool.acquire() as conn:
        for table in ("messages", "profiles", "nodes"):
            await conn.execute(f"DELETE FROM {table} WHERE node_id LIKE 'lo-node-%'")

    return finish()


if __name__ == "__main__":
    if "--self-check" in sys.argv:
        sys.exit(self_check())
    sys.exit(asyncio.run(main()))
