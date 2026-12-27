#!/usr/bin/env python3
"""The diagnostics message must carry the structured snapshot — in a RELEASE build.

This is the capability gate. The owner's rule ("砸成本建能力，不是当下应付") is why the readings do not
live in the debug APK: any user, any build, sends a message whose body contains `-- snapshot v1 --`
followed by JSON with the layers a report is read through (build / link / chat / rows / window /
layout / storage).

The gate drives the shipped UI — Settings → "Send diagnostics log" — and reads what actually arrived in
the chat, so it fails if the button, the message body or the collector regress.

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_diagnostics_snapshot.py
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

import aiohttp

import devhost

HOST = devhost.HOST  # "" = 本机 adb；远端由 HERMESLINK_DEV_HOST 指定（见 devhost.py）
BASE = os.environ.get("HERMESLINK_GW_BASE", "http://127.0.0.1:9890")
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
RUN = str(int(time.time()))
NODE = f"dg-node-{RUN}"
PROFILE = f"dg-{RUN}"
SEED = "diag probe " + RUN

results = []


def check(label, ok, detail=""):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def env() -> dict:
    """Gateway config for the fixture: the staging env file first, then the process environment.

    Reading ENV_FILE directly with `read_text()` crashed with FileNotFoundError *before the first
    assertion* wherever the config is injected as HERMESLINK_* instead of mounted as that file — a
    lane sandbox does not mount it (docs/DEVICE-GATES.md §A-349b), and the runner then recorded
    `PASS count: 0` (fixture dead, nothing judged). devhost.env_value() is the suite's one source
    with exactly that file-then-environment fallback, so use it rather than a second copy of the
    read (the sibling env() in device_cold_start_long_chat.py still has the fragile copy).
    """
    data = {}
    try:
        for line in ENV_FILE.read_text().splitlines():
            if "=" in line and not line.startswith("#"):
                k, _, v = line.partition("=")
                data[k.strip()] = v.strip()
    except OSError:
        pass
    for key in ("HERMESLINK_DB_URL", "HERMESLINK_APP_TOKEN"):
        data.setdefault(key, devhost.env_value(key))
    return data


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


def _maintenance_node(cfg: dict) -> str:
    """The node the gateway tells the app to send diagnostics to (`manifest.maintenance_node`)."""
    try:
        req = urllib.request.Request(
            BASE + "/api/v1/manifest",
            headers={"Authorization": f"Bearer {cfg.get('HERMESLINK_APP_TOKEN', '')}"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            return str(json.loads(resp.read()).get("maintenance_node") or "")
    except Exception as exc:
        print(f"      (manifest unreadable: {exc})", flush=True)
        return ""


async def main() -> int:
    cfg = env()
    # 共享 node token 在 STRICT=1 下被网关拒绝（401）；给本次一次性节点自己 mint。
    node_tok = devhost.node_credential(NODE)
    # The store comes from the tree under test, not a hardcoded path to the main repo: a lane runs
    # this body out of its worktree, and a sandbox does not even mount the main worktree (the old
    # "/home/user/hermes_space/hermeslink/gw" raised ModuleNotFoundError). Same口径 as
    # device_forward.py / the rest of gw/tests.
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from hermeslink_gateway.store import Store

    store = Store(cfg.get("HERMESLINK_DB_URL", ""))
    await store.connect()
    await store.upsert_node(NODE, "test", [PROFILE])

    # 网关的 manifest 声明了一个维护 agent（生产是 `node-1`）。staging 上没有这个节点，App 的诊断
    # 消息就没有落点：按钮点得到、消息发不出去（2026-11-04 实测：rows=0，网关日志里连 POST 都没有，
    # 3/14）。这里自己把维护代理立起来——门禁应该自带它需要的那一半环境，而不是要求环境碰巧有。
    maint = _maintenance_node(cfg)
    maint_tok = devhost.node_credential(maint) if maint else ""
    if maint:
        await store.upsert_node(maint, "test", ["default"])
        print(f"      (maintenance agent fixture: {maint})", flush=True)

    try:
        async with aiohttp.ClientSession() as session:
            node = await session.ws_connect(
                BASE.replace("http", "ws") + "/node",
                headers={"Authorization": f"Bearer {node_tok}"},
            )
            await node.send_str(json.dumps({
                "op": "hello", "protocol": 1, "node": NODE, "profiles": [PROFILE], "since_seq": 0,
            }))
            # 维护代理要在这扇 socket 活着的时候在线：App 发诊断时它会作为投递目标，
            # 没有它这条消息在网关侧就没有收件人（实测：不发、不落库）。
            maint_ws = None
            if maint and maint_tok:
                maint_ws = await session.ws_connect(
                    BASE.replace("http", "ws") + "/node",
                    headers={"Authorization": f"Bearer {maint_tok}"},
                )
                await maint_ws.send_str(json.dumps({
                    "op": "hello", "protocol": 1, "node": maint, "profiles": ["default"], "since_seq": 0,
                }))
                await asyncio.sleep(0.8)
            await asyncio.sleep(1.5)
            await node.send_str(json.dumps({
                "op": "message", "target": {"profile": PROFILE}, "node": NODE,
                "text": SEED, "msg_id": f"dg-seed-{RUN}",
            }))
            await asyncio.sleep(1.0)

            adb("shell", "am", "force-stop", "cd.hermes.hermeslink")
            await asyncio.sleep(1.0)
            # Clean log window: the guard below reads the App's own `endpoint …` line to tell "not
            # linked" from "linked but nothing painted"; a stale line from an earlier session
            # survives `pm clear` and would misread "not paired" as "connected" (same口径 as
            # device_forward / device_adaptive).
            adb("shell", "logcat", "-c")
            adb("shell", "am", "start", "-n", "cd.hermes.hermeslink/.MainActivity",
                "--es", "hl_open_profile", PROFILE, "--es", "hl_open_node", NODE)
            # Cold start paints the page only after a REST history round-trip (measured up to ~7s),
            # so wait for the seed to land instead of judging a fixed sleep. When it never lands,
            # separate the two cases: the product did not paint vs the target App was never linked
            # to a gateway (not paired / gateway unreachable). The latter is fixture/environment,
            # not a product defect (M-471): same SKIP(77)口径 as device_forward / device_load_older
            # —— a target without the app paired makes every later assertion red for the wrong
            # reason, which is exactly what these gates must not report as a product red.
            screen_text = ""
            deadline = time.time() + 20.0
            while time.time() < deadline:
                screen_text = screen()
                if SEED in screen_text:
                    break
                await asyncio.sleep(1.5)
            if SEED not in screen_text and not devhost.app_endpoint():
                print("SKIP  the probe chat is open — 靶上 App 未连上网关（未配对 / 未链接）：设备日志里"
                      "没有任何 endpoint 行；属夹具/环境未就绪，不判产品红（先 prepare_device 重配靶）"
                      f" screen={screen_text[:160]}", flush=True)
                return 77
            check("the probe chat is open", SEED in screen_text, screen_text[:120])

            # Cold-start shape: a locally queued message exists (undo window), the app is killed, and
            # reopening paints that one bubble before the page arrives — the owner's
            # "先显示我最后发的气泡，然后才刷屏加载" report. The trace must show it as a SEQUENCE.
            ui("tap-contains", f"Message {PROFILE}")
            await asyncio.sleep(0.8)
            ui("type", "cold start probe " + RUN)
            await asyncio.sleep(0.6)
            ui("desc", "Send")
            await asyncio.sleep(0.8)
            adb("shell", "am", "force-stop", "cd.hermes.hermeslink")
            await asyncio.sleep(1.0)
            adb("shell", "am", "start", "-n", "cd.hermes.hermeslink/.MainActivity",
                "--es", "hl_open_profile", PROFILE, "--es", "hl_open_node", NODE)
            await asyncio.sleep(8.0)

            # Settings → Send diagnostics log (the shipped path a user actually presses).
            # A chat is a full screen without the tab bar, so go back to the list first — tapping
            # "Settings" from inside a chat does nothing and the gate then blames the button.
            ui("back")
            await asyncio.sleep(1.5)
            for _ in range(3):
                ui("tap-contains", "Settings")
                await asyncio.sleep(1.5)
                if "diagnostics" in screen().lower() or "version" in screen().lower():
                    break
            # "Send diagnostics log" 住在 **Settings → Maintenance** 这个二级页里，不在设置首屏
            # （2026-11-02 实测：首屏只有 Connection…About 十一条小节，翻十屏也翻不到；
            #  门禁于是判"按钮不可达"，其实产品一直是好的）。先开 Maintenance 再找。
            async def open_maintenance() -> bool:
                for _ in range(3):
                    if "maintenance actions" in screen().lower() or \
                            "send diagnostics" in screen().lower():
                        return True
                    ui("tap-contains", "Maintenance")
                    await asyncio.sleep(2.0)
                return False

            found = await open_maintenance()
            if not found:
                # 只有工程模式才会把这一行露出来的说法在这里并不成立，但保留一次兜底：
                # 解锁后再找一遍，找不到就如实报红（说明行被挪走了）。
                # device_ui lives in the tree under test's gw/tests, not a hardcoded main path
                # (same class as the store import above).
                sys.path.insert(0, str(Path(__file__).resolve().parent))
                from device_ui import unlock_engineering
                if not unlock_engineering():
                    print("      (engineering mode could not be unlocked)", flush=True)
                found = await open_maintenance()
            for _ in range(4):
                if "send diagnostics" in screen().lower():
                    found = True
                    break
                # `ui` here is the module-local shell helper (def ui above), NOT the device_ui
                # module — `ui.scroll_down(1)` raised AttributeError and killed the gate right after
                # its first PASS whenever the button sat below the Maintenance dashboard
                # (`PASS count: 1`). Ask the driver for a small settings scroll-through instead.
                ui("swipe-down")
                await asyncio.sleep(1.0)
            check("the diagnostics button is reachable", found, screen()[:160])
            tapped = ui("tap-contains", "Send diagnostics")
            check("the diagnostics button is tappable", tapped == "tapped", tapped)

            # 诊断**不落在当前会话**：按 LinkRules.diagnosticsTarget 的规则，它永远发给网关声明的
            # 维护 agent（manifest.maintenance_node）的 default，与用户当时在看哪个会话无关
            # （2026-10-31 owner 定的规则）。以前这里读的是探针会话，于是"消息明明到了"却全红
            # （2026-11-02 实测：收到的正文就在维护 agent 的聊天里，探针会话 rows=2 干净）。
            body = ""
            rows = []
            for _ in range(12):
                await asyncio.sleep(2.0)
                if not maint:
                    break
                rows = await store.history("default", 0, 20, node_id=maint)
                hit = [r for r in rows
                       if "snapshot v" in str(r.get("text") or "")
                       and PROFILE in str(r.get("text") or "")]
                if hit:
                    body = str(hit[-1].get("text"))
                    break
            check("a diagnostics message reached the maintenance agent", bool(body),
                  f"maintenance_node={maint or '(none)'} rows={len(rows)}")
            check("it names the schema", "-- snapshot v1 --" in body, body[:80].replace("\n", " "))
            check("it carries the window probe", "-- window --" in body, "")
            for layer in ("build", "link", "chat", "rows", "window", "storage", "features"):
                check(f"layer present: {layer}", f'"{layer}"' in body, "")
            # Parse the JSON half: a body that merely mentions the keys is not a usable report.
            json_text = body.split("-- snapshot v1 --", 1)[1] if "-- snapshot v1 --" in body else ""
            json_text = json_text.split("-- log --", 1)[0].strip()
            parsed = None
            try:
                parsed = json.loads(json_text)
            except Exception as exc:
                check("the snapshot parses as JSON", False, f"{exc}; head={json_text[:80]!r}")
            if parsed is not None:
                check("the snapshot parses as JSON", True, "")
                chat = parsed.get("chat", {})
                trace = chat.get("trace") or []
                cold = chat.get("coldStart") or {}
                check("the render trace travelled with the report", len(trace) >= 2, str(trace[:3]))
                check("the cold start is described by numbers",
                      isinstance(cold.get("firstRows"), int), str(cold))
                # The point of the trace: it must show a small first paint and a later full page.
                rows_seen = []
                for line in trace:
                    m = re.search(r"timeline=(\d+)", str(line))
                    if m:
                        rows_seen.append(int(m.group(1)))
                print("   trace:", " | ".join(str(x) for x in trace))
                # With the cold-start gate the shape is: a wait phase (timeline=0, the local bubble is
                # deliberately NOT painted alone) followed by the page. A report that only ever saw
                # zero would mean the gate never lifted — which is a worse bug than the flash.
                check("the trace shows a wait phase and then the page",
                      len(rows_seen) >= 2 and 0 in rows_seen and max(rows_seen) > 0,
                      f"timeline sizes={rows_seen}")
                check("it reports the build that produced it",
                      isinstance(parsed.get("build", {}).get("code"), int),
                      str(parsed.get("build")))

            ui("back")
            if maint_ws is not None:
                await maint_ws.close()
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
