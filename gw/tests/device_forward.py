#!/usr/bin/env python3
"""Device check (§13-① B): forwarding a message to another conversation.

Forwarding is "pick a conversation, send the snapshot there". The cells:

  * long-pressing a message offers Forward;
  * the picker lists the other conversations and never the one you are in;
  * the target receives the ORIGINAL text unchanged, under a marker naming where it came from;
  * the row lands as a normal app message in the target profile (same outbox path — undo window,
    offline queue and 秒传 all apply), which is what makes the agent able to answer it.

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_forward.py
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
import device_ui

HOST = devhost.HOST  # "" = 本机 adb；远端由 HERMESLINK_DEV_HOST 指定（见 devhost.py）
BASE = os.environ.get("HERMESLINK_GW_BASE", "http://127.0.0.1:9890")
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
RUN = str(int(time.time()))
NODE = f"fw-node-{RUN}"
SRC = f"fw-src-{RUN}"
DST = f"fw-dst-{RUN}"
# The snapshot must arrive byte for byte, so it carries the things a naive forward would mangle.
ORIGINAL = f"forward probe {RUN}: 《原样》 *emphasis* `code` 100% — done"
# The screen renders markdown: `*emphasis*` shows as emphasis and the backticks vanish, so a
# screen assertion has to look for the plain fragment while a store assertion uses the wire text.
PROBE = f"forward probe {RUN}"

results = []


def check(label, ok, detail=""):
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def tokens():
    """Gateway config for the fixture: the staging env file first, then the process environment.

    Reading ENV_FILE with a bare `read_text()` crashed with FileNotFoundError *before the first
    assertion* wherever the config is injected as HERMESLINK_* (or the sandbox does not mount the
    file) — the runner recorded `PASS count: 0` (fixture dead, nothing judged; run
    20261120-105206-ed24). devhost.env_value() is the suite's one source with that
    file-then-environment fallback, so use it instead of a second copy of the read (same class as
    device_diagnostics_snapshot's env(), M-517).
    """
    out = {}
    try:
        for line in ENV_FILE.read_text().splitlines():
            if "=" in line and line.startswith("HERMESLINK_"):
                k, v = line.split("=", 1)
                out[k] = v.strip()
    except OSError:
        pass
    out.setdefault("HERMESLINK_DB_URL", devhost.env_value("HERMESLINK_DB_URL"))
    return out


def ssh(cmd: str, timeout: int = 90) -> str:
    """设备侧命令；本机还是远端由 devhost 决定。"""
    return devhost.shell(cmd, timeout)


def adb(*args: str, timeout: int = 60) -> str:
    return ssh("export PATH=$HOME/android-sdk/platform-tools:$PATH; adb " + " ".join(args), timeout)


def app_linked() -> bool:
    """Is the target app actually linked to the gateway under test?

    Two same-source signals, either present means "the app reached the gateway":
      * an `endpoint …` logcat line — devhost.app_endpoint(), the same signal device_pad_three_column uses;
      * the canonical `linked (hello.ack)` line prepare_device.sh / the runbook judge "paired" by.

    Only when NEITHER is present is the app unpaired (fixture/environment → SKIP, M-471). When it IS
    linked but the source message never renders, that is a product failure, not a fixture one. The
    earlier check used the endpoint line alone, so a linked app that logged hello.ack but no endpoint
    line was misread as "unpaired" and a real product failure got masked as a SKIP.
    """
    if devhost.app_endpoint():
        return True
    logs = devhost.shell("adb logcat -d -s HermesLink:V", 45)
    return "linked (hello.ack)" in (logs or "")


def dev(*args: str, timeout: int = 120) -> str:
    cmd = " ".join(f'"{a}"' if (" " in a or ":" in a) else a for a in args)
    return ssh(f'export PATH=$HOME/android-sdk/platform-tools:$PATH; cd /tmp && python3 emu_ui.py {cmd}',
               timeout).strip()


def dump_xml() -> str:
    return ssh('export PATH=$HOME/android-sdk/platform-tools:$PATH; adb shell uiautomator dump '
               '/sdcard/f.xml >/dev/null 2>&1; adb shell cat /sdcard/f.xml')


def center_of(text: str):
    xml = dump_xml()
    m = re.search(r'text="[^"]*' + re.escape(text[:24]) + r'[^"]*"[^>]*bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', xml)
    if not m:
        return None
    x1, y1, x2, y2 = map(int, m.groups())
    return (x1 + x2) // 2, (y1 + y2) // 2


async def main():
    # 夹具 env 读不到（app token / DB 缺失）→ SKIP(77)，不判产品红：旧版 node_credential() 直接
    # RuntimeError("app token 缺失") traceback → 没有任何 PASS/FAIL 行，账本兜底记红（judged
    # nothing；M-471 禁止 —— 夹具/工具故障不许读成产品红）。与 device_list / device_adaptive /
    # device_notification 同口径（见 devhost.require_gateway_env / infra runbook staging.md）。
    if not devhost.env_value("HERMESLINK_APP_TOKEN") or not devhost.env_value("HERMESLINK_DB_URL"):
        print("SKIP  the gateway fixture env is available — 环境未配置：HERMESLINK_APP_TOKEN / "
              "HERMESLINK_DB_URL 读不到；夹具/环境未就绪，不判产品红"
              "（见 devhost.require_gateway_env / infra runbook staging.md）", flush=True)
        return 77
    env = tokens()
    # 共享 node token 在 STRICT=1 下被网关拒绝（401）；给本次一次性节点自己 mint。
    node_tok = devhost.node_credential(NODE)
    # The store comes from the tree under test, not a hardcoded path to the main repo: a lane runs
    # this body out of its worktree (and a sandbox does not even mount the main worktree -> the
    # explicit "/home/user/hermes_space/hermeslink/gw" raised ModuleNotFoundError). Same口径 as
    # device_adaptive.py / the rest of gw/tests.
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from hermeslink_gateway.store import Store

    store = Store(env.get("HERMESLINK_DB_URL", ""))
    await store.connect()
    await store.upsert_node(NODE, "test", [SRC, DST])

    try:
        async with aiohttp.ClientSession() as session:
            node = await session.ws_connect(
                BASE.replace("http", "ws") + "/node",
                headers={"Authorization": f"Bearer {node_tok}"},
            )
            await node.send_str(json.dumps({
                "op": "hello", "protocol": 1, "node": NODE,
                "profiles": [SRC, DST], "since_seq": 0,
            }))
            await asyncio.sleep(1.5)
            await node.send_str(json.dumps({
                "op": "message", "target": {"profile": SRC}, "node": NODE,
                "text": ORIGINAL, "msg_id": f"fw-src-msg-{RUN}",
            }))
            await asyncio.sleep(0.6)
            await node.send_str(json.dumps({
                "op": "message", "target": {"profile": DST}, "node": NODE,
                "text": f"dest seed {RUN}", "msg_id": f"fw-dst-seed-{RUN}",
            }))
            await asyncio.sleep(1.2)

            adb("shell", "am", "force-stop", "cd.hermes.hermeslink")
            await asyncio.sleep(1.0)
            # 干净日志窗口：下面用 App 自己的 `endpoint …` / `linked (hello.ack)` 行判「靶上客户端
            # 有没有连上网关」，旧会话残留的这两类行会把「未配对」误读成「已连接」（logcat 不随
            # pm clear 清）。两个信号二选一（见 app_linked()）：任一在 = 已连上网关。
            adb("shell", "logcat", "-c")
            adb("shell", "am", "start", "-n", "cd.hermes.hermeslink/.MainActivity",
                "--es", "hl_open_profile", SRC, "--es", "hl_open_node", NODE)
            # 冷启动首屏要走一次 REST 历史（实测可晚到 ~7s），所以按上限等消息落屏再判，不固定 6s。
            # 等不到时先分清两件事：**产品没把消息画出来** vs **靶上 App 根本没连网关（未配对/
            # 未链接）**。后者是夹具/环境（runbook devices.md 记这个靶应「已配对」/ staging），
            # 不是产品缺陷 —— 与 device_load_older 的「空屏 = 靶没就绪 → SKIP」同口径，记 SKIP
            # 不计红（M-471：夹具/工具故障不许读成产品红）。
            screen = ""
            deadline = time.time() + 20.0
            while time.time() < deadline:
                screen = " | ".join(t for t in dev("dump").splitlines() if t.strip())
                if PROBE in screen:
                    break
                await asyncio.sleep(1.5)
            if PROBE not in screen:
                if not app_linked():
                    print("SKIP  the source chat opened with the message on screen — "
                          "靶上 App 未连上网关（未配对 / 未链接）：设备日志里既无 `endpoint …` "
                          "行也无 `linked (hello.ack)`；属夹具/环境未就绪，不判产品红 "
                          f"screen={screen[:160]}", flush=True)
                    return 77
                check("the source chat opened with the message on screen", False,
                      f"message not visible screen={screen[:200]}")
                return 1

            spot = center_of(PROBE)
            if not spot:
                check("the message can be located for a long-press", False, "no bounds")
                return 1
            x, y = spot
            device_ui.long_press(x, y)
            await asyncio.sleep(1.2)
            rows = dev("dump").splitlines()
            check("long-press offers Forward", any("Forward" in t for t in rows), f"menu={rows[:8]}")

            dev("tap", "Forward")
            await asyncio.sleep(1.5)
            rows = dev("dump").splitlines()
            listed = [t for t in rows if t.strip() == DST]
            check("the picker lists the other conversation", bool(listed), f"picker={rows[:12]}")
            check("the picker never offers the chat you are in",
                  not any(t.strip() == SRC for t in rows), f"picker={rows[:12]}")

            dev("tap", DST)
            # The forward is a normal send, so it appears once the undo window closes.
            await asyncio.sleep(14.0)
            rows = await store.history(DST, 0, 20, node_id=NODE)
            mine = [r for r in rows if r.get("direction") == "app"]
            body = mine[-1].get("text", "") if mine else ""
            check("the target received the forward", len(mine) >= 1, f"rows={[(r.get('direction'), str(r.get('text'))[:40]) for r in rows]}")
            check("the original text arrived unchanged", ORIGINAL in body, f"body={body!r}")
            check("the marker names the source chat", SRC in body and body.split("\n")[0].endswith(SRC),
                  f"first_line={body.split(chr(10))[0] if body else ''!r}")

            # "The agent can answer it" means the forward reached the node as an inbound message,
            # not just the store: read the frames the node receives after the send.
            got = None
            deadline = time.time() + 25
            while time.time() < deadline and got is None:
                try:
                    frame = await node.receive(timeout=6)
                except asyncio.TimeoutError:
                    break
                if frame.type != aiohttp.WSMsgType.TEXT:
                    continue
                data = json.loads(frame.data)
                # The node side is fed with `deliver` frames (not the app's `message` frames):
                # {"op": "deliver", "seq": …, "target": {"profile": …}, "text": …}.
                target = (data.get("target") or {}).get("profile")
                if data.get("op") == "deliver" and target == DST \
                        and ORIGINAL in str(data.get("text", "")):
                    got = data
            check("the node received the forward as an inbound message", got is not None,
                  f"frame={'none' if got is None else got.get('seq')}")

            # And it is a normal bubble in that chat: open it and read the text off the screen.
            adb("shell", "am", "start", "-n", "cd.hermes.hermeslink/.MainActivity",
                "--es", "hl_open_profile", DST, "--es", "hl_open_node", NODE)
            await asyncio.sleep(5.0)
            screen = " ".join(dev("dump").splitlines())
            check("the forward renders as a bubble in the target chat",
                  PROBE in screen, "not on screen")

            await node.close()
    finally:
        async with store.pool.acquire() as conn:
            await conn.execute("DELETE FROM messages WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM profiles WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM manifest WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM nodes WHERE node_id = $1", NODE)
        await store.close()

    bad = results.count(False)
    print(f"\n{len(results) - bad}/{len(results)} passed")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
