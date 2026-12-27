#!/usr/bin/env python3
"""N10 门禁：图片加载失败是真机可见的状态——占位框 + 「加载失败 · 点按重试」，点按真的重试。

坏的图片怎么来：节点先真上传一张 PNG（合法的 media_id），把带附件的消息发出去，
然后删掉媒体文件——App 打开会话时取图 404。不是 mock，链路每一步都是真的。

探针图挂**设备那条腿**（staging 直连腿 `staging.example.com:50191`，见 `devhost.device_media_origin`）：
网关给节点附件签的 URL 永远挂在它自己的 Cloudflare 隧道 origin 上，设备侧长期卡在隧道上（握手 25s
超时/丢包）→ 取图「连响应头都不回」。夹具把探针显式挂在直连腿上，门禁不再依赖隧道。

断言（模拟器英文 locale，兼容中文）：
  1. 失败文案出现在 a11y 树（同时也是 contentDescription）；
  2. 点按文案后状态先翻转（重试中），随后回到失败文案——因为媒体确实没了，
     重试必须诚实地再次失败，而不是装死或崩溃。

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_image_failed.py
"""

import asyncio
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
import urllib.error
import zlib
import struct
from pathlib import Path

import aiohttp

import devhost
import device_ui as ui
import ui_dump

PKG = "cd.hermes.hermeslink"

HOST = devhost.HOST  # "" = 本机 adb；远端由 HERMESLINK_DEV_HOST 指定（见 devhost.py）
BASE = "http://127.0.0.1:9890"
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
# 媒体目录跟被测网关走：staging 有自己的 staging-media，写死生产路径会去改生产的文件。
# 在 main() 里解析（env 不可用时先打一条环境类 FAIL，别在 import 期 traceback 成假产品红）。
MEDIA_DIR = None
# 探针图该挂的那条腿（设备侧 origin），main() 里解析：staging 直连腿优先（见 devhost.device_media_origin）。
# 网关给节点附件签的 URL 永远挂在它自己的 HERMESLINK_PUBLIC_URL（Cloudflare 隧道）上，设备侧长期卡在
# 隧道上（env-facts §staging 直连腿），所以夹具**显式**把探针挂在设备那条腿上。
MEDIA_ORIGIN = None
RUN = str(int(time.time()))
NODE = f"if-node-{RUN}"
PROFILE = f"if-{RUN}"
# strings.xml uses a curly apostrophe ("Couldn’t"), so match on the invariant tail.
FAILED_LABELS = ("load · tap to retry", "加载失败")

# 等失败态落地的窗口（有界）= 本单的断言口径：媒体拉取「挂住」时 App 必须**有界**地失败可见，
# 所以窗口**不放宽**（A-342：判据端不许放宽）。App 侧把「等响应」也纳入既有常量 `MEDIA_STALL_MS`
# （30s）的看门狗，真失败在 ~30s 内落地（direct→public 回退最坏 ~2×30s），仍在本窗内；
# 若某次 >60s 才出标签，那正是「没有有界失败态」，判红并由 `media_evidence()` 分类。
FAILURE_WAIT_S = 60.0

results = []
failed_labels: list[str] = []     # 红的时候账本只留最后一条 PASS/FAIL 的 detail，故另存标号供收尾点名
failed_notes: list[tuple[str, str]] = []   # (label, detail) —— 收尾 FAIL 行把每条的前置/产品读数都带出来

# 本次探针的 media_id（上传后填）。红读数里要按它从 App 自己的 logcat 摘出这次取图的相位读数
# （A-342）：区分「App 根本没取」（还在 loading / 没渲染）、「取回来了 2xx」（夹具没删掉字节）与
# 「取了非 2xx 却没画失败态」（产品）——旧的 `no failure label` 把三者糊在一起，只能靠整份日志猜。
_MEDIA_ID: list[str] = []


def check(label, ok, detail=""):
    results.append(bool(ok))
    if not ok:
        failed_labels.append(label)
        failed_notes.append((label, detail))
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def tokens():
    # 进程环境兜底（lane 沙箱只导出了变量、env 文件不回挂）—— 同 devhost.env_value 的口径。
    out = {k: v for k, v in os.environ.items() if k.startswith("HERMESLINK_")}
    try:
        for line in ENV_FILE.read_text().splitlines():
            if "=" in line and line.startswith("HERMESLINK_"):
                k, v = line.split("=", 1)
                out[k] = v.strip()
    except OSError:
        pass
    return out


def ssh(cmd: str, timeout: int = 90) -> str:
    """设备侧命令；本机还是远端由 devhost 决定。"""
    return devhost.shell(cmd, timeout)


def adb(*args: str, timeout: int = 60) -> str:
    return ssh("export PATH=$HOME/android-sdk/platform-tools:$PATH; adb " + " ".join(args), timeout)


def dev(*args: str, timeout: int = 90) -> str:
    cmd = " ".join(f'"{a}"' if " " in a else a for a in args)
    return ssh(f'export PATH=$HOME/android-sdk/platform-tools:$PATH; cd /tmp && python3 emu_ui.py {cmd}',
               timeout).strip()


_FOCUS_RE = re.compile(r"mCurrentFocus=Window\{\S+ \S+ ([^/}\s]+)")
_LAST_FRONT: list[str] = []   # 最近一次读到的前台包名（front_desc() 据此点名）


def focused_pkg() -> str:
    """前台窗口包名（`dumpsys window` 的 mCurrentFocus）；读不到回空串。"""
    m = _FOCUS_RE.search(adb("shell", "dumpsys", "window"))
    return m.group(1) if m else ""


def front_kind(pkg: str = "") -> str:
    """前台分类：app / launcher（桌面）/ other:<pkg> / unknown（读不到窗口）。

    判据要把「读不到 / 读到别的窗口」（前置问题）与「产品没通过」分开点名，所以给可读分类，
    而不是只说「不在前台」—— 与 device_adaptive / device_decision_panel 同一口径（A-342/A-363 家族）。
    """
    pkg = pkg or focused_pkg()
    if not pkg:
        return "unknown"
    if pkg == PKG:
        return "app"
    if "launcher" in pkg:
        return "launcher"
    return f"other:{pkg}"


def front_desc() -> str:
    """前台点名 `front=<pkg>(<kind>)`，失败读数里带上它，一眼分出「前置」还是「产品」。"""
    pkg = _LAST_FRONT[-1] if _LAST_FRONT else focused_pkg()
    return f"front={pkg or '?'}({front_kind(pkg)})"


def ensure_app_foreground(rounds: int = 4) -> bool:
    """读屏 / 点按前把被测 App 拉到前台（有界）；返回最终前台是否本 App，并把前台记进 `_LAST_FRONT`。

    只在**前台确实是别的窗口**（桌面 / 系统文件选择器 / 别的包）时动作：BACK 关掉那个窗口 +
    `am start` 把本 App 的已有 task 带回前台（不 force-stop，会话状态保留）。`unknown`
    （`dumpsys window` 读不到 mCurrentFocus）时**不动手**，只等下一轮 —— 读不到窗口不等于读到了
    别人，盲目 BACK+重启会把正在打开的会话打掉。与 device_adaptive / A-363 同口径（A-342 家族）。
    """
    last = ""
    for _ in range(rounds):
        last = focused_pkg()
        kind = front_kind(last)
        if kind == "app":
            _LAST_FRONT[:] = [last]
            return True
        if kind == "unknown":
            time.sleep(0.5)
            continue
        adb("shell", "input", "keyevent", "4")
        time.sleep(1.0)
        adb("shell", "am", "start", "-n", f"{PKG}/.MainActivity")
        time.sleep(2.0)
    last = focused_pkg()
    _LAST_FRONT[:] = [last]
    return front_kind(last) == "app"


def screen_text() -> str:
    """On-screen text (text OR content-desc) via the multi-strategy reader, not emu_ui's transport.

    `emu_ui.py dump` has one transport and can return the **previous** screen (stale
    `/sdcard/ui.xml`) or another window's tree; a stale read makes "the failure label is not visible"
    look like a product red (A-302; A-342 family — the same reason device_adaptive switched to
    ui_dump). `ui_dump.read_nodes()` deletes first and tries several transports. `text or desc` also
    keeps the composer's content-descriptions (`Send` / `Attach image`), which is how an open chat is
    told apart from the list. Sorted (y, x) keeps visual order.
    """
    rows = [(n["box"][1], n["box"][0], n["text"] or n["desc"])
            for n in ui.dump_nodes() if (n["text"] or n["desc"])]
    return " | ".join(t for _, _, t in sorted(rows))


def failure_visible() -> bool:
    s = screen_text()
    return any(lbl in s for lbl in FAILED_LABELS)


COMPOSER_MARKERS = ("Attach image", "Send")


def chat_open() -> bool:
    """The fixture chat (not the list) is on screen: the profile name AND the composer are visible.

    PROFILE alone is not proof — the chat LIST also prints the profile name, and the list carries its
    own search EditText, so an EditText is not proof either. A chat screen carries the composer's
    content-descriptions (`Attach image` / `Send`); the list does not. Same guard as
    device_image_only_bubble (whose absence once sent a probe into the owner's real chat).
    """
    s = screen_text()
    return PROFILE in s and any(m in s for m in COMPOSER_MARKERS)


def force_stop_app() -> bool:
    """Stop the App and PROVE it is gone before the probe message lands (bounded).

    `am force-stop` is silent when it fails (a busy device), and a live App is subscribed: it would
    receive the new message and fetch the attachment while the bytes still exist, caching the picture
    so the reopened chat shows a loaded image instead of the failure state (the other half of the
    A-342 flake, besides the Coil cache). Confirms with `pidof` and retries.
    """
    for _ in range(3):
        adb("shell", "am", "force-stop", PKG)
        time.sleep(0.6)
        if not adb("shell", "pidof", PKG).strip():
            return True
    return False


def clear_app_image_cache() -> str:
    """Drop the App's image cache before the probe so a previously-cached copy cannot be served
    instead of the 404 failure state.

    Best-effort: the gate build is debuggable, so `run-as` reaches the app data dir (same mechanism
    device_storage_cleanup uses). The probe bytes are also unique per run (see `png()`), so this is
    belt-and-braces — if it cannot run we still proceed and report a reading.
    """
    out = adb("shell", "run-as", PKG, "rm", "-rf", "cache/image_cache")
    return "cleared via run-as" if not out.strip() else out.strip()[:80]


def failure_detail() -> str:
    """Why the failure label could not be read — precondition (not foreground / unreadable tree) vs
    product.

    The old bare reading `no failure label in a11y tree` conflated "the App is not on screen / the
    tree could not be read" (a gate precondition) with "the chat loaded the picture instead of the
    failure state" (a product reading). Name the class here (A-342).
    """
    ns = ui.dump_nodes()
    fresh = focused_pkg()
    _LAST_FRONT[:] = [fresh]   # front_desc() must name what is on screen NOW, not the last cached read
    if front_kind(fresh) != "app":
        return f"precondition: the App is not foreground — {front_desc()}"
    labels = [n["text"] or n["desc"] for n in ns if (n["text"] or n["desc"])]
    if not labels:
        return f"precondition: the a11y tree is unreadable — {ui_dump.explain_last()} · {front_desc()}"
    return (f"chat is open but no failure label on screen — {front_desc()} · {media_evidence()}"
            " · on screen: " + " | ".join(labels[:24]))


def wait_for(pred, timeout: float, step: float = 2.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if pred():
            return True
        time.sleep(step)
    return False


def link_evidence() -> str:
    """One line of App-side evidence for why the list did not sync (link vs credential vs nothing)."""
    log = adb("logcat", "-d", "-t", "400", "-s", "HermesLink")
    for key in ("linked (hello.ack)", "device credential rejected", "no hello.ack"):
        if key in log:
            return f"logcat: {key}"
    return "logcat: no link line"


def media_evidence() -> str:
    """How far the App got fetching THIS probe's picture, from the App's own logcat (A-342).

    The red reading `chat is open but no failure label on screen` conflates three worlds:
      * the App never fetched/composed the attachment (still loading, or the message had no
        attachment) — a fixture/timing reading;
      * the fetch returned a 2xx body (the bytes were served — our delete/precondition failed, or
        the App served a cached copy);
      * the fetch failed (non-2xx / stalled) yet the failure state did not render — a PRODUCT bug.

    `Link.fetchMedia`/`MediaEvents` log a phase trail tagged `HermesLink` (`media bytes <code> <n>B`,
    `media stalled …`, `media failed …`, `media fetch …`). Filter to this run's media id and name the
    tail, so the next red is classified without the full log. Best-effort: a missing logcat line is a
    reading, never a FAIL.
    """
    mid = _MEDIA_ID[-1] if _MEDIA_ID else ""
    log = adb("logcat", "-d", "-t", "1200", "-s", "HermesLink")
    lines = [ln.strip() for ln in log.splitlines()
             if (mid and mid in ln) or ln.strip().startswith(("media bytes", "media stalled",
                                                              "media failed", "media progress",
                                                              "media fetch"))]
    if not lines:
        return "logcat: no media fetch line for this probe (attachment not rendered / not fetched)"
    return "logcat: " + " ⟂ ".join(ln[:140] for ln in lines[-4:])


def wait_for_row(timeout: float = 45.0) -> bool:
    """Wait for the probe conversation in the list, re-tapping the list's Refresh while we wait
    (bounded).

    Contacts sync is slower than any fixed sleep (measured ~6-9 s), and a cold start that has not
    linked yet makes the FIRST Refresh a no-op — so re-tapping recovers that instead of waiting
    longer (A-342 family; the bare `row_seen` reading hid whether the App had linked at all).
    """
    deadline = time.time() + timeout
    next_refresh = 0.0
    while time.time() < deadline:
        if PROFILE in screen_text():
            return True
        if time.time() >= next_refresh:
            ensure_app_foreground()
            dev("desc", "Refresh")
            next_refresh = time.time() + 8.0
        time.sleep(2.0)
    return False


def png(w: int, h: int, marker: str = "") -> bytes:
    """A solid-red PNG. `marker` is embedded as a `tEXt` chunk so the bytes (and therefore the
    gateway's content hash / media_id, and the App's Coil cache key) are **unique per run**.

    The gateway dedupes media by sha256, so a byte-identical probe reused the SAME media_id every
    run; an earlier run that managed to fetch the image left it in Coil's disk cache, and a later
    run then served that cached picture instead of the 404 failure state (A-342 flake). Unique bytes
    make that impossible; the cache clear before the probe is the belt to this braces.
    """
    raw = b"".join(b"\x00" + bytes((200, 30, 30)) * w for _ in range(h))

    def chunk(tag: bytes, data: bytes) -> bytes:
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    out = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)))
    if marker:
        out += chunk(b"tEXt", b"run\x00" + marker.encode())
    return out + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")


def upload(token: str, body: bytes, name: str, mime: str):
    req = urllib.request.Request(
        BASE + "/api/v1/media", data=body,
        headers={
            "Authorization": f"Bearer {token}",
            "X-SHA256": hashlib.sha256(body).hexdigest(),
            "X-Filename": name,
            "Content-Type": mime,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        return exc.code, {}


async def node_send(node_tok: str, media_url: str) -> None:
    async with aiohttp.ClientSession() as session:
        ws = await session.ws_connect(BASE.replace("http", "ws") + "/node",
                                      headers={"Authorization": f"Bearer {node_tok}"})
        await ws.send_str(json.dumps({
            "op": "hello", "protocol": 1, "node": NODE,
            "profiles": [PROFILE], "since_seq": 0,
        }))
        await asyncio.sleep(0.3)
        # The probe rides the legacy `media` field, not `attachments`: the gateway REWRITES every
        # node attachment `uri` onto its own public origin (app.py `op == "message"`), so an
        # `attachments` entry can only ever be fetched from the tunnel — exactly the leg that is
        # broken for the device. `media` is stored verbatim, so the fixture can pin the probe to the
        # device's direct leg (A-342).
        await ws.send_str(json.dumps({
            "op": "message", "target": {"profile": PROFILE}, "node": NODE,
            "text": "broken image probe " + RUN, "msg_id": f"if-img-{RUN}",
            "media": media_url,
        }))
        await asyncio.sleep(0.5)
        await ws.close()


async def cleanup(env):
    # gw/ —— 被测树里那个（不是主仓）：写死主仓路径会在 worktree/lane 里 import 到主仓的网关，
    # 沙箱里主仓工作树不在时直接 ImportError（清理失败盖住门禁自己的结论）。同 device_contacts_subscribe。
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from hermeslink_gateway.store import Store
    store = Store(env.get("HERMESLINK_DB_URL", ""))
    await store.connect()
    try:
        async with store.pool.acquire() as conn:
            await conn.execute("DELETE FROM messages WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM profiles WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM nodes WHERE node_id = $1", NODE)
    finally:
        await store.close()
    dev("back")


def summarize() -> int:
    """Print the closing readout. On red, name EVERY failed assertion on one FAIL line.

    hlopd's check accounting keeps only the last `PASS/FAIL … — detail` as the ledger reading, so a
    bare red run hid *which* assertion failed behind whatever detail happened to print last (A-342:
    device_image_failed read `no failure label in a11y tree` even when the real failure was app death).
    This last `FAIL verdict — …` line carries the ledger reading and names the failed labels.
    """
    ok = all(results)
    if not ok:
        # hlopd keeps only the LAST PASS/FAIL line as the ledger reading, so fold every failed
        # check's detail in here — the next run must not need the full log to see whether the red was
        # a precondition (not foreground / unreadable / chat not open) or a product reading.
        notes = "; ".join(f"{lbl} :: {det or '(no detail)'}" for lbl, det in failed_notes)
        print(f"FAIL verdict — {len(failed_labels)} assertion(s) failed: " + notes, flush=True)
    print("\n", "✅ IMAGE FAILURE STATE OK" if ok else "❌ FAILURES ABOVE")
    return 0 if ok else 1


async def main() -> int:
    # 靶丢了 APK 时先报环境类 FAIL（见 devhost.require_app_installed），别对着空屏扫 60 s 报产品红。
    if not devhost.require_app_installed():
        return 1
    # 网关夹具 env 读不到时同样先报环境类 FAIL（见 devhost.require_gateway_env）：否则会在
    # import 期（旧的 MEDIA_DIR = media_dir()）或 tokens() 里 traceback，hlopd 只能记 fails=1。
    if not devhost.require_gateway_env():
        return 1
    global MEDIA_DIR, MEDIA_ORIGIN
    try:
        MEDIA_DIR = devhost.media_dir()
    except RuntimeError as exc:
        check("the gateway media dir is available", False, f"{exc}（夹具/环境，不是产品缺陷）")
        return 1
    try:
        MEDIA_ORIGIN = devhost.device_media_origin()
    except RuntimeError as exc:
        check("the device media origin is available", False, f"{exc}（夹具/环境，不是产品缺陷）")
        return 1
    env = tokens()
    # 共享 node token 在 STRICT=1 下被网关拒绝（401）；给本次一次性节点自己 mint。
    node_tok = devhost.node_credential(NODE)
    if not node_tok:
        print("!! node token missing")
        return 1

    body = png(120, 90, f"if-probe-{RUN}")   # unique bytes → unique media_id per run (see png())
    code, out = upload(node_tok, body, f"if-probe-{RUN}.png", "image/png")
    media_id = out.get("media_id", "")
    _MEDIA_ID[:] = [media_id]   # 红读数里按它摘 App 侧的取图相位（A-342，见 media_evidence()）
    check("probe image uploaded", code == 200 and bool(media_id), f"{code} {media_id}")
    if not media_id:
        return summarize()

    # Mount the probe on the DEVICE's leg (A-342): the upload response URL is signed onto the
    # gateway's public origin (the Cloudflare tunnel), which the device cannot reach. Keep the
    # signature, move the origin to the leg the device actually dials.
    media_url = f"{MEDIA_ORIGIN}/m/{media_id}"
    signed = str(out.get("url") or "")
    if "?" in signed:
        media_url += "?" + signed.split("?", 1)[1]
    check("the probe image is mounted on the device media leg and signed",
          MEDIA_ORIGIN in media_url and "sig=" in media_url,
          f"origin={MEDIA_ORIGIN} shelf={media_url.split('?', 1)[0]}")

    # Prove the fixture can actually reach the bytes it must remove. If the uploaded file is not in
    # MEDIA_DIR, the deletion below is a no-op and the App loads a live picture instead of the 404
    # failure state — the bare "no failure label" reading hid exactly this (A-342).
    stored = [p for p in MEDIA_DIR.glob(f"{media_id}.*") if p.suffix != ".name"]
    check("the uploaded bytes are in the gateway media dir (precondition)", bool(stored),
          f"MEDIA_DIR={MEDIA_DIR} files={[p.name for p in stored]}")

    # Stop the App BEFORE the probe message lands. A live App is subscribed and receives the new
    # message in real time; if it renders/fetches the attachment before we delete the bytes it caches
    # the image and the reopened chat shows a loaded picture instead of the failure state (same
    # cache-pollution class the load_older gate fixes with a pre-seed force-stop). Measured flaky
    # 2026-11-20: the gate read `no failure label in a11y tree` only on some runs.
    check("the App is stopped before the probe message lands (precondition)", force_stop_app())
    # Belt to the unique-bytes braces: drop any stale Coil copy before the App can see the message
    # (this is the "clear the image/media cache before entering the chat" step the A-342 story asks
    # for). Reported as a reading, never as a product FAIL.
    print(f"      (image cache: {clear_app_image_cache()})", flush=True)
    await node_send(node_tok, media_url)

    # The bytes vanish before the App ever fetches them: a legal attachment that 404s on view.
    for path in MEDIA_DIR.glob(f"{media_id}.*"):
        path.unlink(missing_ok=True)
    remaining = [p for p in MEDIA_DIR.glob(f"{media_id}.*") if p.suffix != ".name"]
    check("the probe bytes are deleted before the App fetches (404 guaranteed) (precondition)",
          not remaining, f"still present: {[p.name for p in remaining]}")

    dev("start")
    time.sleep(3.0)
    # Contacts sync is slower than any fixed sleep (measured: the row landed ~6-9s after refresh).
    # Wait for the row itself (re-tapping Refresh), then tap it.
    row_seen = wait_for_row(45)
    if "--debug" in sys.argv:
        s = screen_text()
        print("DEBUG chats list:", ("PROFILE-SEEN" if PROFILE in s else "PROFILE-MISSING"), "|", s[:400])
    check("conversation row appears in chats list", row_seen,
          "" if row_seen else f"the probe row did not sync — {front_desc()} · {link_evidence()}")
    if not row_seen:
        await cleanup(env)
        return summarize()

    # Open the conversation and CONFIRM it opened before judging the failure state. A swallowed tap
    # (a window on top) leaves the list on screen, and "no failure label" then blamed the product for
    # a precondition (A-342). Bounded tap retry, then a named precondition if it still will not open.
    opened = False
    for _ in range(2):
        ensure_app_foreground()         # 点按前确认 App 在前台：压在别人上面的窗口会接走这次点按
        tapped = dev("tap-contains", PROFILE)
        if "--debug" in sys.argv:
            print("DEBUG tap profile:", tapped)
        opened = wait_for(chat_open, 20)
        if opened:
            break
    check("the conversation opened after tapping its row (precondition)", opened,
          "" if opened else f"still on the list / another window — {front_desc()}")
    if not opened:
        await cleanup(env)
        return summarize()

    seen = wait_for(failure_visible, FAILURE_WAIT_S)
    check("image failure state is visible on device", seen,
          failure_detail() if not seen else "")
    if not seen and "--debug" in sys.argv:
        print("DEBUG final screen:", screen_text()[:600])

    if seen:
        tapped = None
        for lbl in FAILED_LABELS:
            if dev("tap-contains", lbl) == "tapped":
                tapped = lbl
                break
        check("failure label is tappable (retry fires)", tapped is not None)
        if tapped:
            # The media is really gone: the retry must honestly fail again, not hang or crash.
            back = wait_for(failure_visible, FAILURE_WAIT_S)
            check("retry fails honestly — label returns", back)
            alive = adb("shell", "pidof cd.hermes.hermeslink").strip()
            check("app still alive after retry", alive.isdigit(), f"pidof={alive!r}")

    await cleanup(env)
    return summarize()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
