#!/usr/bin/env python3
"""Device check: 收藏夹里发**附件**消息必失败（A-501）。

Owner 报（2026-11-29）：收藏夹（M-441 网关侧 / M-442 两端 UI）里发附件消息必失败。M-441/M-442
当时只有肉眼验收、没有任何判据，所以缺陷漏出。本门禁就是那条缺失的判据。

判据走**真实用户路径**，只认读数、不看 Toast：

  普通会话对照组：种一个一次性 node/profile（节点桩在线）→ 打开会话 → 用系统相册选一张种子图 →
                  发送 → 断言**网关权威库**里出现一条 direction=app 且带附件的行。对照组证明
                  「开会话 / 附图 / 发送」这套夹具本身是通的。
  收藏夹：        打开收藏夹会话（坐标从 `/api/v1/manifest` 的 `favorites` 读，不硬编码）→ 同样附图
                  发送 → 断言网关里出现一条 direction=app 且带附件的行。

为什么要对照组：只有「对照组绿、收藏夹红」才能把收藏夹的缺陷与「夹具/靶坏了」分开 —— 否则收藏夹红
也可能是相册没弹、靶没就绪、链路断了。对照组红时本门禁如实报环境类红，不把收藏夹判成产品红。

前置（M-471，**不是断言**）：靶上 App 必须与网关**握手成功**（日志 `linked (hello.ack)`）——未配对/
未链接的靶上发送一律以 `link not configured`（`Link.api == null`）失败，对照组与收藏夹的附件行都
落不进网关权威库，旧版把这种**夹具/环境未就绪**读成产品红（"favorites: app attachment row landed …"。
实测默认靶 m1-avd 是未配对桩包、logcat 六连 `link not configured`）。握手不出按 runner 约定 SKIP(77)
交回，不判产品红（同 device_attachment_save / device_catchup_poll / device_chat_dates）。断言本身
一格未改 —— 链接上了照跑。

读数都来自网关库（`/api/v1/messages` 的 `attachments`），不看气泡像素、不看 Toast：附件链路上真正
会坏的地方（上传没到、media_id 没解析、网关丢了附件字段）界面都可能看不出来。

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_favorites_attachment_send.py

需要 staging 网关（:9890）+ 靶上 App 指向 staging；用一次性 node/profile，跑完删自己的行（收藏夹只
删本 run 的附件名匹配行，绝不动 owner 的其它收藏）。
"""

from __future__ import annotations

import asyncio
import json
import os
import struct
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import zlib
from pathlib import Path

# 被测树 / 完整检出（解释器兜底用；同 device_bubble_menu / device_attachment_save 口径）。
REPO = Path(__file__).resolve().parents[2]
SRC_REPO = Path(os.environ.get("HERMESLINK_SRC_REPO") or (Path.home() / "hermes_space" / "hermeslink"))


def _deps_ok(python: str) -> bool:
    """本解释器能否导入本道需要的全部第三方？（种子的 aiohttp + 清理用的 asyncpg）"""
    try:
        return subprocess.run([python, "-c", "import aiohttp, asyncpg"],
                              capture_output=True, timeout=90).returncode == 0
    except Exception:
        return False


def _bootstrap() -> None:
    """按需 re-exec 到能 `import aiohttp, asyncpg` 的解释器，无论我们是怎么被拉起来的。

    标准设备壳（device_gate_shell.sh）在被测树没有 `.venv` 时回退 `command -v python3`；lane 工位 /
    沙箱没有 `.venv`，系统 python3 缺 aiohttp ⇒ 本体在 `import aiohttp` 处即崩（假产品红，账本落成裸
    `fails=1`）。同类/同修：device_bubble_menu（M-810）/ device_attachment_save（M-809）/
    device_chat_dates（M-812）/ device_catchup_poll（M-811）/ device_composer_typing（M-813）。
    """
    if _deps_ok(sys.executable):
        return
    if os.environ.get("HERMESLINK_FAV_ATTACH_BOOTSTRAPPED") == "1":
        return  # 已经 re-exec 过一次 —— 绝不循环
    me = os.path.abspath(sys.executable)
    for cand in (REPO / ".venv" / "bin" / "python", SRC_REPO / ".venv" / "bin" / "python"):
        if not cand.exists() or os.path.abspath(str(cand)) == me:
            continue
        if not _deps_ok(str(cand)):
            continue
        env = dict(os.environ, HERMESLINK_FAV_ATTACH_BOOTSTRAPPED="1")
        env.pop("PYTHONPATH", None)  # 继承来的 PYTHONPATH 会把树解析错
        sys.stderr.write(f"device_favorites_attachment_send: {sys.executable} lacks aiohttp/asyncpg — "
                         f"re-exec under {cand}\n")
        sys.stderr.flush()
        os.execve(str(cand), [str(cand), "-u", str(Path(__file__).resolve()), *sys.argv[1:]], env)


_bootstrap()

try:
    import aiohttp  # noqa: E402
except Exception as exc:  # noqa: BLE001 — 缺依赖 = 夹具/工具未就绪，不判产品红
    # 标准壳（device_gate_shell.sh）认「带理由的 SKIP（runner 约定 exit 77）」为 skip、不当红：
    # 打 SKIP 行 + exit 77 即绿（**不**打 `fails=`，否则壳会按 rc=77 兜底成 FAIL）。
    print(f"SKIP  device_favorites_attachment_send: 缺运行依赖（aiohttp/asyncpg：{exc}）—— 夹具/工具"
          "未就绪，不判产品红（先给被测树接上 .venv）", flush=True)
    sys.exit(77)

import devhost  # noqa: E402
import device_ui as ui  # noqa: E402

BASE = os.environ.get("HERMESLINK_GW_BASE", "http://127.0.0.1:9890")
PKG = "cd.hermes.hermeslink"
RUN = str(int(time.time()))
NODE = f"favctl-node-{RUN}"
PROFILE = f"favctl-{RUN}"
# 种子图文件名带 RUN：对照组按 node 清理；收藏夹按这个名字精确删本 run 的行。
CTL_PICK = f"favctl-{RUN}.png"
FAV_PICK = f"favfa-{RUN}.png"
CYAN = (0, 200, 255)

results: list[bool] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def token() -> str:
    return devhost.env_value("HERMESLINK_APP_TOKEN")


def adb(*args: str, timeout: int = 90) -> str:
    return devhost.shell("adb " + " ".join(args), timeout).strip()


def dev(*args: str, timeout: int = 90) -> str:
    cmd = " ".join(f'"{a}"' if " " in a else a for a in args)
    return devhost.run(f"cd /tmp && python3 emu_ui.py {cmd}", timeout).stdout.strip()


def screen() -> list[str]:
    return [t for t in dev("dump").splitlines() if t.strip()]


def wait_screen(pred, timeout: float, what: str) -> tuple[bool, list[str]]:
    end = time.time() + timeout
    rows: list[str] = []
    while time.time() < end:
        rows = screen()
        if pred(rows):
            return True, rows
        time.sleep(1.5)
    print(f"    (timed out after {timeout:.0f}s waiting for {what})", flush=True)
    return False, rows


def wait_for(pred, timeout: float, step: float = 2.0):
    end = time.time() + timeout
    detail = ""
    while time.time() < end:
        ok, detail = pred()
        if ok:
            return True, detail
        time.sleep(step)
    return False, detail


async def app_linked(timeout: float = 45.0) -> bool:
    """前置（M-471，**不是断言**）：靶上 App 与网关**真正握手成功**（日志 `linked (hello.ack)`）。

    本道的两组断言都要求 App **已配对并握手成功**（且指向 staging）：只有这时发送才会真的走到网关。
    未配对（冷启停在设置页、`Link.api == null`）时发送一律以 `link not configured` 失败，对照组与
    收藏夹的附件行都落不出 —— 旧版把这种**夹具/环境未就绪**读成产品红。只认握手完成的
    `linked (hello.ack)`：拨号期的 `endpoint …` 行不算连上（网关不可达时照样打）。SKIP(77) 交回
    （同 device_attachment_save / device_catchup_poll / device_chat_dates）。
    """
    end = time.time() + timeout
    while True:
        logs = ui.adb("logcat", "-d", "-s", "HermesLink:V")
        if "linked (hello.ack)" in (logs or ""):
            return True
        if time.time() >= end:
            return False
        await asyncio.sleep(2.0)


def png(w: int, h: int, rgb) -> bytes:
    raw = b"".join(b"\x00" + bytes(rgb) * w for _ in range(h))

    def chunk(tag: bytes, data: bytes) -> bytes:
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9))
            + chunk(b"IEND", b""))


def push_picker(name: str) -> None:
    """A solid-colour image the system picker can see (same trick as device_image_only_bubble)."""
    open("/tmp/fav-picker.png", "wb").write(png(240, 180, CYAN))
    assert devhost.push("/tmp/fav-picker.png", "/tmp/fav-picker.png"), "could not place the picker image"
    adb("push", "/tmp/fav-picker.png", f"/sdcard/Pictures/{name}")
    adb("shell", "am", "broadcast", "-a", "android.intent.action.MEDIA_SCANNER_SCAN_FILE",
        "-d", f"file:///sdcard/Pictures/{name}")
    time.sleep(2)


def manifest() -> dict:
    req = urllib.request.Request(BASE + "/api/v1/manifest",
                                 headers={"Authorization": f"Bearer {token()}"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read() or b"{}")


def messages(node: str, profile: str) -> list[dict]:
    req = urllib.request.Request(
        BASE + f"/api/v1/messages?node={urllib.parse.quote(node)}"
               f"&profile={urllib.parse.quote(profile)}&since_seq=0&limit=50",
        headers={"Authorization": f"Bearer {token()}"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        body = json.loads(resp.read() or b"{}")
    return body.get("messages") or body.get("rows") or []


def app_attachment_row(node: str, profile: str, name: str, since_seq: int = 0):
    """(found, detail): an app-direction row stored AFTER [since_seq] that carries an attachment.

    The attachment must be non-empty; the exact [name] is reported but not required to match. On
    the shared AVD the photo picker's newest tile can be another lane's image (measured 2026-11-29:
    `attach_and_send` picked 1000000120.png), and the property under test is "the favorites
    attachment message landed WITH its attachment". A brand-new app row carrying an attachment is
    exactly that, and the pre-fix code lands no such row at all — the dispatch fails with
    `HTTP 400 unknown media_id 'null'` and never stores the message.
    """
    try:
        rows = [r for r in messages(node, profile) if r.get("direction") == "app"]
    except Exception as exc:  # transient while the upload / gateway reassembles
        return False, f"poll error {exc}"
    fresh = [r for r in rows if (r.get("seq") or 0) > since_seq]
    for r in fresh:
        atts = r.get("attachments") or []
        if isinstance(atts, str):
            atts = json.loads(atts or "[]")
        if atts:
            names = [a.get("name") for a in atts]
            tag = " (name matched)" if any(name in (n or "") for n in names) else ""
            return True, f"seq={r.get('seq')} attachments={len(atts)} names={names}{tag}"
    return False, (f"{len(rows)} app rows, none after seq={since_seq} carrying an attachment "
                   f"(seeded as {name})")


def latest_seq(node: str, profile: str) -> int:
    try:
        return max((r.get("seq") or 0 for r in messages(node, profile)), default=0)
    except Exception:  # noqa: BLE001 - treated as "no baseline"
        return 0


async def seed_control_node(node_tok: str) -> None:
    async with aiohttp.ClientSession() as session:
        ws = await session.ws_connect(
            BASE.replace("http", "ws") + "/node",
            headers={"Authorization": f"Bearer {node_tok}"})
        await ws.send_str(json.dumps({
            "op": "hello", "protocol": 1, "node": NODE, "profiles": [PROFILE], "since_seq": 0,
        }))
        await asyncio.sleep(0.4)
        await ws.send_str(json.dumps({
            "op": "message", "target": {"profile": PROFILE}, "node": NODE,
            "text": f"favctl seed {RUN}", "msg_id": f"favctl-seed-{RUN}",
        }))
        await asyncio.sleep(0.5)
        await ws.close()


def attach_and_send(pick_name: str) -> bool:
    """Tap attach -> Photos -> pick the newest photo -> Add -> Send. Returns whether Send was tapped.

    Mirrors device_image_only_bubble's proven flow (same picker, same labels). Staging is reported
    only as an observation — the authoritative verdict is the gateway row — because a flaky dump can
    miss the freshly-staged thumbnail even when staging succeeded (measured 2026-11-29).
    """
    dev("desc", "Attach image")
    time.sleep(1.0)
    dev("tap", "Photos")
    time.sleep(4.0)
    # The picker lists newest first; our freshly-scanned seed is the first tile.
    for _ in range(6):
        if dev("desc-contains", "Photo taken on") == "tapped":
            break
        time.sleep(1.0)
    time.sleep(2.5)
    for label in ("Add (", "Add", "Done", "Insert"):
        if dev("tap", label) == "tapped" or dev("tap-contains", label) == "tapped":
            break
    time.sleep(2.5)
    print(f"    attach: staged_seen={pick_name in ' | '.join(screen())} pick={pick_name}", flush=True)
    return dev("desc", "Send") == "tapped"


def chat_open_logged(node: str, profile: str) -> bool:
    """Did the App itself log 'chat open node=<node> profile=<profile>' since the last clear?

    The composer alone is not proof: on this shared AVD the App can be sitting in ANOTHER chat
    (another lane's fixture) with a composer up, and a deep link that does not navigate would then
    be read as "the probe chat opened" — a false green (measured 2026-11-29: control reported the
    `dp-*` chat as open). The App logs the (node, profile) it actually opened (ChatScreen), so ask it.
    """
    out = ui.adb("logcat", "-d", "-s", "HermesLink:V")
    return f"chat open node={node} profile={profile}" in out


def open_chat(node: str, profile: str) -> tuple[bool, list[str]]:
    """Cold-start the app deep-linked into (node, profile); prove THAT chat + composer are up.

    Retries the deep link: on the heavily loaded/long-running AVD an `am start -S` occasionally
    lands on the list instead of the chat (measured 2026-11-29), which must not be read as a
    product defect. `chat_open_logged` is the identity check, not just "a composer is on screen".
    """
    seen: list[str] = []
    for attempt in range(1, 4):
        ui.adb("shell", "am", "force-stop", PKG)
        # A leftover system photo picker (a DIFFERENT package/activity) survives the app's
        # force-stop and sits on top, so the deep link opens behind it and the composer never
        # shows (measured 2026-11-29). Close it (and any keyguard shade) before the deep link.
        ui.adb("shell", "am", "force-stop", "com.google.android.providers.media.module")
        for _ in range(2):
            adb("shell", "input", "keyevent", "KEYCODE_BACK")
            time.sleep(0.4)
        time.sleep(1.0)
        ui.adb("logcat", "-c")
        adb("shell", "am", "start", "-S", "-n", f"{PKG}/.MainActivity",
            "--es", "hl_open_profile", profile, "--es", "hl_open_node", node)
        time.sleep(2.0)
        adb("shell", "input", "keyevent", "KEYCODE_WAKEUP")
        adb("shell", "wm", "dismiss-keyguard")
        end = time.time() + 45
        while time.time() < end:
            seen = screen()
            if chat_open_logged(node, profile) and \
                    any("Attach image" in t for t in seen) and any("Send" in t for t in seen):
                return True, seen
            time.sleep(1.5)
        print(f"    (open attempt {attempt}/3: {node}/{profile} composer not up, retrying)", flush=True)
    return False, seen


def open_control_chat() -> tuple[bool, list[str]]:
    """Open the freshly-seeded control chat the proven way (device_image_only_bubble): start the app,
    refresh contacts, then pick the profile from the New-conversation directory.

    The deep link works for favorites but was flaky for a just-seeded node on this loaded AVD
    (measured 2026-11-29: 3/3 deep-link opens landed on the list). `chat_open_logged` still proves
    it is the right chat, not merely "a composer is on screen".
    """
    seen: list[str] = []
    for _ in range(2):
        dev("force-stop")
        ui.adb("logcat", "-c")
        dev("start")
        time.sleep(2.5)
        dev("desc", "Refresh")
        time.sleep(2.5)
        dev("desc", "New conversation")
        dev("tap-contains", PROFILE)
        end = time.time() + 30
        while time.time() < end:
            seen = screen()
            if chat_open_logged(NODE, PROFILE) and "Attach image" in " | ".join(seen):
                return True, seen
            time.sleep(1.5)
    return False, seen


async def control_group() -> bool:
    """Run the normal-conversation control; True only when its attachment actually landed."""
    tok = devhost.node_credential(NODE)
    await seed_control_node(tok)
    # Use the same deep link as the favorites case: the "New conversation" directory lists the
    # NODE ("favctl-node-<RUN>"), so tapping the PROFILE name missed it and left the sheet up
    # (measured 2026-11-29). The deep link opens by (node, profile) directly.
    opened, seen = open_chat(NODE, PROFILE)
    check("control: normal conversation opens with a composer", opened, " | ".join(seen)[:140])
    if not opened:
        print("    control could not even open — 夹具/环境红，收藏夹结论不成立", flush=True)
        return False
    # Push the seed picture LAST — after the chat is open — so it is the picker's newest tile.
    # Pushing before open let a concurrent gate's screenshot outrank it (measured 2026-11-29).
    push_picker(CTL_PICK)
    base = latest_seq(NODE, PROFILE)
    if not attach_and_send(CTL_PICK):
        check("control: the message is sent after picking", False, "Send not tapped")
        return False
    landed, detail = wait_for(lambda: app_attachment_row(NODE, PROFILE, CTL_PICK, base), 200)
    check("control: app attachment row landed in the gateway WITH an attachment", landed, detail)
    return landed


async def favorites_case(fav_node: str, fav_profile: str, control_ok: bool) -> None:
    opened, seen = open_chat(fav_node, fav_profile)
    check("favorites: the favorites conversation opens with a composer", opened,
          " | ".join(seen)[:140])
    if not opened:
        return
    push_picker(FAV_PICK)
    base = latest_seq(fav_node, fav_profile)
    if not attach_and_send(FAV_PICK):
        check("favorites: the message is sent after picking", False, "Send not tapped")
        if not control_ok:
            print("    （对照组也没成 —— 这条不是收藏夹产品红，是夹具/环境红）", flush=True)
        return
    landed, detail = wait_for(lambda: app_attachment_row(fav_node, fav_profile, FAV_PICK, base), 200)
    check("favorites: app attachment row landed in the gateway WITH an attachment", landed, detail)
    if not landed and not control_ok:
        print("    （对照组也没成 —— 这条不是收藏夹产品红，是夹具/环境红）", flush=True)


async def cleanup_control() -> None:
    import asyncpg
    conn = await asyncpg.connect(devhost.db_url())
    try:
        await conn.execute("DELETE FROM messages WHERE node_id = $1", NODE)
        await conn.execute("DELETE FROM profiles WHERE node_id = $1", NODE)
        await conn.execute("DELETE FROM nodes WHERE node_id = $1", NODE)
    finally:
        await conn.close()


async def cleanup_favorites(fav_node: str, fav_profile: str) -> None:
    """Delete ONLY this run's favorites rows (matched by the run's attachment name), never owner data."""
    import asyncpg
    conn = await asyncpg.connect(devhost.db_url())
    try:
        status = await conn.execute(
            "DELETE FROM messages WHERE node_id = $1 AND profile = $2 AND attachments::text LIKE $3",
            fav_node, fav_profile, f"%{FAV_PICK}%")
        print(f"cleanup: favorites rows for {FAV_PICK}: {status}")
    finally:
        await conn.close()


async def main() -> int:
    if not devhost.require_app_installed():
        return 1
    if not devhost.require_gateway_env():
        return 1
    # 前置（M-471，**不是断言**）：未配对/未链接的靶上，App 发送一律 `link not configured` 失败，对照组
    # 与收藏夹的附件行都落不进网关权威库。先冷启把「App 与网关握手成功」等出来；等不出（未配对 /
    # 网关不可达）就按 runner 约定 SKIP(77) 交回 —— 这层夹具/环境未就绪不判产品红（断言一格未动，
    # 链接上了照跑）。实测默认靶 m1-avd 是未配对桩包（`pm path` 有包、无 endpoint、logcat 六连
    # `link not configured`），正是本单在红的读数来源。
    ui.adb("shell", "am", "force-stop", PKG)
    ui.adb("logcat", "-c")  # 干净日志窗口：只认本次冷启后握手完成的 `linked (hello.ack)`
    ui.adb("shell", "am", "start", "-n", f"{PKG}/.MainActivity")
    if not await app_linked():
        print("SKIP  device_favorites_attachment_send: 靶上 App 未连上网关（未配对/未链接）：冷启后 45s 内"
              "日志里没有 `linked (hello.ack)` —— 对照组与收藏夹的附件行都落不进网关，本道判不了，"
              "属夹具/环境未就绪，不判产品红（先 prepare_device 重配靶）", flush=True)
        return 77
    try:
        fav = (manifest().get("favorites") or {})
    except Exception as exc:
        print(f"!! fixture: cannot read /api/v1/manifest favorites: {exc}")
        return 1
    fav_node = str(fav.get("node") or "").strip()
    fav_profile = str(fav.get("profile") or "").strip()
    check("the gateway declares a favorites session (manifest.favorites)", bool(fav_node and fav_profile),
          f"{fav_node}/{fav_profile} title={fav.get('title')!r} — 缺了是夹具/网关前置，不是产品缺陷")
    if not fav_node or not fav_profile:
        return 1

    try:
        control_ok = await control_group()
        await favorites_case(fav_node, fav_profile, control_ok)
    finally:
        try:
            await cleanup_control()
        except Exception as exc:
            print(f"cleanup control failed (ignored): {exc}")
        try:
            await cleanup_favorites(fav_node, fav_profile)
        except Exception as exc:
            print(f"cleanup favorites failed (ignored): {exc}")

    bad = results.count(False)
    print(f"\n{len(results) - bad}/{len(results)} passed")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
