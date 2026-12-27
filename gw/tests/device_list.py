#!/usr/bin/env python3
"""v0.3 §2 门禁（设备侧）：设置 → 设备。

一台真机（模拟器）+ 一台服务器侧造出来的设备：
① 配对后组头是「已连接 1 台」，本机有徽标；
② 第二台设备发过 hello 后列表变 2，且它的型号/名称来自 hello（不是自报的帧字段决定身份，只是展示）；
③ 在 App 里点「退出该设备」→ 列表回到 1，被吊销设备下一次请求 401。

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_list.py

跑前需要：网关在跑、模拟器已装当前构建。本门禁会为该模拟器重新配对（不 pm clear，配置不丢），
并在结束时删掉自己造的那台设备行；模拟器自己的设备行保留。

前置：靶上 App 必须已配对 / 已配置（有 server URL）。未配置时（重装 / `pm clear` 后没再配对，
冷启动屏上是设置页「未配置」）本门禁**没法**自己补上 server URL —— 它只填配对码，而
`SettingsScreen` 在 server 为空时直接以 `pair_needs_server` 拒绝 Pair，配对请求根本发不出去、
页面停在 Connection，随后逐条 FAIL 会把**夹具/环境未就绪**读成产品红（#548 run
20261129-170628-b773：读数即 Connection 设置页快照）。这是前置不成立，不是产品缺陷（M-471），
[main] 记 SKIP(77) 不判产品红（与 device_pad_three_column / device_adaptive /
device_image_zoom_edges 同口径）。判据本身的断言一字未改。
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from device_ui import (  # noqa: E402
    adb, dump_nodes, screen, screen_size, scroll_down, scroll_top, scroll_until,
    swipe, tap_field_below, type_slowly, ui, dismiss_system_dialogs,
)

import devhost
import ui_staleness

# M-1335：导航前置的锚点文案组。收尾分流用——导航失败且该组文案**整组**已不在当前 app UI 源
# （功能删/改名而判据没同步）→ 判据疑似过时 SKIP(77) 点名；文案还在而导航不动 = 产品红照旧。
PREREQ_LABELS = {
    "settings-tab": ("Settings", "设置"),
    "connection-form": ("Connection", "连接", "Server URL", "服务器地址"),
}
NAV_FAIL: list[str] = []

HOST = devhost.HOST  # "" = 本机 adb；远端由 HERMESLINK_DEV_HOST 指定（见 devhost.py）
PKG = "cd.hermes.hermeslink"
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
BASE = "http://127.0.0.1:9890"
BASE_WS = "ws://127.0.0.1:9890"
results: list[bool] = []
guest_id = ""
# 这一轮造出来的那台设备的**可见名字**（网关把 hello 的 model 当行标签）。它必须每轮唯一：
# 曾经写死成 "GateTest-7"，于是任何一次中途崩掉/被杀的运行都会把同名行留在库里，
# 下一轮的"被吊销的设备从列表消失"就会命中**别人的行**而假红（2026-11-03 实测：库里躺着两条
# 11-02 的 GateTest-7，行标签完全相同，判据无法区分）。唯一化的同时，开跑前还要清掉旧的。
GUEST = f"GateTest-{int(time.time()) % 100000}"
STALE_MODEL_PREFIX = "GateTest-"


def check(label: str, ok: bool, detail: str = "") -> None:
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def env() -> dict:
    out = {}
    for line in ENV_FILE.read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            k, _, v = line.partition("=")
            out[k.strip()] = v.strip()
    return out


def app_linked_probe(deadline_s: float = 15.0) -> str:
    """冷启动 App 并读它自己打出的 `endpoint …` logcat 行；返回 '' = 它没有连任何网关。

    靶上 App 未配置时（重装 / `pm clear` 后没再配对，冷启动停在设置页「未配置」，`isConfigured`
    为假）从不拨号：没有 endpoint 行，而本门禁只填配对码、不补 server URL，
    `SettingsScreen` 在 server 为空时直接 `pair_needs_server` 拒绝 Pair —— 配对发不出去、页面停在
    Connection，随后逐条 FAIL 会把**夹具/环境未就绪**读成产品红（#548：读数即 Connection 设置页
    快照）。这是前置不成立，不是产品缺陷（M-471），由 [main] 转成 SKIP(77)。先 `logcat -c` 清窗口：
    旧会话的 endpoint 行会在重装后残留，把「未配对」误读成「已连接」（与 device_pad_three_column /
    device_adaptive / device_image_zoom_edges 同口径）。只报读数、不判红绿。
    """
    adb("shell", "logcat", "-c")
    adb("shell", "am", "force-stop", PKG)
    time.sleep(1.0)
    adb("shell", "am", "start", "-n", f"{PKG}/.MainActivity", "--es", "hl_locale", "en")
    deadline = time.time() + deadline_s
    ep = ""
    while time.time() < deadline:
        ep = devhost.app_endpoint()
        if ep:
            break
        time.sleep(1.5)
    return ep


def call(path: str, token: str, body: dict | None = None) -> tuple[int, dict]:
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(
        f"{BASE}{path}", data=data, method="POST" if body is not None else "GET",
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}")


def open_settings() -> None:
    """Enter Settings through another tab (see device_ui.open_tab for why).

    The tab is tapped by EXACT text. `tap-contains "Settings"` hit the banner instead — the
    "Token not accepted — check it in Settings" line is the first node containing the word, and
    tapping it does nothing, so the gate never left the chat list (measured).
    """
    text = screen()
    if ("Settings" in text) or ("设置" in text):
        if ("Chats" in text) or ("会话" in text):
            ui("tap", "Chats" if "Chats" in text else "会话")
        else:
            ui("tap", "Terminal" if "Terminal" in text else "终端")
        time.sleep(1.2)
    tapped = ui("tap", "Settings")
    if tapped != "tapped":
        tapped = ui("tap", "设置")
    if tapped != "tapped":
        NAV_FAIL.append("settings-tab")  # M-1335：前置不成立，收尾按分流定性
    time.sleep(2.2)



def open_connection() -> None:
    """设置列表 → Connection 二级页（R6 之后配对表单在这里，不再在设置首屏）。

    点一次可能被通知权限弹窗吞掉（清数据后第一次启动必有），所以要点到表单真的出现。
    """
    open_settings()
    for _ in range(4):
        if "Server URL" in screen():
            return
        ui("tap", "Connection")
        time.sleep(1.8)
    if "Server URL" not in screen() and "服务器地址" not in screen():
        NAV_FAIL.append("connection-form")  # M-1335：前置不成立，收尾按分流定性


def devices_view(max_swipes: int = 8) -> str:
    """Bring the 设备 group's header and rows into the dump.

    设置把「已连接设备」收成了二级页（R6）：这一组独占整页，组头「Devices · N connected」与本机
    的「本机」徽标都在**页首**。旧实现先向下滚去找行、再用 `"connected"` 子串回头找组头 —— 但二级页
    的标题逐字就是「Connected devices」，那个子串恒成立，回头那一步于是**提前返回**、组头再也回不到
    读数里。共享 staging 上（≈280 行）首次加载跑赢 1.6s 等待，向下的那几步会把页首滚出屏，读数就成了
    `页 None / 服务端 N`、且「本机」徽标缺（实测 run `20261212-090847-a106`、`20261212-020601-9442`、
    `20261214-113541-801c`）。所以：先**等**这一组的行落地（不要把它滚离页首），再只在该组头不在屏
    上时向上找。
    """
    # 设置列表把「已连接设备」收成了二级页：先点进去，再在里面找组头。
    text = screen()
    if not any(mark in text for mark in ("This device", "本机", "Sign out", "退出该设备")):
        for label in ("Connected devices", "已连接设备"):
            if label in text and ui("tap", label) == "tapped":
                time.sleep(1.6)
                break
    # 该组独占二级页、行落在页首：有界地**等**列表加载完，别像旧实现那样向下滚（那会把页首的组头
    # 连同本机那一行一起滚出屏）。组头（带计数）出现即算加载完成。
    deadline = time.time() + 2.0 * max_swipes
    while time.time() < deadline:
        text = screen()
        if count_on_screen(text) is not None or any(
                mark in text for mark in ("This device", "本机", "Sign out", "退出该设备")):
            break
        time.sleep(1.0)
    # 组头在行之上，可能刚滚出顶部：向上找，直到**带计数的那条组头**回到读数里。判据用组头形态
    # （`count_on_screen`）而不是子串「connected」—— 二级页标题「Connected devices」也含那个子串，
    # 正是它让旧实现提前收手。组头在屏上时，其下的本机行（页首第一行）也在屏上，同一次读数两格都够。
    w, h = screen_size()
    for _ in range(6):
        text = screen()
        if count_on_screen(text) is not None:
            return text
        swipe(w // 2, int(h * 0.30), w // 2, int(h * 0.60), 220)
    return screen()


def count_on_screen(text: str) -> int | None:
    """Read 「已连接 N 台」/「N connected」 out of the settings dump."""
    import re
    for pattern in (r"已连接\s*(\d+)\s*台", r"(\d+)\s*connected"):
        m = re.search(pattern, text)
        if m:
            return int(m.group(1))
    return None


# 组头数（App 对 /api/v1/devices 的快照）与网关数（夹具现读的另一次）都是**活计数**：handle_devices
# 的 headline 只数 last_seen 在 30 天内的 device 行（app.py:1099-1120），共享 staging 上 300+ 台随时
# 上下线、随时有行跨过那条 30 天窗 ⇒ 两次非原子读会差 1（实测 run 20261216-130939-c773：页 301 /
# 服务端 302；同树同靶的 20261216-115825-e578 是绿的 ⇒ 不是产品常红）。这是 V-395「计数天生会抖」
# 同族 —— 那里只把**加/吊销**两条**名字**格改成了相对量（added_row_verdict / revoked_row_verdict），
# 三条**计数**格（组头 == 网关）漏网。修法同 M-937 给吊销格加有界等：把两个活读数读到**同一时刻**相等，
# 断言一字未改（组头仍必须等于网关数；到点仍不等就带不平等的读数由原断言判红，不掩盖真缺陷）。
HEADER_SETTLE_S = 10.0


def settle_header_count(page_reader, server_reader, seconds: float = HEADER_SETTLE_S,
                        period: float = 2.0):
    """有界地读到「页首组头数 == 网关数」，返回 (最后一屏, 页数, 服务端响应体)。

    page_reader() 返回一屏 dump（本门禁是 devices_view）；server_reader() 返回 /api/v1/devices
    的响应体。判定不在这里 —— 这里只把「页」和「网关」两个活读数读到同一时刻；断言照旧要求二者
    严格相等（见 settle_header_count 的调用点）。纯 I/O 编排，不隐藏时钟：seconds 内不收敛就把**最后
    一次**读数原样返回，让断言判红（到点仍不等 = 真不刷新，不是被等掉）。
    """
    text = page_reader()
    body = server_reader()
    n = count_on_screen(text)
    srv = int((body or {}).get("count") or 0)
    deadline = time.time() + seconds
    while n != srv and time.time() < deadline:
        time.sleep(period)
        text = page_reader()
        body = server_reader()
        n = count_on_screen(text)
        srv = int((body or {}).get("count") or 0)
    return text, n, body


async def announce(device_id: str, secret: str, model: str) -> None:
    """Open a device socket, answer the challenge, send hello — so the row has real metadata."""
    import aiohttp

    async with aiohttp.ClientSession() as session:
        ws = await session.ws_connect(f"{BASE_WS}/app",
                                      headers={"Authorization": f"Bearer {device_id}"}, heartbeat=None)
        challenge = None
        deadline = time.time() + 10
        while time.time() < deadline:
            msg = await asyncio.wait_for(ws.receive(), timeout=10)
            if msg.type.name != "TEXT":
                continue
            frame = json.loads(msg.data)
            if frame.get("op") == "auth.challenge":
                challenge = frame
                break
        assert challenge, "no auth.challenge"
        ts = int(time.time() * 1000)
        proof = hmac.new(secret.encode(), f"{challenge['nonce']}|{ts}".encode(),
                         hashlib.sha256).hexdigest()
        await ws.send_str(json.dumps({"op": "auth", "nonce": challenge["nonce"], "ts": ts, "mac": proof}))
        # Wait for auth.ok BEFORE the hello. The gateway drops every frame that arrives before the
        # handshake completes ("dropped here and re-sent by the client after auth.ok") — a real App
        # re-sends, and this fixture did not, so the hello was silently thrown away and the device
        # row kept an empty model. That read as "the model never reaches the row" (a product claim)
        # when it was this three-line race (measured 2026-11-01: model='' on every guest row).
        deadline = time.time() + 10
        while time.time() < deadline:
            msg = await asyncio.wait_for(ws.receive(), timeout=10)
            if msg.type.name != "TEXT":
                continue
            if json.loads(msg.data).get("op") == "auth.ok":
                break
        # Empty subscription on purpose: this fixture only needs the hello's DISPLAY fields (that is
        # what the gate asserts). Declaring a profile would register a fake conversation in the
        # owner's chat list — the same pollution class as the probe cards in his 待决 queue. The
        # bare-name form is rejected outright since PR-2 (the crosstalk fix), which is why the old
        # `["default"]` shape produced an `error` frame and no metadata at all.
        await ws.send_str(json.dumps({
            "op": "hello", "profiles": [], "since_seq": 0,
            "app_version": "0.3.0-dev", "app_build": 990,
            "platform": "android", "model": model, "device_name": model,
            "os_version": "Android 14",
        }))
        # And wait for hello.ack: closing the socket straight after the send is how the metadata
        # used to be lost even when the handshake succeeded.
        deadline = time.time() + 10
        while time.time() < deadline:
            try:
                msg = await asyncio.wait_for(ws.receive(), timeout=10)
            except asyncio.TimeoutError:
                break
            if msg.type.name == "TEXT" and json.loads(msg.data).get("op") == "hello.ack":
                break
        await ws.close()


# The cleanup used to be "delete every sdk_* row except the newest by last_seen" — an assumption
# that only ONE emulator exists on the whole gateway. It does not hold since devbox joined staging
# with its own emulator (measured 2026-11-11): m1's gate run refreshed ITS last_seen to now, so
# devbox's live row became "not the newest" and was DELETE'd out from under a running app — the app
# got 401 on its next dial and logged out. The cleanup may only ever touch THIS device's own
# leftovers: same device_name as the row the pairing just minted, a client_id from a previous
# install (a cleared install mints a new one), and stale long enough that the just-connected row
# (last_seen = now) is untouchable. `stale_row_predicate` is the single source of truth; the SQL
# is generated from the same conditions, never re-derived by hand.
STALE_MAX_AGE_MINUTES = 10


def _parse_ts(v: object) -> datetime | None:
    if isinstance(v, datetime):
        dt = v
    elif isinstance(v, str):
        try:
            dt = datetime.fromisoformat(v.strip().replace(" ", "T", 1))
        except ValueError:
            return None
    else:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def stale_row_predicate(row: dict, current: dict) -> bool:
    """May this gate's cleanup delete `row`? Pure: no DB, no adb, clock injectable via current["now"].

    `current` = the row the pairing just minted (device_name / client_id), plus an optional
    injectable `now`. A row is stale only if ALL hold: emulator model namespace, the SAME
    device_name as the device under test, a DIFFERENT non-null client_id (a previous install),
    and last_seen older than 10 minutes (the just-connected row can never match). SQL semantics
    are mirrored exactly: NULL comparisons are unknown → keep.
    """
    if row.get("kind") != "device":
        return False
    model = row.get("model")
    if not isinstance(model, str) or not model.startswith("sdk_"):
        return False
    cur_name = current.get("device_name")
    if not cur_name or row.get("device_name") != cur_name:
        return False
    cur_cid = current.get("client_id")
    row_cid = row.get("client_id")
    if not cur_cid or row_cid is None or row_cid == cur_cid:
        return False
    last_seen = _parse_ts(row.get("last_seen"))
    if last_seen is None:
        return False
    now = current.get("now") or datetime.now(timezone.utc)
    return (now - last_seen) > timedelta(minutes=STALE_MAX_AGE_MINUTES)


def _sq(s: str) -> str:
    """SQL string literal (single quotes doubled)."""
    return "'" + str(s).replace("'", "''") + "'"


def build_stale_delete_sql(current: dict) -> str:
    """SQL twin of stale_row_predicate — same five conditions, same NULL semantics.

    Empty string = nothing may be deleted (no anchor device_name/client_id → refuse to guess).
    """
    cur_name = current.get("device_name")
    cur_cid = current.get("client_id")
    if not cur_name or not cur_cid:
        return ""
    return ("DELETE FROM devices"
            " WHERE kind = 'device'"
            " AND model LIKE 'sdk\\_%' ESCAPE '\\'"
            f" AND device_name = {_sq(cur_name)}"
            " AND client_id IS NOT NULL"
            f" AND client_id <> {_sq(cur_cid)}"
            f" AND last_seen < now() - interval '{STALE_MAX_AGE_MINUTES} minutes'"
            " RETURNING device_id, model, device_name, client_id")


def device_id_set(body: dict) -> set[str]:
    """`/api/v1/devices` 响应里的设备 id 集合 —— V-395 相对量断言的锚。"""
    return {d.get("device_id") for d in (body or {}).get("devices", []) if d.get("device_id")}


def device_rows_for(devices: list[dict], model: str, codename: str) -> list[dict]:
    """Rows that belong to the emulator under test: same android codename **and** model.

    门禁读的 App 会在 hello 里自报 `model=Build.MODEL` / `device_name=Build.DEVICE`
    （Link.kt:1255-1256）；网关把它们列成 `model` / `name`（app.py handle_devices）。按**这一对**
    收窄才认得出「本轮的这台靶」：
      * 旧过滤器写死 `model=="sdk_gphone64_x86_64"`：靶换到 arm64（m1 = sdk_gphone64_arm64）
        后恒收 0 行（2026-12-03 run nightly-20261203-094354：`0 emulator row(s) / 201 total`）；
      * 它又只靠 model 这一维收**全网关**的同型号 AVD 行，共享 staging 上只要多一台同型模拟器
        就恒 `>=2`，`len(mine)==1` 永不为真（M-815 首实例读数 `mine=14`）。
    纯函数：无 DB、无 adb、无时钟。字段名用网关实际返回的键（`name`，不是 `device_name`）。
    """
    return [d for d in (devices or [])
            if d.get("kind") == "device" and d.get("platform") == "android"
            and (d.get("model") or "") == model
            and (d.get("name") or "") == codename]


def minted_rows(rows: list[dict], baseline_ids: set[str]) -> list[dict]:
    """「这台模拟器本轮的设备行」= model+codename 吻合**且**不在此前快照里的那一行。

    为什么 model+codename 还不够（M-997，2026-12-14 run 20261214-112324-e98a 实测）：
    本门禁会**重新配对**模拟器（不 `pm clear`）。冷启动那一刻 App 仍拿**旧凭据**连上，把旧行
    的 `last_seen` 刷新成「刚刚」；随后配对 mint 出**新 device_id** 的新行（`app.py:2198-2211`
    每次 redeem 都 INSERT 一行）。于是同一台靶同时有**两行** `model`/`codename` 完全相同的行，
    且两行都新于 `drop_stale_emulator_rows` 的 10 分钟窗口 ⇒ `len(mine)==2` 恒定红
    （读数 `2 emulator row(s) / 307 total`）。本门禁 mint 的那一行**就是**先前快照里没有的那个
    device_id。纯函数：无 DB、无 adb、无时钟。
    """
    return [d for d in (rows or []) if d.get("device_id") not in (baseline_ids or set())]


def added_row_verdict(device_id: str, ids_present: set[str],
                      baseline_count: int, observed_count: int) -> tuple[bool, str]:
    """V-395（同族）：'加一台设备' 改相对量 —— 新设备必须出现在网关设备表里。

    旧断言 `server_count2 == server_count + 1` 比的是**全局计数绝对值**；别的节点在这两次读之间
    上下线就会改它（与下面吊销格同一缺陷）。这里只认"这台新设备在不在表里"，计数只作读数不作判据。
    纯函数：无 DB、无 adb、无时钟。
    """
    present = device_id in ids_present
    detail = (f"新设备={device_id[:8]} 在表={present} 计数 基线={baseline_count} 观察={observed_count}"
              "（计数会因其它节点上下线变化，不作判据）")
    return present, detail


def revoked_row_verdict(device_id: str, ids_before: set[str], ids_after: set[str],
                        baseline_count: int, observed_count: int) -> tuple[bool, str]:
    """V-395：被吊销的设备必须从网关设备表消失（相对量），**不比对全局绝对值**。

    为什么不能用绝对值（本单症状，实测）：吊销前基线会被别的节点随时上下线改变，同一读数能一绿一红
    （run …094632-42ea 绿 vs …095100-2086 红，那一行读数同为 45）—— 判定不来自读数。改成"这台在不
    在表里"后，同读数必得同判定。纯函数：无 DB、无 adb、无时钟。`ids_before` 是吊销前那一次
    /api/v1/devices 的 id 集合，`ids_after` 是吊销后。被吊销的 id 必须**在 before 且不在 after**；
    若它本就不在 before（夹具/时序错），判红而不是假绿（否则断言空洞地"通过"）。
    """
    present_before = device_id in ids_before
    present_after = device_id in ids_after
    ok = present_before and not present_after
    detail = (f"被吊销={device_id[:8]} 吊销前在场={present_before} 吊销后仍在={present_after} "
              f"计数 基线={baseline_count} 观察={observed_count} 期望=吊销后不在表"
              "（不比对绝对值：计数会因其它节点上下线变化）")
    return ok, detail


def _psql_rows(sql: str) -> list[list[str]]:
    proc = subprocess.run(["docker", "exec", "hermeslink-pg", "psql", "-U", "hermeslink",
                           "-d", devhost.db_name(), "-qAt", "-F", "\t", "-c", sql],
                          check=False, capture_output=True, text=True)
    return [ln.split("\t") for ln in (proc.stdout or "").splitlines() if ln.strip()]


def current_emulator_anchor() -> dict | None:
    """The row this very pairing minted: live adb device's model, freshest hello (≤ 5 min).

    last_seen = now() is written by the hello the app sent seconds ago; any OTHER emulator's row
    only refreshes on ITS next reconnect, so at this instant the freshest sdk row for THIS model
    is the live credential. If nothing matches, the cleanup declines to run (a missing anchor must
    not turn into a guess that deletes someone else's row).
    """
    try:
        model = adb("shell", "getprop", "ro.product.model").strip()
    except Exception:
        model = ""
    if not model:
        return None
    rows = _psql_rows("SELECT device_id, device_name, client_id, last_seen FROM devices"
                      " WHERE kind = 'device' AND platform = 'android' AND model = " + _sq(model) +
                      " AND last_seen > now() - interval '5 minutes'"
                      " ORDER BY last_seen DESC LIMIT 1")
    if not rows or len(rows[0]) < 3:
        return None
    r = rows[0]
    return {"device_id": r[0], "device_name": r[1] or None, "client_id": r[2] or None,
            "last_seen": r[3] if len(rows[0]) > 3 else ""}


def drop_stale_emulator_rows() -> None:
    anchor = current_emulator_anchor()
    if not anchor:
        print("      (stale cleanup skipped: no live sdk row for the device under test)")
        return
    if not anchor["device_name"] or not anchor["client_id"]:
        print(f"      (stale cleanup skipped: anchor {anchor['device_id']} has no "
              f"device_name/client_id to scope by)")
        return
    sql = build_stale_delete_sql(anchor)
    proc = subprocess.run(["docker", "exec", "hermeslink-pg", "psql", "-U", "hermeslink",
                           "-d", devhost.db_name(), "-qc", sql],
                          check=False, capture_output=True, text=True)
    gone = [ln for ln in (proc.stdout or "").splitlines() if ln.strip()]
    print(f"      stale cleanup: anchor={anchor['device_id']} name={anchor['device_name']} "
          f"cid={anchor['client_id'][:8]} deleted {len(gone)} row(s)"
          + ("".join(" | " + g for g in gone)))
    if proc.returncode != 0:
        print(f"      stale cleanup psql rc={proc.returncode}: {(proc.stderr or '').strip()[:200]}")


def _row_has_sign_out(name: str) -> bool:
    """Is there a Sign out button inside the row that names `name`?"""
    nodes = dump_nodes()
    rows = [n for n in nodes if name in n["text"]]
    if not rows:
        return False
    y1, y2 = rows[0]["box"][1], rows[0]["box"][3]
    for n in nodes:
        if n["text"] in ("Sign out", "退出该设备"):
            mid = (n["box"][1] + n["box"][3]) // 2
            if y1 - 40 <= mid <= y2 + 40:
                return True
    return False


def tap_sign_out_of(name: str) -> str:
    """Tap the Sign out button that belongs to the device row naming `name`.

    "The first Sign out on the page" is not a row — with several paired devices it is simply the
    topmost one, and on 2026-11-01 that was the owner's real phone. The button is matched to the
    row by vertical distance and refused when no button lands within the row's own band.
    """
    nodes = dump_nodes()
    rows = [n for n in nodes if name in n["text"]]
    if not rows:
        return "row-not-found"
    y1, y2 = rows[0]["box"][1], rows[0]["box"][3]
    buttons = [n for n in nodes if n["text"] in ("Sign out", "退出该设备")]
    if not buttons:
        return "no-button"
    near = min(buttons, key=lambda n: abs((n["box"][1] + n["box"][3]) // 2 - (y1 + y2) // 2))
    if not (y1 - 40 <= (near["box"][1] + near["box"][3]) // 2 <= y2 + 40):
        return f"button-not-in-row (row {y1}-{y2}, button {near['box'][1]}-{near['box'][3]})"
    x = (near["box"][0] + near["box"][2]) // 2
    y = (near["box"][1] + near["box"][3]) // 2
    adb("shell", "input", "tap", str(x), str(y))
    time.sleep(1.0)
    return "tapped"


def _psql(sql: str) -> None:
    subprocess.run(["docker", "exec", "hermeslink-pg", "psql", "-U", "hermeslink", "-d", devhost.db_name(),
                    "-qc", sql], check=False, capture_output=True)


def _clear_stale_fixtures() -> None:
    """删掉以前崩溃的运行留下的同名假设备。

    夹具必须自清：这些行会出现在 owner 的「已连接设备」页里（名字像测试机、点退出还会问确认），
    而且同名会让本轮的"消失"判据命中别人的行。只删 model 以 `GateTest-` 开头的行 —— 真实设备
    的 model 是 `ZTE A2023P` 这类，不会命中。
    """
    _psql(f"DELETE FROM devices WHERE model LIKE '{STALE_MODEL_PREFIX}%' AND revoked_at IS NULL;")


def main() -> int:
    global guest_id
    # 靶上 App 没装：环境/夹具类（devhost 的 classify_tool_error 按 "no such file or directory" 归
    # tool:environment），与 device_pad_three_column / device_adaptive / device_load_older 同口径。
    if not devhost.require_app_installed():
        return 1
    # 夹具 env 读不到（app token / DB 缺失）→ SKIP(77)，不判产品红：旧版直接
    # cfg["HERMESLINK_APP_TOKEN"] / ENV_FILE.read_text() 会 traceback → 账本兜底记红（judged
    # nothing；M-471 禁止；与 device_pad_three_column / device_adaptive / device_image_zoom_edges
    # 同口径）。
    if not devhost.env_value("HERMESLINK_APP_TOKEN") or not devhost.env_value("HERMESLINK_DB_URL"):
        print("SKIP  the gateway fixture env is available — 环境未配置：HERMESLINK_APP_TOKEN / "
              "HERMESLINK_DB_URL 读不到；夹具/环境未就绪，不判产品红"
              "（见 devhost.require_gateway_env / infra runbook staging.md）", flush=True)
        return 77
    # 前置：靶上 App 必须已配对 / 已配置（有 server URL）。未配置时屏上是设置页「未配置」，
    # 本门禁只填配对码、不补 server URL，`SettingsScreen` 在 server 为空时直接以
    # `pair_needs_server` 拒绝 Pair → 配对发不出去、页面停在 Connection，逐条 FAIL 会把
    # 「靶没配好」读成产品红（#548 run 20261129-170628-b773：读数即 Connection 设置页快照）。
    # 属夹具/环境未就绪 → SKIP(77)，不判产品红（M-471；与 device_pad_three_column /
    # device_adaptive / device_image_zoom_edges 同口径）。
    if not app_linked_probe():
        print(f"SKIP  the target app is linked to a gateway — 靶上 App 未连上网关（未配对 / 未配置）："
              f"设备日志里没有任何 endpoint 行；属夹具/环境未就绪，不判产品红"
              f"（先 prepare_device 重配靶 → {BASE}）", flush=True)
        return 77
    cfg = env()
    app_token = cfg["HERMESLINK_APP_TOKEN"]

    _clear_stale_fixtures()

    adb("shell", "am", "start", "-n", f"{PKG}/.MainActivity")
    time.sleep(6)
    dismiss_system_dialogs()

    # ---- 1) 把模拟器重新配对成「有独立身份的设备」 ---------------------------------
    # Snapshot the device ids BEFORE the pairing: the row this pairing minted is exactly the
    # one that is NOT in here (see minted_rows()). Without it the model+codename filter counts
    # BOTH the old credential's row (its last_seen refreshed by the cold-start seconds ago) and
    # the new one -> "2 emulator row(s)" (measured run 20261214-112324-e98a).
    baseline_ids = device_id_set(call("/api/v1/devices", app_token)[1])
    code = call("/api/v1/pairing", app_token, {})[1]["code"]
    open_connection()
    scroll_top()
    scroll_top()
    check("配对码输入框在屏上", scroll_until("Pairing code"))
    check("配对码输入框可点", tap_field_below("Pairing code") == "tapped")
    type_slowly(code)
    time.sleep(0.4)
    check("配对码进入表单", code in screen(), code)
    ui("tap", "Pair")
    deadline = time.time() + 90
    landed = ""
    while time.time() < deadline:
        time.sleep(4)
        landed = screen()
        if "Chats" in landed or "会话" in landed:
            break
    check("配对后回到会话列表", ("Chats" in landed) or ("会话" in landed), landed[:120])

    # Clean up AFTER pairing, not before: a cleared install gets a new client_id, so the row left by
    # the previous gate is recent enough to win "keep the newest" and then coexist with the row this
    # pairing just minted (measured 2026-10-26: "2 android row(s) / 7 total"). The live row is the
    # newest by last_seen — the app has just connected — which is exactly what the DELETE keeps.
    drop_stale_emulator_rows()

    status, body = call("/api/v1/devices", app_token)
    devices = body.get("devices", [])
    # Scoped to THIS platform: since 2026-10-26 the gateway also holds the owner's real devices
    # (a Mac and the Linux render box), and "exactly one device row" was only ever true on a
    # gateway nobody else had paired to. The product contract is "pairing adds one row for the
    # installer that redeemed the code", not "the table has one row".
    # Scoped to THIS emulator, not to "android": the owner's four phones are paired too (VN300E,
    # CPH2551, KB2000, 21051182C), so "one android row" was measuring his hardware. The product
    # contract is "pairing adds one row for the installer that redeemed the code".
    # Scoped by the target's OWN codename+model (read live, not hardcoded): the old filter pinned
    # `model=="sdk_gphone64_x86_64"`, so on the arm64 target (m1) it matched 0 rows and on a shared
    # gateway with a leftover same-model AVD it matched >1 — the row was "this pairing's row" only
    # by accident. See device_rows_for() for the measurements.
    # Still not enough on its own: the emulator under test can itself hold two matching rows (the
    # old credential's, refreshed by the cold-start, plus the one this pairing just minted). Scope
    # to the minted row: model+codename AND absent from the pre-pair snapshot (minted_rows()).
    dev_model = adb("shell", "getprop", "ro.product.model").strip()
    dev_name = adb("shell", "getprop", "ro.product.device").strip()
    mine = minted_rows(device_rows_for(devices, dev_model, dev_name), baseline_ids)
    server_count = int(body.get("count") or 0)
    check("网关里出现这台模拟器的设备行", status == 200 and len(mine) == 1,
          f"{len(mine)} emulator row(s) / {len(devices)} total")
    if len(mine) != 1:
        print("       rows: " + " | ".join(f"{d['device_id']} {d.get('model') or '-'} seen={d.get('last_seen')}"
                                            for d in mine))

    # ---- 2) 组头 1 台 + 本机徽标 --------------------------------------------------
    open_settings()
    # 组头数必须等于**同一时刻**的网关数：上面 :574 读的 server_count 是导航前的旧快照，和页首组头
    # 差着整段 open_settings + devices_view 的有界等；共享 staging 的活计数会在这中间变 1
    # （run 20261216-130939-c773 页 301 / 服务端 302，见 settle_header_count 说明）。把页与网关读到
    # 同一时刻；断言仍要求严格相等（判据未放宽）。
    text, n, body_now = settle_header_count(
        devices_view, lambda: call("/api/v1/devices", app_token)[1])
    server_count = int(body_now.get("count") or 0)
    # The header is the SERVER's count (`/api/v1/devices` → `count`), so the invariant that matters
    # is "page == server", not "page == 1". Asserting 1 broke the moment real devices existed.
    check("组头与网关的已连接数一致", n == server_count, f"页 {n} / 服务端 {server_count}")
    check("当前设备有「本机」徽标", ("本机" in text) or ("This device" in text))
    if server_count == 1:
        check("只剩一台时没有「退出该设备」按钮",
              ("退出该设备" not in text) and ("Sign out" not in text))
    else:
        # Other real devices are legitimately revocable, so their buttons must be there.
        print(f"      (只有一台的断言跳过：网关另有 {server_count - 1} 台真实设备)")

    # ---- 3) 第二台设备（服务器侧造，走真实握手与 hello） ---------------------------
    code2 = call("/api/v1/pairing", app_token, {})[1]["code"]
    status, guest = call("/api/v1/pairing/redeem", "", {"code": code2})
    guest_id = guest.get("device_id", "")
    check("第二台设备拿到独立身份", status == 200 and len(guest_id) == 14, guest_id)
    asyncio.run(announce(guest_id, guest["device_secret"], GUEST))

    open_settings()
    # 加了一台后，服务端计数立刻 +1，而 App 要收到 device.connected 推送才把组头 +1；两个活读数
    # 读到一起才不会把「推送还没落地」读成「组头没跟着变」的假红（见 settle_header_count 说明）。
    text, n, body2 = settle_header_count(
        devices_view, lambda: call("/api/v1/devices", app_token)[1])
    server_count2 = int(body2.get("count") or 0)
    ids_with_guest = device_id_set(body2)
    # V-395：这条以前是 `server_count2 == server_count + 1`（全局绝对值），别的节点上下线会把
    # 计数改掉。改成相对量：新设备必须出现在网关设备表里（计数只作读数）。
    _ok_add, _detail_add = added_row_verdict(guest_id, ids_with_guest, server_count, server_count2)
    check("加一台设备后该设备出现在网关设备表（相对量，不比对绝对值）", _ok_add, _detail_add)
    check("组头跟着变成新的已连接数", n == server_count2, f"页 {n} / 服务端 {server_count2}")
    # The guest's row is below the fold once the gateway holds several devices (the owner's four
    # phones plus the emulator), so "is the model on screen" has to scroll for it — otherwise the
    # gate reports "model missing" while the row is simply 300px lower.
    for _ in range(8):
        if GUEST in text:
            break
        scroll_down(1)
        text = devices_view()
    check("第二台设备的型号来自 hello", GUEST in text, text[:160])
    # Same row scoping as the revoke below: any row has a Sign out button, so a page-wide search
    # says nothing about THIS device's row.
    check("第二台设备有退出按钮", _row_has_sign_out(GUEST), "row GateTest-7")

    # ---- 4) 在 App 里吊销它 ------------------------------------------------------
    # This used to tap the FIRST "Sign out" on the page and revoked whatever row was on top — on
    # 2026-11-01 that was the owner's real phone (CPH2551 OP5973L1), silently un-pairing his handset
    # while the gate reported "count went back" and "GateTest-7 disappeared". Two guards now:
    # the button is chosen from the row that NAMES the guest, and the confirm dialog must name it
    # too — anything else is cancelled instead of confirmed.
    for _ in range(5):
        if GUEST in text:
            break
        scroll_down(1)
        text = devices_view()
    tapped = tap_sign_out_of(GUEST)
    check("点得到退出按钮", tapped == "tapped", tapped)
    time.sleep(1.2)
    dialog = screen()
    names_guest = GUEST in dialog
    check("弹出的确认框说的是这台测试设备", names_guest, dialog[:140])
    if not names_guest:
        # Do not confirm a dialog that is about to revoke a real device.
        ui("tap", "Cancel") if "Cancel" in dialog else ui("back")
        check("弹出确认框", False, dialog[:120])
        raise SystemExit(1)
    check("弹出确认框", ("Yes, sign out" in dialog) or ("确认退出" in dialog), dialog[:120])
    if "Yes, sign out" in dialog:
        ui("tap", "Yes, sign out")
    else:
        ui("tap", "确认退出")
    time.sleep(2.5)
    text = devices_view()
    # 不是固定 2.5s 就下结论：吊销要走 UI → 网关 → 本组重新拉取（Link.devicesRevision），
    # 一次读早于刷新落地就是竞态 —— run 20261212-232143-7a70 读到本机那行还在，报
    # `FAIL 被吊销的设备从列表消失 — <guest 前后各 90 字的 context>`（该 run 读数长度 180、guest 前 90 字，
    # 与 `context = text[hit_at-90:hit_at+90]` 逐字吻合）。断言一字未改：这一行**必须**消失，
    # 卡住的列表仍会超时判红；这里只是像下面的 401 检查一样，有界地等刷新落地。
    deadline = time.time() + 20
    while time.time() < deadline and GUEST in text:
        time.sleep(2.0)
        text = devices_view()
    # 组头回退同样要读到同一时刻（见 settle_header_count 说明）：吊销后 App 重新拉取
    # （Link.devicesRevision）才把组头 -1，落点可能晚于上面那一屏。这里最坏多读一屏，断言不放松。
    text, n, body3 = settle_header_count(
        devices_view, lambda: call("/api/v1/devices", app_token)[1])
    server_count3 = int(body3.get("count") or 0)
    # 相对断言，不比全局计数绝对值（V-395）：判据是「被吊销的这台从名单里没有了」。
    # 读数带全 吊销前是否在场/吊销后是否仍在 + 两个计数 + 期望值 → 同读数必同判定。
    revoked_ok, revoked_detail = revoked_row_verdict(
        guest_id, ids_with_guest, device_id_set(body3), server_count2, server_count3)
    check("吊销后这台设备从网关名单消失（相对量，不比对绝对值）", revoked_ok, revoked_detail)
    check("吊销后组头跟着回退", n == server_count3, f"页 {n} / 服务端 {server_count3}")
    # 判据是"这一行不该再出现在列表里"，所以失败时要把**命中的那些行**打出来：
    # 只报"没消失"无法区分"列表没刷新"和"名字出现在别处（提示条/确认框/通知）"。
    # `screen()` 把所有 text 节点连成一行，所以"命中的行"没有信息量：要打的是**命中位置前后**，
    # 那才能区分"列表里还留着这一行"和"名字出现在提示条/确认框/通知里"。
    hit_at = text.find(GUEST)
    context = text[max(0, hit_at - 90):hit_at + 90] if hit_at >= 0 else ""
    check("被吊销的设备从列表消失", hit_at < 0, context)

    # ---- 5) 被吊销设备的凭据确实失效 ---------------------------------------------
    # The claim is "the next request is 401", and the revoke travels UI → gateway asynchronously, so
    # one shot right after the tap can legitimately still be 200 while the page already dropped the row
    # (measured: 200 once, 401 on every direct probe). Poll for the settled answer and report the first
    # reading too — "slow" and "never" are different defects.
    first = None
    status = None
    deadline = time.time() + 10
    while time.time() < deadline:
        status, _ = call("/api/v1/devices", f"{guest_id}.{guest['device_secret']}")
        first = status if first is None else first
        if status == 401:
            break
        time.sleep(0.5)
    check("被吊销设备下一次请求 401", status == 401, f"HTTP {status} (first={first})")

    print(f"\n{sum(results)}/{len(results)} passed")
    if all(results):
        return 0
    # M-1335：有失败时先分流「判据过时 vs 产品红」——导航前置确实失败过、且那些前置的候选
    # 文案整组都已不在当前 app UI 源（功能删/改名、判据没同步）→ SKIP(77) 点名，不计产品 red。
    if NAV_FAIL and all(ui_staleness.group_gone(PREREQ_LABELS[k]) for k in set(NAV_FAIL)):
        ui_staleness.report_stale("device_list",
                                  [PREREQ_LABELS[k] for k in dict.fromkeys(NAV_FAIL)])
        return 77
    return 1


def cleanup() -> None:
    if not guest_id:
        return
    subprocess.run(["docker", "exec", "hermeslink-pg", "psql", "-U", "hermeslink", "-d", devhost.db_name(),
                    "-qc", f"DELETE FROM devices WHERE device_id = '{guest_id}';"],
                   check=False, capture_output=True)


def selftest() -> int:
    """stale_row_predicate / build_stale_delete_sql — runs without adb, gateway or DB.

    `python3 gw/tests/device_list.py --selftest`

    The predicate is what keeps devbox's live row alive when m1's gate cleans up; a wrong answer
    here is someone else's app getting logged out, so the four cases are the contract.
    """
    now = datetime(2026, 11, 11, 1, 20, tzinfo=timezone.utc)
    cur = {"device_name": "generic_x86_64", "client_id": "cid-live-install", "now": now}
    ago = lambda m: (now - timedelta(minutes=m)).isoformat()  # noqa: E731

    ok_a = not stale_row_predicate(
        {"kind": "device", "model": "sdk_gphone64_x86_64", "device_name": "generic_x86_64_devbox",
         "client_id": "cid-other-emulator", "last_seen": ago(20)}, cur)
    check("另一台模拟器（device_name 不同）→ 永不删除", ok_a, "devbox 的活行不能因 m1 跑门禁而消失")

    ok_b = not stale_row_predicate(
        {"kind": "device", "model": "sdk_gphone64_x86_64", "device_name": cur["device_name"],
         "client_id": cur["client_id"], "last_seen": ago(20)}, cur)
    check("当前设备自己的行（同 device_name 同 client_id）→ 永不删除", ok_b, "删了自己 = 中途登出")

    ok_c = stale_row_predicate(
        {"kind": "device", "model": "sdk_gphone64_x86_64", "device_name": cur["device_name"],
         "client_id": "cid-previous-install", "last_seen": ago(20)}, cur)
    check("同 device_name、旧 client_id、last_seen 20 分钟前 → 删除", ok_c, "pm clear 残留必须清")

    ok_d = not stale_row_predicate(
        {"kind": "device", "model": "ZTE A2023P", "device_name": cur["device_name"],
         "client_id": "cid-other-install", "last_seen": ago(20)}, cur)
    check("真机（model 非 sdk_*，如 ZTE A2023P）→ 永不删除", ok_d)

    ok_e = not stale_row_predicate(
        {"kind": "device", "model": "sdk_gphone64_x86_64", "device_name": cur["device_name"],
         "client_id": "cid-previous-install", "last_seen": ago(5)}, cur)
    check("同 device_name 旧 client_id 但 last_seen 仅 5 分钟前 → 不删（刚连上来的保护）", ok_e)

    ok_f = not stale_row_predicate(
        {"kind": "legacy", "model": "sdk_gphone64_x86_64", "device_name": cur["device_name"],
         "client_id": "cid-previous-install", "last_seen": ago(20)}, cur)
    check("legacy 行（共享 token 足迹）→ 永不删除", ok_f)

    ok_g = not stale_row_predicate(
        {"kind": "device", "model": "sdk_gphone64_x86_64", "device_name": cur["device_name"],
         "client_id": None, "last_seen": ago(20)}, cur)
    check("client_id IS NULL 的行 → 不删（SQL 的 NULL<>x 是 unknown，两边必须一致）", ok_g)

    sql = build_stale_delete_sql(cur)
    ok_sql = (sql != ""
              and "kind = 'device'" in sql
              and "model LIKE 'sdk\\_%' ESCAPE '\\'" in sql
              and "device_name = 'generic_x86_64'" in sql
              and "client_id IS NOT NULL" in sql
              and "client_id <> 'cid-live-install'" in sql
              and "last_seen < now() - interval '10 minutes'" in sql
              and "ORDER BY last_seen DESC LIMIT 1" not in sql)
    check("生成的 SQL 与谓词同条件（五个 AND，不再有 keep-newest 子查询）", ok_sql, sql[:220])

    ok_h = build_stale_delete_sql({"device_name": None, "client_id": "x"}) == "" \
        and build_stale_delete_sql({"device_name": "x", "client_id": ""}) == ""
    check("锚点缺 device_name/client_id 时不发任何 DELETE（拒绝瞎猜）", ok_h)

    # ---- V-395：计数格改相对量 + 「同读数同判定」自证夹具 ---------------------------------
    # 旧口径 `server_count2 == server_count + 1`（加一台）/ `server_count3 == server_count`（吊销）
    # 都拿**全局计数绝对值**比；活网关里别的 lane/真机随时上下线就会改这个计数 → 同一打印值会一绿
    # 一红（...094632-42ea 绿 / ...095100-2086 红，那一行读数同为 45）。新口径只认「这一台在不在
    # 设备表里」，读数同时写进计数与期望值。
    g = "d_0123456789ab"
    s_with = {"d_other0000000", g}      # 加 guest 后：这台在表
    s_gone = {"d_other0000000"}          # 吊销后：这台没了

    # 加一台：新设备必须在表；计数只作读数。
    ok_add, read_add = added_row_verdict(g, s_with, 44, 45)
    check("相对判据·加设备：新设备在表 → 绿", ok_add is True, read_add)
    check("相对判据·加设备：新设备不在表 → 红", added_row_verdict(g, {"d_other0000000"}, 44, 45)[0] is False)

    # 吊销：必须在「吊销前在现场、吊销后不在」——两态都对才是真消失；不在前=夹具/时序错，判红。
    ok_rev, read_rev = revoked_row_verdict(g, s_with, s_gone, 45, 45)
    check("相对判据·吊销：吊销前在场且吊销后不在 → 绿", ok_rev is True, read_rev)
    ok_still, read_still = revoked_row_verdict(g, s_with, s_with, 45, 45)
    check("相对判据·吊销：吊销后仍在表 → 红", ok_still is False, read_still)
    ok_vacuous = revoked_row_verdict(g, s_gone, s_gone, 44, 44)[0]
    check("相对判据·吊销：吊销前就不在表（夹具错）→ 红，不空洞通过", ok_vacuous is False)

    # 同读数同判定：同一个输入连判两次，判定与读数逐字一致（纯函数，不受全局计数/时钟影响）。
    ok_again, read_again = revoked_row_verdict(g, s_with, s_gone, 45, 45)
    check("同读数同判定（连判两次，判定与读数逐字一致）",
          ok_again == ok_rev and read_again == read_rev, read_rev)

    # 读数里必须能看见计数与期望值 —— 旧版漏了基线，才让同一打印值出现两种判定。
    check("读数含计数与期望值",
          "基线=45" in read_rev and "观察=45" in read_rev and "期望=吊销后不在表" in read_rev,
          read_rev)

    # 真实回归：两次运行打印了同一个计数 `45` 却一绿一红。旧绝对口径拿 **未打印的基线** 决定判定，
    # 故同打印值 45 会给出相反结论；新相对口径只认「这一台在不在表」，两次运行（都被吊销）同绿。
    old_abs = lambda after, base: after == base  # noqa: E731
    check("旧绝对口径：同打印值 45 因隐藏基线一绿一红",
          old_abs(45, 45) and not old_abs(45, 44),
          "基线45→PASS / 基线44→FAIL（都只打印 45）")
    check("新相对口径对那两次运行同判（都被吊销 → 同绿）",
          revoked_row_verdict(g, s_with, s_gone, 46, 45)[0]
          and revoked_row_verdict(g, s_with, s_gone, 45, 45)[0])

    # ---- device_rows_for：断言只认「本轮靶这台」（M-815，2026-12-03 链 hold 红） -------------
    # 夹具必须按**本轮靶自己的 codename+model** 收窄。旧口径写死 model=="sdk_gphone64_x86_64"，
    # 靶换 arm64 后恒收 0 行、共享 staging 多一台同型 AVD 就恒 >=2。下面四态锁住新口径。
    arm_target = {"device_id": "d_target", "kind": "device", "platform": "android",
                  "model": "sdk_gphone64_arm64", "name": "emu64a"}
    arm_leftover = {"device_id": "d_leftover", "kind": "device", "platform": "android",
                    "model": "sdk_gphone64_arm64", "name": "emu64b"}
    x86_other = {"device_id": "d_x86", "kind": "device", "platform": "android",
                 "model": "sdk_gphone64_x86_64", "name": "emu64xa"}
    real_phone = {"device_id": "d_real", "kind": "device", "platform": "android",
                  "model": "ZTE A2023P", "name": "P898A01"}
    legacy_row = {"device_id": "d_legacy", "kind": "legacy", "platform": "android",
                  "model": "sdk_gphone64_arm64", "name": "emu64a"}
    pool = [arm_target, arm_leftover, x86_other, real_phone, legacy_row]
    check("device_rows_for：arm64 靶只认本机那一行（不再写死 x86_64）",
          [d["device_id"] for d in device_rows_for(pool, "sdk_gphone64_arm64", "emu64a")]
          == ["d_target"],
          "旧口径在这里收 0（arm64 不在白名单）")
    check("device_rows_for：同型号但不同 codename（别的 AVD 残渣）不收",
          "d_leftover" not in {d["device_id"] for d in device_rows_for(pool, "sdk_gphone64_arm64", "emu64a")})
    check("device_rows_for：x86_64 行不再被同型号盲收",
          device_rows_for(pool, "sdk_gphone64_arm64", "emu64a") != [x86_other]
          and x86_other not in device_rows_for(pool, "sdk_gphone64_arm64", "emu64a"))
    check("device_rows_for：真机/legacy 行永不收（只认本靶的 device 行）",
          device_rows_for(pool, "sdk_gphone64_arm64", "emu64a")
          == [arm_target])
    check("device_rows_for：网关的键是 name 不是 device_name（旧死分支）",
          device_rows_for([{"kind": "device", "platform": "android",
                            "model": "sdk_gphone64_arm64", "device_name": "emu64a"}],
                          "sdk_gphone64_arm64", "emu64a") == [])

    # ---- minted_rows：本轮配对 mint 的那一行（M-997，2026-12-14 run e98a） -----------------
    # 重新配对时同一台靶会有两行同 model+codename 的行（旧凭据行被冷启动刷新 + 新 mint 行），
    # 只认「先前快照里没有」的那一个 device_id。
    old_row = {"device_id": "d_old", "kind": "device", "platform": "android",
               "model": "sdk_gphone64_arm64", "name": "emu64a"}
    new_row = {"device_id": "d_new", "kind": "device", "platform": "android",
               "model": "sdk_gphone64_arm64", "name": "emu64a"}
    two_rows = [old_row, new_row]
    check("minted_rows：同 model+codename 两行只认配对 mint 的那一行",
          [d["device_id"] for d in minted_rows(device_rows_for(two_rows, "sdk_gphone64_arm64", "emu64a"),
                                               {"d_old"})] == ["d_new"],
          "旧口径在这里收 2（旧凭据行 + 新 mint 行）")
    check("minted_rows：新行两行都不在快照 → 两行都在（不真空通过）",
          len(minted_rows(two_rows, set())) == 2)
    check("minted_rows：两行都在快照 → 空（本轮没 mint 出匹配行）",
          minted_rows(two_rows, {"d_old", "d_new"}) == [])

    # ---- settle_header_count：三条「计数格」不再跨时刻比对（V-395 同族，run 20261216-130939-c773）--
    # 页数（App 对 /api/v1/devices 的快照）与网关数（夹具现读）都是活计数；共享 staging 上下线会差 1
    # （301 vs 302，同树同靶另一次 20261216-115825-e578 是绿的）。helper 只把两个活读数读到同一时刻，
    # 判定仍归原断言（相等=绿）。下面三种返回值锁住契约：收敛、到点仍不等不掩盖、组头读不到不读成 0。
    frames = [("Devices · 1 connected", 2), ("Devices · 2 connected", 2)]
    idx = {"i": 0}

    def _page():
        return frames[min(idx["i"], len(frames) - 1)][0]

    def _server():
        r = {"count": frames[min(idx["i"], len(frames) - 1)][1]}
        idx["i"] += 1
        return r

    text, n, body = settle_header_count(_page, _server, seconds=0.05, period=0.02)
    check("settle_header_count：页 1/网关 2 下一读收敛到一致 → 返回相等的两个读数",
          n == int(body["count"]) == 2, f"页 {n} / 服务端 {body['count']}")

    _t2, n2, b2 = settle_header_count(lambda: "Devices · 301 connected",
                                      lambda: {"count": 302}, seconds=0.0, period=0.0)
    check("settle_header_count：到点仍不等 → 原样返回最后一次读数（不给真缺陷放行）",
          n2 == 301 and int(b2["count"]) == 302, f"页 {n2} / 服务端 {b2['count']}")

    _t3, n3, b3 = settle_header_count(lambda: "Connected devices",
                                      lambda: {}, seconds=0.0, period=0.0)
    check("settle_header_count：组头读不到（None）也算不相等 → 判红（不把它读成 0）",
          n3 is None and int((b3 or {}).get("count") or 0) == 0, f"页 {n3} / 服务端 0")

    print(f"\n{sum(results)}/{len(results)} passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(selftest())
    try:
        code = main()
    except Exception:
        import traceback
        traceback.print_exc()
        code = 1
    finally:
        cleanup()
    sys.exit(code)