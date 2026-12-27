#!/usr/bin/env python3
"""Device check: 非图片附件能按**用户选的落点**存出来（SAF ACTION_CREATE_DOCUMENT）。

用户的原话是"附件只能打开，打开也还是拿不到"：打开 = 下到 App 私有 cacheDir，未 root 的文件管理器
看不见，所以除图片（走 MediaStore 进相册）之外，用户拿不到任何附件。修法是文件行尾一个看得见的
"⤓"：点它 → 系统文件选择器 → 用户自己选落点 → 拷完给一条 Toast 回执。

这道门禁走完整用户路径，并且只认设备上的字节：

    种子一个 zip（经网关真实下发）→ 打开会话 → 点 ⤓ → 在系统选择器里确认落点是 Downloads →
    SAVE → 把落盘文件的 sha256 与种子字节比较。

Toast 说"已保存"不算读数：这条链路上真正会坏的地方（下载失败、URI 权限没拿到、只拷了一半）
Toast 全都可能报成功或根本没弹。所以断言只看文件与哈希。

前置（M-471/M-813，**不是断言**）：靶上 App 必须与网关握手成功（日志 `linked (hello.ack)`），否则种子
附件消息同步不进屏、探针会话开不起来 —— 未配对/未链接时按 runner 约定 SKIP(77) 交回（同
device_composer_typing / device_catchup_poll / device_chat_dates），不把夹具/环境未就绪读成产品红
（"attachment message renders in the chat"）。断言本身一格未改。

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_attachment_save.py

需要 hermeslink-gw staging（:9890）在跑；用一次性 node/profile，跑完删干净。
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import os
import subprocess
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent          # <repo>/gw/tests
GW = HERE.parent                                 # <repo>/gw
REPO = GW.parent                                 # <repo>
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

    设备壳取**被测树** `.venv`，缺了回退 `command -v python3`；lane 工位 / 沙箱没有 `.venv`，
    回退的系统 python3 缺 aiohttp 时本体以 `ModuleNotFoundError` 秒败 —— 一道形如产品红、实为
    启动解释器的假红（2026-12-09 工位 run 20261209-234244-57c6：13.9s `fails=1`）。同类/同修：
    device_catchup_poll（M-811）/ device_chat_dates / device_choice_card / device_client_at_order（M-812）。
    """
    if _deps_ok(sys.executable):
        return
    if os.environ.get("HERMESLINK_ATTACHMENT_SAVE_BOOTSTRAPPED") == "1":
        return  # 已经 re-exec 过一次 —— 绝不循环
    me = os.path.abspath(sys.executable)
    for cand in (VENV_PY, SRC_REPO / ".venv" / "bin" / "python"):
        if not cand.exists() or os.path.abspath(str(cand)) == me:
            continue
        if not _deps_ok(str(cand)):
            continue
        env = dict(os.environ, HERMESLINK_ATTACHMENT_SAVE_BOOTSTRAPPED="1")
        env.pop("PYTHONPATH", None)  # 继承来的 PYTHONPATH 会把树解析错
        sys.stderr.write(f"device_attachment_save: {sys.executable} lacks aiohttp/asyncpg — "
                         f"re-exec under {cand}\n")
        sys.stderr.flush()
        os.execve(str(cand), [str(cand), "-u", str(Path(__file__).resolve()), *sys.argv[1:]], env)


_bootstrap()

import aiohttp
import asyncpg
import devhost

BASE = os.environ.get("HERMESLINK_GW_BASE", "http://127.0.0.1:9890")
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
PKG = "cd.hermes.hermeslink"
RUN = str(int(time.time()))
NODE = f"save-node-{RUN}"
PROFILE = f"save-{RUN}"
NAME = f"hl-save-{RUN}.zip"
DEST = f"/sdcard/Download/{NAME}"

results: list[bool] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f" — {detail}" if detail else ""), flush=True)


def tokens() -> dict:
    """网关配置：env 文件优先、进程环境兜底（`devhost.env_value`，A-503/M-521 族）。

    旧版直读 `/home/user/.hermes/hermeslink-gw-staging.env`：宿主/沙箱上该文件不可读时在
    `read_text` 里 `FileNotFoundError`，**跑在任何断言之前** —— 既非产品失败也非断言失败，只是
    「夹具建不起来」，hlopd 只能兜底记 `fails=1`，读起来像产品红（同 device_catchup_poll /
    device_chat_dates 的修复）。
    """
    return {k: devhost.env_value(k)
            for k in ("HERMESLINK_APP_TOKEN", "HERMESLINK_DB_URL")}


def adb(*args: str, timeout: int = 90) -> str:
    return devhost.shell("adb " + " ".join(args), timeout).strip()


def dev(*args: str, timeout: int = 90) -> str:
    cmd = " ".join(f'"{a}"' if " " in a else a for a in args)
    return devhost.run(f'cd /tmp && python3 emu_ui.py {cmd}', timeout).stdout.strip()


def screen() -> list[str]:
    return [t for t in dev("dump").splitlines() if t.strip()]


def wait_screen(pred, timeout: float, what: str) -> tuple[bool, list[str]]:
    """Poll the dump until pred(rows) — Compose composes, the download runs, then the picker animates."""
    deadline = time.time() + timeout
    rows: list[str] = []
    while time.time() < deadline:
        rows = screen()
        if pred(rows):
            return True, rows
        time.sleep(1.0)
    print(f"    (timed out after {timeout:.0f}s waiting for {what})")
    return False, rows


async def app_linked(timeout: float = 45.0) -> bool:
    """前置（M-471/M-813，**不是断言**）：靶上 App 与网关**真正握手成功**（日志 `linked (hello.ack)`）。

    本道要经网关真下发一条带附件的消息、再在 App 里看到它；只有 App **已配对并握手成功**（且指向
    staging）这条消息才同步得进屏。未配对（冷启停在设置页）/ 网关不可达时，旧版把这种**夹具/环境
    未就绪**读成看起来像产品缺陷的 FAIL（"attachment message renders in the chat"）。只认握手完成的
    `linked (hello.ack)`：拨号期的 `endpoint …` 行不算连上（网关不可达时照样打）。SKIP(77) 交回
    （同 device_composer_typing / device_chat_dates / device_catchup_poll）。
    """
    deadline = time.time() + timeout
    while True:
        log = adb("logcat", "-d", "-s", "HermesLink:V")
        if "linked (hello.ack)" in (log or ""):
            return True
        if time.time() >= deadline:
            return False
        await asyncio.sleep(2.0)


def fixture() -> bytes:
    """A zip whose bytes differ every run (same media id twice serves a stale fetch)."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("readme.txt", f"hermeslink save gate {RUN}\n")
        z.writestr("payload/data.bin", bytes(range(256)) * 8)
    return buf.getvalue()


def upload(token: str, body: bytes) -> str:
    req = urllib.request.Request(
        BASE + "/api/v1/media", data=body,
        headers={
            "Authorization": f"Bearer {token}",
            "X-SHA256": hashlib.sha256(body).hexdigest(),
            "X-Filename": NAME,
            "Content-Type": "application/zip",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read())["media_id"]


async def node_send(node_tok: str, media_id: str, text: str) -> None:
    async with aiohttp.ClientSession() as session:
        ws = await session.ws_connect(
            BASE.replace("http", "ws") + "/node",
            headers={"Authorization": f"Bearer {node_tok}"},
        )
        await ws.send_str(json.dumps({
            "op": "hello", "protocol": 1, "node": NODE,
            "profiles": [PROFILE], "since_seq": 0,
        }))
        await asyncio.sleep(0.3)
        await ws.send_str(json.dumps({
            "op": "message", "target": {"profile": PROFILE},
            "msg_id": f"save-{RUN}", "text": text,
            "attachments": [{"media_id": media_id}],
        }))
        await asyncio.sleep(0.5)
        await ws.close()


def sha256_device(path: str) -> tuple[str, str]:
    out = adb("shell", f"sha256sum {path} 2>/dev/null").strip()
    if not out:
        return "", ""
    parts = out.split()
    return parts[0], (parts[1] if len(parts) > 1 else "")


async def main() -> int:
    env = tokens()
    app_tok = env.get("HERMESLINK_APP_TOKEN", "")
    if not app_tok:
        print("!! HERMESLINK_APP_TOKEN missing in " + str(ENV_FILE))
        return 1
    node_tok = devhost.node_credential(NODE, app_tok)
    body = fixture()
    want = hashlib.sha256(body).hexdigest()
    media_id = upload(node_tok, body)
    print(f"seeded {NAME} media={media_id} sha256={want[:16]}… ({len(body)} bytes)")

    text = f"另存为探针 {RUN}"
    await node_send(node_tok, media_id, text)

    # Deep link, not a by-name tap: a dev device accumulates probe profiles and a list tap lands on
    # the wrong row (which reads as "the row is missing" while the screenshot is the contact list).
    adb("shell", "am", "force-stop", PKG)
    adb("shell", "logcat", "-c")  # 干净日志窗口：只认本次冷启后握手完成的 `linked (hello.ack)`
    time.sleep(1.0)
    adb("shell", "am", "start", "-n", f"{PKG}/.MainActivity",
        "--es", "hl_locale", "en",
        "--es", "hl_open_profile", PROFILE, "--es", "hl_open_node", NODE)
    # hl_locale=en（device_ui.launch_app 的门禁契约，此处带 deep-link 参数故手拼同一 extra）：
    # force-stop 后是冷启动，不带它 App 落回**系统语言** —— AVD 英文所以绿，zte-real 真机中文
    # 时 App 侧文案断言逐条红（同 device_first_run / device_adaptive 的同类修复）。
    # 前置（M-471/M-813，**不是断言**）：探针附件消息同步进屏之前，先把 App 与网关的握手等出来 ——
    # 未配对（冷启停在设置页）/ 未链接时种子到不了屏，旧版把这种夹具/环境未就绪读成产品红
    # （"attachment message renders in the chat"）。同 device_composer_typing / device_catchup_poll：
    # SKIP(77) 交回，不判产品红。断言本身一格未动 —— 链接上了照跑。
    if not await app_linked():
        print("SKIP  device_attachment_save: 靶上 App 未连上网关（未配对/未链接）：冷启后 45s 内日志里"
              "没有 `linked (hello.ack)` —— 探针附件消息同步不进屏，本道判不了，属夹具/环境未就绪，"
              "不判产品红（先 prepare_device 重配靶）", flush=True)
        return await finish(env, media_id, skip=True)
    # A shade / previously-opened panel left on top would be read as "the chat" and fail every screen
    # assertion (2026-11-27 ledger: read ['Internet, T-Mobile, 3G', 'Flashlight, Off']). The deep-linked
    # activity is already under it, so closing the shade reveals it without losing the link.
    dev("close-shade")
    ok, rows = wait_screen(lambda r: text in " | ".join(r), 25, "the seeded message")
    check("attachment message renders in the chat", ok, "" if ok else f"screen={rows[:10]}")

    # The row may sit below the fold in a long chat; scroll to the bottom before hunting for ⤓.
    found, rows = wait_screen(lambda r: "⤓" in r, 3, "the save control")
    for _ in range(4):
        if found:
            break
        dev("swipe-up")
        time.sleep(0.8)
        found, rows = wait_screen(lambda r: "⤓" in r, 2, "the save control")
    check("the file row carries a visible save control (⤓)", found, "" if found else f"screen={rows[:12]}")
    if not found:
        return await finish(env, media_id)

    dev("tap", "⤓")
    ok, rows = wait_screen(lambda r: any(t in ("SAVE", "Save", "保存") for t in r), 40, "the system file picker")
    check("tapping ⤓ opens the system file picker (no storage permission asked)", ok,
          "" if ok else f"screen={rows[:12]}")

    joined = " | ".join(rows)
    check("the picker pre-fills the original file name", NAME in joined, f"name={NAME}")

    # Destination: the user's Downloads. AOSP starts the create-document dialog at Downloads; assert it
    # instead of assuming, and open the roots drawer when it is somewhere else.
    if "Downloads" not in rows:
        dev("desc", "Show roots")
        time.sleep(1.0)
        dev("tap", "Downloads")
        time.sleep(1.5)
        rows = screen()
    check("the destination root is Downloads", "Downloads" in rows, f"screen={rows[:10]}")

    save_label = next((t for t in rows if t in ("SAVE", "Save", "保存")), "SAVE")
    dev("tap", save_label)
    time.sleep(1.5)

    # ACTION_CREATE_DOCUMENT creates an empty file at SAVE and the app copies into it afterwards, so a
    # single read right after the tap measures the wrong moment. Poll for the hash, and report the
    # number the user cares about: how long the copy took.
    got, waited, path = "", 0, DEST
    for attempt in range(20):
        digest, written_path = sha256_device(f"/sdcard/Download/{NAME}")
        if digest:
            got, path = digest, written_path
            if digest == want:
                break
        time.sleep(1.0)
        waited += 1
    size = adb("shell", f"stat -c %s {path} 2>/dev/null").strip() if got else ""
    check("the file landed in Downloads with the seeded bytes (sha256)",
          got == want, f"got={got[:16]}… want={want[:16]}… size={size or '?'} after {waited}s")
    # The glob must be expanded by the DEVICE shell, not the device host: an unquoted `*` is first
    # expanded by the host (zsh on devbox), which aborts the command on no match (`no matches found`)
    # leaving stdout empty — the check then "passes" without ever looking (A-503, same class).
    check("nothing was left behind as a .part half-copy",
          devhost.shell(devhost.device_cmd(f"ls /sdcard/Download/{NAME}.part*")).strip() == "")

    return await finish(env, media_id)


async def finish(env: dict, media_id: str, skip: bool = False) -> int:
    """Remove every trace: the saved copy, the app's cache copy, the probe rows and the media blob.

    skip=True（M-471 前置未成立：靶上 App 未与网关握手）只做清理、返回 77，**不打** ✅ 成功收尾 ——
    断言一格未跑，属夹具/环境未就绪，按 runner 约定 SKIP（设备壳把 77 → skip/不计产品红，同
    device_composer_typing）。"""
    adb("shell", "rm", "-f", DEST)
    # The app's cache copy is named `<media_id>-<original name>` (Link.openAttachment keeps both).
    # Device-side glob (see above): the host shell cannot see /data/data, so an unquoted `*` here made
    # the cleanup silently no-op and the file leak into the next gate (A-503).
    devhost.shell(devhost.device_cmd(f"rm -f /data/data/{PKG}/cache/attachments/*{NAME}"))
    dev("back")
    time.sleep(1.0)
    dev("desc", "Refresh")
    try:
        await _db_cleanup(env, media_id)
    except Exception as exc:  # cleanup must not turn a green gate red
        print(f"!! cleanup: {exc}")
    if skip:
        print("cleanup done (SKIP — 夹具/环境未就绪，断言未执行)")
        return 77
    ok = all(results)
    print("\n" + ("✅ ATTACHMENT SAVE OK" if ok else "❌ FAILURES ABOVE"))
    return 0 if ok else 1


async def _db_cleanup(env: dict, media_id: str) -> None:
    conn = await asyncpg.connect(env["HERMESLINK_DB_URL"])
    try:
        await conn.execute("DELETE FROM messages WHERE node_id = $1", NODE)
        await conn.execute("DELETE FROM audit WHERE node_id = $1", NODE)
        await conn.execute("DELETE FROM profiles WHERE node_id = $1", NODE)
        await conn.execute("DELETE FROM nodes WHERE node_id = $1", NODE)
        await conn.execute("DELETE FROM media_hashes WHERE media_id = $1", media_id)
    finally:
        await conn.close()
    for suffix in ("", ".zip", ".name"):
        (devhost.media_dir() / f"{media_id}{suffix}").unlink(missing_ok=True)
    print(f"cleanup: rows, media {media_id} and the saved copy removed")


if __name__ == "__main__":
    # finish() runs via the main flow; a crash before it leaves the probe rows behind on purpose —
    # a half-cleaned fixture must not look like a product failure.
    sys.exit(asyncio.run(main()))
