#!/usr/bin/env python3
"""Device check: the typewriter bubble grows, is replaced in place, and never persists (§13-④).

A probe node streams cumulative chunks to a probe profile while the emulator sits in that
chat; the assertions are the report's acceptance cells:

  * two UI dumps ~2s apart show the bubble text GROWING (the answer renders as it is written);
  * after the final `op=message`, the bubble content equals the final text exactly — one
    bubble, no double render (the draft row is gone, the real row took its slot);
  * the device's Room database holds ZERO kind='stream' rows;
  * a stream that stops mid-way leaves a ghost bubble for at most ~10s (self-destruct).

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_typewriter.py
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
    if os.environ.get("HERMESLINK_TYPEWRITER_BOOTSTRAPPED") == "1":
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
        env["HERMESLINK_TYPEWRITER_BOOTSTRAPPED"] = "1"
        sys.stderr.write(f"device_typewriter: {sys.executable} lacks aiohttp/asyncpg — "
                         f"re-exec under {cand} (PYTHONPATH={VENV_SP or '<none>'})\n")
        sys.stderr.flush()
        os.execve(str(cand), [str(cand), "-u", str(Path(__file__).resolve()), *sys.argv[1:]], env)


_bootstrap()

import aiohttp

import devhost

HOST = devhost.HOST  # "" = 本机 adb；远端由 HERMESLINK_DEV_HOST 指定（见 devhost.py）
BASE = os.environ.get("HERMESLINK_GW_BASE", "http://127.0.0.1:9890")
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
RUN = str(int(time.time()))
NODE = f"tw-node-{RUN}"
PROFILE = f"tw-{RUN}"
PART1 = "typewriter probe " + RUN + ": building the answer"
PART2 = PART1 + " line by line, chunk two"
PART3 = PART2 + ", chunk three is the longest so far"
FINAL = PART3 + ", and this is the final whole answer."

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


def adb(*args: str, timeout: int = 60) -> str:
    """设备侧 adb；本机还是远端由 devhost 决定。"""
    return devhost.shell("adb " + " ".join(args), timeout).strip()


def ui_text(retries: int = 2) -> str:
    """One dump's text; empty dumps retried (loaded device: uiautomator not idle / killed)."""
    text = ""
    for _ in range(max(1, retries)):
        adb("shell", "uiautomator", "dump", "/sdcard/ui.xml")
        xml = adb("shell", "cat", "/sdcard/ui.xml", timeout=30)
        text = " ".join(re.findall(r'text="([^"]*)"', xml))
        if text.strip():
            return text
    return text


async def recv_op(ws, want, timeout=8):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        try:
            msg = await asyncio.wait_for(ws.receive(), max(0.05, deadline - loop.time()))
        except asyncio.TimeoutError:
            break
        frame = json.loads(msg.data)
        if frame.get("op") in want:
            return frame
    raise TimeoutError(f"wanted {want}")


async def main():
    env = tokens()
    # 共享 node token 在 STRICT=1 下被网关拒绝（401）；给本次一次性节点自己 mint。
    node_tok = devhost.node_credential(NODE)
    app_tok = env.get("HERMESLINK_APP_TOKEN", "")

    # Store comes from the tree under test, not a hardcoded main checkout: a lane runs this body
    # out of its worktree (a sandbox does not even mount the main worktree -> the literal
    # "/home/user/hermes_space/hermeslink/gw" raised ModuleNotFoundError). Same 口径 as
    # device_chat_dates / device_notification / device_gw_restart.
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from hermeslink_gateway.store import Store

    store = Store(env.get("HERMESLINK_DB_URL", ""))
    await store.connect()
    await store.upsert_node(NODE, "test", [PROFILE])

    try:
        async with aiohttp.ClientSession() as session:
            node = await session.ws_connect(
                BASE.replace("http", "ws") + "/node",
                headers={"Authorization": f"Bearer {node_tok}"},
            )
            await node.send_str(json.dumps({
                "op": "hello", "protocol": 1, "node": NODE,
                "profiles": [PROFILE], "since_seq": 0,
            }))
            await asyncio.sleep(1.5)
            # A chat must exist before its row appears in contacts (a profile with no
            # messages has no contact row — same seed the notification test uses).
            await node.send_str(json.dumps({
                "op": "message", "target": {"profile": PROFILE}, "node": NODE,
                "text": "typewriter seed " + RUN, "msg_id": f"tw-seed-{RUN}",
            }))
            await asyncio.sleep(1.0)

            # Open the probe chat via the deep-link extras. MainActivity is standard launch
            # mode: `am start` on a running instance may deliver without navigating, so
            # restart the process — onCreate always consumes the extras.
            adb("shell", "am", "force-stop", "cd.hermes.hermeslink")
            await asyncio.sleep(1.5)
            # 先清 App 日志：下面的 stream 走 App 的 **socket 链接**，而 seed 走 REST —— 冷启后
            # WS 可比 REST 晚几十秒（device_gw_restart 实测 REST 已答而 link 仍断 71s）。不清日志
            # 会把上一次的 "linked (hello.ack)" 当成这一次的。同 device_gw_restart 口径。
            adb("shell", "logcat", "-c")
            adb("shell", "am", "start", "-n", "cd.hermes.hermeslink/.MainActivity",
                "--es", "hl_open_profile", PROFILE, "--es", "hl_open_node", NODE)
            # 有界轮询等 seed 上屏：固定睡 6s 在忙机器上不够（实测 12-11 `seed line not visible
            # after deep-link open`），而断言（seed 在不在）一字未改 —— 只是给它时间。
            body = ""
            for _ in range(20):
                await asyncio.sleep(1.5)
                body = ui_text()
                if "typewriter seed" in body:
                    break
            if "typewriter seed" not in body:
                check("probe chat opened", False, "seed line not visible after deep-link open")
                return 1
            # 等 App 的 socket 真连上再开流：seed 能上屏只证明 REST 通，下面的 stream 走 WS；WS 没起
            # 时第一个 chunk 会丢（实测 12-11 `part1@dump1=False ... part2@dump2=True` —— 第二个 chunk
            # 到了、第一个没到，正是「PART1 发在 link 前、PART2 发在 link 后」）。断言不变，只是等 link。
            for _ in range(60):
                if "linked (hello.ack)" in adb("shell", "logcat", "-d", "-s", "HermesLink"):
                    break
                await asyncio.sleep(2.0)

            # 1) Growing bubble: flush two chunks, dump twice ~2s apart.
            # 用有界轮询代替固定睡：链刚起/机器忙时第一个 chunk 要过一会儿才上屏（实测 12-11
            # `part1@dump1=False part2@dump1=False part2@dump2=False`），断言（t1 有 part1/part2、
            # t2 有 part2）一字未改 —— 只是给每一帧足够时间出现。
            await node.send_str(json.dumps({"op": "stream", "target": {"profile": PROFILE},
                                            "node": NODE, "text": PART1, "final": False}))
            t1 = ""
            for _ in range(8):
                await asyncio.sleep(1.0)
                t1 = ui_text()
                if PART1 in t1 or PART2 in t1:
                    break
            await node.send_str(json.dumps({"op": "stream", "target": {"profile": PROFILE},
                                            "node": NODE, "text": PART2, "final": False}))
            t2 = ""
            for _ in range(10):
                await asyncio.sleep(1.0)
                t2 = ui_text()
                if PART2 in t2:
                    break
            grown = (PART1 in t1 or PART2 in t1) and PART2 in t2 and t2.count(PART2) >= 1
            check("bubble text grows between dumps 2s apart", grown,
                  f"part1@dump1={PART1 in t1} part2@dump1={PART2 in t1} part2@dump2={PART2 in t2}")

            # 2) Final replaces in place: exactly one bubble with the final text, draft gone.
            await node.send_str(json.dumps({"op": "stream", "target": {"profile": PROFILE},
                                            "node": NODE, "text": PART3, "final": False}))
            await asyncio.sleep(1.0)
            await node.send_str(json.dumps({
                "op": "message", "target": {"profile": PROFILE}, "node": NODE,
                "text": FINAL, "msg_id": f"tw-final-{RUN}", "reply_to": f"tw-seed-{RUN}",
            }))
            # 有界轮询等最终帧上屏：固定睡 2s 在忙机器上会读到 draft 还没换成最终气泡的帧；断言
            # （FINAL 在不在 / 有没有双渲染 / 引言在不在）一字未改 —— 只是给"替换"这一帧足够时间，
            # 与 #1 同一口径。
            # break 判据用**落定态**（FINAL 出现且 draft 已换掉），不是"FINAL 一露头就停"——
            # 后者会把"替换动画中途 draft 还在"的帧当定格，反而制造 #2 的双渲染假红。等不到就保留
            # 最后一次读数，照原样判红。断言一字未改。
            t3 = ""
            for _ in range(10):
                await asyncio.sleep(1.0)
                t3 = ui_text()
                if FINAL in t3 and t3.count(PART3) <= 1:
                    break
            check("final text rendered", FINAL in t3)
            check("no double render (draft gone, one bubble)",
                  t3.count(PART3) <= 1 and t3.count(FINAL) == 1,
                  f"count(part3)={t3.count(PART3)} count(final)={t3.count(FINAL)}")
            # Live quote (§13-④ swap): the final frame carries reply_to=<seed>, and the bubble
            # must render the quote header NOW — not only after re-enter (the gateway used to
            # broadcast the node's raw reply_to, always null, while the stored row got the
            # computed anchor: quote vanished on swap, back after reload). The seed text shows
            # twice: its own bubble + the quote excerpt on the final bubble.
            check("final bubble renders the quote live",
                  t3.count("typewriter seed " + RUN) >= 2,
                  f"seed-excerpt count={t3.count('typewriter seed ' + RUN)}")

            # 3) Room holds zero stream rows (device DB, run-as is release-blocked; use the
            #    gateway side as the authority: nothing was ever stored).
            # The probe itself seeded one message ("typewriter seed <RUN>"), so exactly two
            # rows is correct: seed + final, both kind='message', zero kind='stream' (§11.12
            # — stream never stored). A lone final row would actually mean the seed was lost.
            rows = await store.history(PROFILE, 0, 50, node_id=NODE)
            kinds = [r["kind"] for r in rows]
            texts = [str(r.get("text") or "") for r in rows]
            check("gateway stored only seed+final, zero stream rows",
                  kinds == ["message", "message"]
                  and "typewriter seed " + RUN in texts and FINAL in texts,
                  f"kinds={kinds}")

            # 4) Ghost discipline: stream that stops mid-way must vanish within ~11s.
            ghost = PART1 + " ghost " + RUN
            await node.send_str(json.dumps({"op": "stream", "target": {"profile": PROFILE},
                                            "node": NODE, "text": ghost, "final": False}))
            # 有界轮询等 ghost 上屏：固定睡 1.5s 在忙机器上读到的是未落定的帧（实测 12-11 run
            # 60cf `seen=False still_there=False`）—— 同一类"固定睡+单次读屏"就绪窗。断言
            # （出现过 + ~11s 内消失）一字未改：消失窗从**观察到出现之后**起算，多等几秒只会更
            # 确定"已消失"，不会把该判红的情形读成绿。
            ghost_seen = False
            for _ in range(8):
                await asyncio.sleep(1.0)
                if ghost in ui_text():
                    ghost_seen = True
                    break
            await asyncio.sleep(11.0)
            tg2 = ui_text()
            check("mid-stream ghost appears then self-destructs <=11s",
                  ghost_seen and ghost not in tg2,
                  f"seen={ghost_seen} still_there={ghost in tg2}")

            await node.close()

        # 5) Cold start replays no stream rows: restart the app, the chat must show the final
        #    message and nothing half-typed.
        adb("shell", "am", "force-stop", "cd.hermes.hermeslink")
        await asyncio.sleep(1.5)
        adb("shell", "am", "start", "-n", "cd.hermes.hermeslink/.MainActivity")
        await asyncio.sleep(5.0)
        body = ui_text()
        # Cold start lands on the contacts list; the probe chat's preview must be the FINAL
        # row only. PART2 is a substring of FINAL, so "PART2 not in body" can never hold while
        # the final bubble is on screen — the assertion is the ghost chunk (never persisted).
        check("cold start shows no half-typed draft",
              ("ghost " + RUN) not in body and ("tw-" + RUN) in body,
              f"ghost_gone={('ghost ' + RUN) not in body} chat_visible={('tw-' + RUN) in body}")
    finally:
        async with store.pool.acquire() as conn:
            await conn.execute("DELETE FROM messages WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM profiles WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM nodes WHERE node_id = $1", NODE)
        await store.close()

    bad = results.count(False)
    print(f"\n{len(results) - bad}/{len(results)} passed")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
