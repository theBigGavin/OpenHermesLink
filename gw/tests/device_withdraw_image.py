#!/usr/bin/env python3
"""Device check: withdraw a picture message and get the picture back in the composer (§8-①).

The acceptance line is "带图撤回 → 重新编辑，图仍在输入框". That is the bug this batch fixed:
`withdraw()` used to delete the staged files, so the picture was gone while the text came back.

Drives the real system photo picker, which is why it pushes an image into MediaStore first.

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_withdraw_image.py
"""

import asyncio
import base64
import hashlib
import json
import os
import struct
import subprocess
import sys
import time
import urllib.request
import zlib
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]                    # <repo>
VENV_PY = REPO / ".venv" / "bin" / "python"
# 完整检出只作解释器兜底（同 device_stop_button / device_composer_typing 口径；不写死 /home/<user>）。
SRC_REPO = Path(os.environ.get("HERMESLINK_SRC_REPO") or (Path.home() / "hermes_space" / "hermeslink"))


def _venv_site_packages(repo: Path) -> str:
    """该检出 `.venv` 的 site-packages（aiohttp/asyncpg 的真身）。"""
    for d in sorted((repo / ".venv" / "lib").glob("python3.*/site-packages")):
        return str(d)
    return ""


VENV_SP = _venv_site_packages(REPO) or _venv_site_packages(SRC_REPO)


def _tool_python() -> str:
    """`~/.hermes/tools/python-3.*/bin/python3`（与 run_device_gates.sh 的 GATE_PYTHON 同源）。"""
    import glob as _g
    cands = sorted(_g.glob(str(Path.home() / ".hermes" / "tools" / "python-3.*" / "bin" / "python3")))
    return cands[-1] if cands else ""


def _exec_env() -> dict:
    """re-exec / 探测子进程的环境：关掉 lazy-install（AGENTS.md §6.0）。"""
    env = dict(os.environ, HERMES_DISABLE_LAZY_INSTALLS="1")
    if VENV_SP:
        env["PYTHONPATH"] = VENV_SP + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    return env


def _deps_ok(python: str) -> bool:
    """这个解释器（配合 `_exec_env` 的 PYTHONPATH）能否导入门禁需要的第三方？缺任一即需自举。"""
    import subprocess as _sp
    try:
        return _sp.run(
            [python, "-c", "import aiohttp, asyncpg"], capture_output=True, timeout=90,
            env=_exec_env(),
        ).returncode == 0
    except Exception:
        return False


def _bootstrap() -> None:
    """按需 re-exec 到一个能导入 aiohttp/asyncpg 的解释器，无论我们是怎么被拉起来的。

    设备壳（ops/checks/device_gate_shell.sh 的 device_gate_main）取被测树 `.venv`，缺了回退
    `command -v python3`；lane 工位 / 沙箱没有 `.venv`，回退的系统 python3 缺 aiohttp —— 本体以
    `ModuleNotFoundError` 秒败（一道形如产品红、实为启动解释器的假红）。候选一律配 `_exec_env()`：
    `PYTHONPATH` 指向检出 venv 的 site-packages、并关掉 lazy-install。同类/同修：device_stop_button
    （M-817）、device_composer_typing（M-813）、device_chat_dates（M-812）。
    """
    if _deps_ok(sys.executable):
        return
    if os.environ.get("HERMESLINK_WITHDRAW_IMAGE_BOOTSTRAPPED") == "1":
        return  # 已经 re-exec 过一次 —— 绝不循环
    me = os.path.abspath(sys.executable)
    cands = [VENV_PY, SRC_REPO / ".venv" / "bin" / "python"]
    _tool = _tool_python()
    if _tool:
        cands.append(Path(_tool))
    for cand in cands:
        if not cand.exists() or os.path.abspath(str(cand)) == me:
            continue
        if not _deps_ok(str(cand)):
            continue
        env = _exec_env()
        env["HERMESLINK_WITHDRAW_IMAGE_BOOTSTRAPPED"] = "1"
        sys.stderr.write(f"device_withdraw_image: {sys.executable} lacks aiohttp/asyncpg — "
                         f"re-exec under {cand} (PYTHONPATH={VENV_SP or '<none>'})\n")
        sys.stderr.flush()
        os.execve(str(cand), [str(cand), "-u", str(Path(__file__).resolve()), *sys.argv[1:]], env)


_bootstrap()

import aiohttp

import devhost
import device_ui as ui

HOST = devhost.HOST  # "" = 本机 adb；远端由 HERMESLINK_DEV_HOST 指定（见 devhost.py）
BASE = os.environ.get("HERMESLINK_GW_BASE", "http://127.0.0.1:9890")
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
RUN = str(int(time.time()))
NODE = f"wd-node-{RUN}"
PROFILE = f"wd-{RUN}"
CAPTION = f"withdraw probe {RUN}"

results = []


def check(label, ok, detail=""):
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def tokens():
    out = {}
    for line in ENV_FILE.read_text().splitlines():
        if "=" in line and line.startswith("HERMESLINK_"):
            k, v = line.split("=", 1)
            out[k] = v.strip()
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


def screen(retries: int = 3):
    """读屏行；空 dump 先重试再返回。

    机器忙（软件渲染 + 同宿主并发设备门禁）时 uiautomator 会答 "could not get idle state"、或被
    OOM 收掉，`dev("dump")` 返回空；旧写法把这次空读当成「屏幕上什么都没有」去断言（实测
    20261211-130924-c39e：读数 `screen=[]`）。先重试，只有**持续**为空才算真的空。
    """
    rows: list[str] = []
    for _ in range(max(1, retries)):
        rows = [t for t in dev("dump").splitlines() if t.strip()]
        if rows:
            return rows
        time.sleep(1.5)
    return rows


def has(needle: str) -> bool:
    return dev("has", needle) == "yes"


def png(w: int, h: int, rgb: tuple[int, int, int]) -> bytes:
    raw = b"".join(b"\x00" + bytes(rgb) * w for _ in range(h))

    def chunk(tag: bytes, data: bytes) -> bytes:
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9))
            + chunk(b"IEND", b""))


async def node_action(node_tok: str, frames: list[dict]) -> None:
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
        for frame in frames:
            await ws.send_str(json.dumps(frame))
            await asyncio.sleep(0.2)
        await asyncio.sleep(0.3)
        await ws.close()


async def main():
    env = tokens()
    # 共享 node token 在 STRICT=1 下被网关拒绝（401）；给本次一次性节点自己 mint。
    node_tok = devhost.node_credential(NODE)
    if not node_tok:
        print("!! node token missing")
        return 1

    # 1) an image the system picker can see
    open("/tmp/picker.png", "wb").write(png(240, 180, (0, 200, 255)))
    assert devhost.push("/tmp/picker.png", "/tmp/picker.png"), "could not place the picker image"
    adb("push", "/tmp/picker.png", "/sdcard/Pictures/hl-picker.png")
    adb("shell", "am", "broadcast", "-a", "android.intent.action.MEDIA_SCANNER_SCAN_FILE",
        "-d", "file:///sdcard/Pictures/hl-picker.png")
    time.sleep(2)

    # A profile only gets a contact row once it has a message — without this the chat picker has
    # nothing to tap and every later cell fails for the wrong reason.
    # This build's undo window is 5 s, and one uiautomator dump costs 2-3 s — the withdraw below
    # would always arrive after its own deadline, which reads as a product failure. Raise it
    # through the app's own settings first (the largest option), once, before the timed part.
    dev("force-stop")
    dev("start")
    time.sleep(2.0)
    # R6 moved Settings into the More tab. Tapping "Settings" straight from the chats list hit nothing,
    # the window stayed at 5 s, and every withdraw below then arrived after its own deadline — a red
    # cell that said nothing about the product. Raise it via More, and assert the raise took.
    # The app comes back to whatever screen it was left on (a previous run can leave the settings
    # dialog open), and only the chats list has the bottom nav. Walk back to it before navigating.
    # Leave whatever the previous run left behind (a settings dialog, the Settings screen, a chat).
    # Pressing Back out of Settings closes the app outright — measured: three Backs put the launcher
    # on screen and every later tap went to the wallpaper, which reads as "Settings is gone" — so a
    # back that reaches the launcher is answered by re-launching, never by another Back.
    for _ in range(6):
        scr = screen()
        if "Chats" in scr:
            break
        if any(t in scr for t in ("Gmail", "Photos", "Chrome", "YouTube")):
            dev("start")
            time.sleep(2.0)
            continue
        dev("back")
        time.sleep(1.0)
    # 等链路起来：撤回用例的种子消息经 `/node` 推送、靠 App 的 socket 下发；副标题还写着
    # "Tunnel · connecting" 时推送，App 取不到（与 device_unread_pill 同根因）。只给链路时间，
    # 断言不变。
    ui.wait_linked()
    # Verify each transition instead of sleeping a fixed time: this emulator's dump costs ~2 s, so a
    # fixed sleep reported "opened" while the tap had only highlighted the row, and the following tap
    # then landed on the More tab (measured: opened:True, picked:False for three runs).
    # 这一行现在住在 **Settings → Background delivery**（"Send undo window" 段，右侧是
    # "Undo window: N s"）。以前门禁点的是早已不存在的 More 标签 + 找 "Server URL" 文本，
    # 于是 opened/picked 恒为 False，窗口一直是 10s，后面的长按+撤回根本来不及
    # （实测 2026-11-02：settings=opened:False picked:False）。
    opened = False
    # 会话是全屏页、没有 tab 栏：先退回到列表，否则点 "Settings" 什么也不会发生
    # （实测 2026-11-02：settings=opened:False picked:False，窗口根本没改）。
    for _ in range(3):
        if "Settings" in screen() and "Chats" in screen():
            break
        dev("back")
        time.sleep(1.0)
    for _ in range(3):
        dev("tap", "Settings")
        time.sleep(1.8)
        if "Background delivery" in screen():
            opened = True
            break
    if opened:
        dev("tap", "Background delivery")
        time.sleep(2.0)
        opened = "Undo window" in screen()
    for _ in range(4):
        if "Undo window" in screen():
            break
        adb("shell", "input", "swipe", "540", "1700", "540", "800", "250")
        time.sleep(1.0)
    # 幂等：上一轮已经把窗口调到 300s 时，不必再点开选择器（点开再同一值会把页面留在 sheet 里，
    # 断言读到空列表 —— 实测 2026-11-02）。已经是 >=60s 就直接算达标。
    def current_window() -> int:
        for t in screen():
            if t.startswith("Undo window: "):
                try:
                    return int(t.split(":", 1)[1].split()[0])
                except (IndexError, ValueError):
                    return 0
        return 0

    picked = current_window() >= 60
    for _ in range(0 if picked else 3):
        if dev("tap-contains", "Undo window") != "tapped":
            time.sleep(1.2)
            continue
        time.sleep(1.5)  # the option sheet
        best = None
        for _ in range(4):
            for t in [t for t in screen() if t.startswith("Undo window: ") and t != "Undo window"]:
                try:
                    n = int(t.split(":", 1)[1].split()[0])
                except (IndexError, ValueError):
                    continue
                if best is None or n > best[0]:
                    best = (n, t)
            # 选最大的（>=60s）就够跑完"发送→长按→撤回"这一段
            if best and best[0] >= 60 and dev("tap", best[1]) == "tapped":
                picked = True
                break
            adb("shell", "input", "swipe", "540", "1600", "540", "1250", "250")
            time.sleep(1.0)
        if picked:
            break
    time.sleep(1.2)
    # 判据落在**结果**上：这一行显示的就是当前窗口值。opened 只是导航过程里的中间变量，
    # 它在动画没结束时读到 False（实测 2026-11-02：picked:True 且 now=['Undo window: 300 s']，
    # 断言却因为 opened=False 判红）。
    shown = [t for t in screen() if t.startswith("Undo window: ")]
    raised = picked and bool(shown) and int(shown[0].split(":", 1)[1].split()[0]) >= 60
    check("undo window raised before the timed part", raised,
          f"settings=opened:{opened} picked:{picked} now={shown[:3]}")
    dev("back")
    time.sleep(1.0)

    await node_action(node_tok, [{
        "op": "message", "target": {"profile": PROFILE}, "node": NODE,
        "text": "withdraw seed " + RUN, "msg_id": f"wd-seed-{RUN}",
    }])
    dev("force-stop")
    time.sleep(1.0)
    # 不要"先 start 再发深链"：App 已经在跑时那条 Intent 走的是 onNewIntent，没人处理，
    # 于是画面停在列表（实测 2026-11-02：后面每一步都在错的页面上失败）。深链必须作为
    # **启动 Intent** 一次带进去，probe 会话也要先出现在联系人里。
    dev("start")
    time.sleep(2.0)
    dev("desc", "Refresh")
    time.sleep(2.5)
    dev("force-stop")
    time.sleep(0.8)
    # Open the chat by deep link, not by tapping its name: a dev device accumulates probe chats, so a
    # by-name tap lands on whichever row now sits at that height (measured on the local emulator: the
    # dump showed the *default* chat's notices and the later long-press opened the contact-list menu
    # "Pin / Mute / Delete chat"). `hl_open_profile` is the app's own debug-only Intent path, so the
    # screen under test is the same one a user reaches.
    adb("shell", "am", "start", "-n", "cd.hermes.hermeslink/.MainActivity",
        "--es", "hl_open_profile", PROFILE, "--es", "hl_open_node", NODE)
    chat_open = False
    for _ in range(10):
        time.sleep(1.2)
        text = screen()
        # 会话打开的三个独立证据，任意一个就够（只认 profile 名时，标题写 "node · profile"
        # 或名字被省略都会误判成"没打开"，实测 2026-11-02）。
        if PROFILE in text or "Message " in text or "Attach image" in text:
            chat_open = True
            break
    check("chat opens", chat_open, f"screen={screen()[:8]}")

    # 2) attach an image through the real picker
    opened = dev("desc", "Attach image") == "tapped"
    time.sleep(0.8)
    rows = screen()
    check("attach offers Photos / Files", opened and "Photos" in rows, f"screen={rows[:8]}")
    dev("tap", "Photos")
    time.sleep(3.0)
    # The picker labels each tile "Photo taken on <date>" but the label itself is not the click
    # target — the thumbnail above it is. Tap just above the first label's top edge.
    # Grid cells expose the photo as a content-description; tapping the *label text* does nothing
    # (measured twice), the cell itself is the click target.
    tapped = dev("desc-contains", "Photo taken on") == "tapped"
    time.sleep(2.0)
    # The composer uses PickMultipleVisualMedia, so the picker is in MULTI-select mode: tapping a
    # tile only ticks it, the sheet then needs its confirm button ("Add" / "Done").
    rows = screen()
    confirmed = False
    # The confirm button carries the count ("Add (1)"), so match on the prefix, not the exact text.
    for label in ("Add (", "Add", "Done", "Insert"):
        if dev("tap-contains", label) == "tapped":
            confirmed = True
            break
    if not confirmed:
        print("picker buttons:", [t for t in rows if t.strip()][-6:])
    time.sleep(2.5)
    rows = screen()
    staged = any("hl-picker" in t for t in rows) or "✕" in rows
    check("picked image lands in the composer staging area", staged, f"screen={rows[:10]}")

    # 3) caption it and send, then withdraw inside the window.
    # Every uiautomator dump costs ~2-3 s, and this build's window is 5 s: dumps between "Send"
    # and "Withdraw" eat the budget and the refusal that follows is correct behaviour, not a bug
    # (the same trap as a UI test slow enough to miss its own deadline). So the long-press goes in
    # immediately at the newest bubble, one dump reads the menu, and the withdraw follows at once.
    dev("tap-contains", f"Message {PROFILE}")
    time.sleep(0.6)
    dev("type", CAPTION)
    time.sleep(0.5)
    dev("desc", "Send")
    time.sleep(1.0)
    # With a long window there is time to locate the pending bubble properly: long-pressing a
    # guessed coordinate missed it (the bubble sits wherever the keyboard left the list).
    coords = dev("center-of", CAPTION) if False else ""
    # 长按要落在**刚发出去的那个气泡**上。原来只认 CAPTION 文本、找不到就退到硬编码坐标
    # （700,1218），一落到空白处菜单就不出（实测 2026-11-02：窗口已是 300s，仍判红）。
    # 现在按解析后的节点找：先 CAPTION，再退到"聊天区里最靠下的那条消息"，最多试 3 次。
    def bubble_center():
        nodes = [n for n in ui.dump_nodes() if (n.get("text") or "").strip()]
        hit = [n for n in nodes if CAPTION in (n.get("text") or "")]
        if not hit:
            chat = [n for n in nodes if 280 < n["box"][1] and n["box"][3] < 2000]
            if chat:
                hit = [max(chat, key=lambda n: n["box"][3])]
        if not hit:
            return None
        x1, y1, x2, y2 = hit[0]["box"]
        return (x1 + x2) // 2, (y1 + y2) // 2

    rows = screen()
    for _ in range(3):
        spot = bubble_center()
        if not spot:
            break
        adb("shell", "input", "swipe", str(spot[0]), str(spot[1]),
            str(spot[0]), str(spot[1]), "900")
        time.sleep(1.0)
        rows = screen()
        if has("Withdraw"):
            break
    check("long-press right after send offers Withdraw", has("Withdraw"), f"screen={rows[:10]}")
    if has("Withdraw"):
        dev("tap", "Withdraw")
        snack = ""
        rows = []
        # snackbar 只活 ~4 秒，而一次 dump 就要 2–3 秒。用**单次** dump 紧采样（不套 screen() 的空读
        # 重试 —— 那会在 snackbar 动画期间因 uiautomator "not idle" 空读而 3 次重试，把一个 4s 的
        # 瞬态拖到 ~7.5s 才返回，正好错过），多采几轮直到读到正文。判据仍只认「正文含 withdrawn」。
        for _ in range(8):
            rows = [t for t in dev("dump").splitlines() if t.strip()]
            snack = next((t for t in rows if "withdrawn" in t.lower()), "")
            if snack:
                break
            time.sleep(0.3)
        check("snackbar says the message was withdrawn", bool(snack), f"snack={snack!r}")
        staged_again = any(t.lower().endswith(".png") for t in rows) or any("✕" in t for t in rows)
        check("the picture is back in the composer (the §8-① bug)", staged_again,
              f"screen={rows[:12]}")
        # The snackbar sits over the composer, so the input's own nodes only come back once it
        # has timed out — assert after it is gone, not during it.
        for _ in range(6):
            time.sleep(0.8)
            rows = screen()
            if not any("withdrawn" in t.lower() for t in rows):
                break
        check("the caption is back in the input", any(CAPTION in t for t in rows),
              f"screen={rows[:12]}")

    # Store comes from the tree under test, not a hardcoded main checkout: a lane runs this body
    # out of its worktree (a sandbox does not even mount the main worktree -> the literal
    # "/home/user/hermes_space/hermeslink/gw" raised ModuleNotFoundError). Same 口径 as
    # device_chat_dates / device_notification / device_gw_restart.
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from hermeslink_gateway.store import Store
    store = Store(env.get("HERMESLINK_DB_URL", ""))
    await store.connect()
    try:
        async with store.pool.acquire() as conn:
            await conn.execute("DELETE FROM messages WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM profiles WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM nodes WHERE node_id = $1", NODE)
        print(f"cleanup: rows for {NODE} deleted")
    finally:
        await store.close()
    dev("back")
    dev("desc", "Refresh")

    # Put the window back where the other tests expect it (10 s): this run raised it to 300 s so
    # the timed part could be driven by dumps. This restore is load-bearing — it failed silently once
    # (the settings screen was never reached) and left 300 s behind, which then made
    # device_remote_input's shade reply sit in the outbox for five minutes and report "no app row".
    # 还原也走同一路径（Settings → Background delivery）：这里以前找的是 "Send undo window"
    # 和早已不存在的 More 标签，于是还原步骤永远失败（实测 2026-11-02）。
    for _ in range(3):
        if "Settings" in screen() and "Chats" in screen():
            break
        dev("back")
        time.sleep(1.0)
    dev("tap", "Settings")
    time.sleep(1.8)
    dev("tap", "Background delivery")
    time.sleep(2.0)
    restored = False
    if dev("tap-contains", "Undo window") == "tapped":
        time.sleep(1.5)
        if dev("tap", "Undo window: 10 s") == "tapped":
            time.sleep(1.2)
            restored = any("Undo window: 10 s" in t for t in screen())
    dev("back")
    time.sleep(0.8)
    check("undo window restored to 10 s", restored,
          f"screen={[t for t in screen() if 'window' in t.lower()][:3]}")
    dev("back")

    ok = all(results)
    print("\n", "✅ WITHDRAW-WITH-IMAGE OK" if ok else "❌ FAILURES ABOVE")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
