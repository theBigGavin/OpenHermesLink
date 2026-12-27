#!/usr/bin/env python3
"""Device gate: the chat's current-model badge follows the node's `sessions.model` (issue #21).

Asserts only UI text and the fixture DB, never "the API returned": the badge in the chat's top bar
must equal the model the fake node's `state.db` holds, and must follow a switch without an app
restart.

Two halves of the runtime op are exercised:
  * **pull** — the app sends `runtime.get` on chat entry; the node answers from `state.db`;
  * **push** — after a model switch the node pushes `op=runtime`; every device's badge follows.

The node is a stub (like card_probe_node): it reads the fixture `state.db` through the real
`plugin/hermeslink/runtime.py`, so the "session model wins over config default" rule is the SAME
code the plugin runs, not a re-implementation. The config default is deliberately a different
value, so a badge showing `config-default-*` is a FAIL.

Run from a machine with adb + an emulator + the staging gateway up:

    cd ~/hermes_space/hermeslink/gw/tests && ./run_device_gates.sh model_badge
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent          # <repo>/gw/tests
REPO = HERE.parent.parent                        # <repo>
VENV_PY = REPO / ".venv" / "bin" / "python"
# 完整检出只作解释器兜底（同 device_queue_nav / device_card_regression 口径；不写死 /home/<user>）。
SRC_REPO = Path(os.environ.get("HERMESLINK_SRC_REPO") or (Path.home() / "hermes_space" / "hermeslink"))


def _deps_ok(python: str) -> bool:
    """本解释器能否导入这条门禁需要的第三方（aiohttp）？缺即需自举。"""
    try:
        return subprocess.run([python, "-c", "import aiohttp"],
                              capture_output=True, timeout=90).returncode == 0
    except Exception:
        return False


def _bootstrap() -> None:
    """按需 re-exec 到能 `import aiohttp` 的解释器，无论我们是怎么被拉起来的。

    标准设备壳（device_gate_shell.sh）取**被测树**的 `.venv`，缺了回退 `command -v python3`；lane
    工位 / 沙箱没有可用的 `.venv`，回退的系统 python3 缺 aiohttp ⇒ 本体在 `import aiohttp` 处秒崩
    （一道形如产品红、实为启动解释器的假红）。同类/同修：device_bubble_menu（M-810）/
    device_attachment_save（M-809）/ device_chat_dates（M-812）/ device_composer_typing（M-813）/
    device_favorites_attachment_send（M-909）/ device_queue_nav（M-924）/ device_card_regression（M-914）。
    """
    if _deps_ok(sys.executable):
        return
    if os.environ.get("HERMESLINK_MODEL_BADGE_BOOTSTRAPPED") == "1":
        return  # 已经 re-exec 过一次 —— 绝不循环
    me = os.path.abspath(sys.executable)
    for cand in (VENV_PY, SRC_REPO / ".venv" / "bin" / "python"):
        if not cand.exists() or os.path.abspath(str(cand)) == me:
            continue
        if not _deps_ok(str(cand)):
            continue
        env = dict(os.environ, HERMESLINK_MODEL_BADGE_BOOTSTRAPPED="1")
        env.pop("PYTHONPATH", None)  # 继承来的 PYTHONPATH 会把树解析错
        sys.stderr.write(f"device_model_badge: {sys.executable} lacks aiohttp — "
                         f"re-exec under {cand}\n")
        sys.stderr.flush()
        os.execve(str(cand), [str(cand), "-u", str(Path(__file__).resolve()), *sys.argv[1:]], env)


_bootstrap()

try:
    import aiohttp  # noqa: E402
except Exception:  # noqa: BLE001 — 缺依赖 = 夹具/工具未就绪，不判产品红
    # 标准壳（device_gate_shell.sh）认「带理由的 SKIP（runner 约定 exit 77）」为 skip、不当红：
    print("SKIP device_model_badge — 解释器缺 aiohttp（夹具/工具未就绪，非产品红；"
          "同 device_queue_nav / device_card_regression 的自举口径）", flush=True)
    sys.exit(77)

import device_ui  # noqa: E402
import devhost  # noqa: E402

HOST = devhost.HOST  # "" = 本机 adb；远端由 HERMESLINK_DEV_HOST 指定（见 devhost.py）
BASE = os.environ.get("HERMESLINK_GW_BASE", "http://127.0.0.1:9890")
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
RUN = str(int(time.time()))
NODE = f"modelbadge-node-{RUN}"
PROFILE = f"modelbadge-{RUN}"
SESSION_KEY = f"hermeslink:{PROFILE}:{RUN}"
MODEL_A = f"model-a-{RUN}"
MODEL_B = f"model-b-{RUN}"
# Deliberately != MODEL_A/MODEL_B: the badge must show the SESSION model, never this.
CONFIG_DEFAULT = f"config-default-{RUN}"

results: list[bool] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def tokens() -> dict:
    out = {}
    for line in ENV_FILE.read_text().splitlines():
        if "=" in line and line.startswith("HERMESLINK_"):
            k, v = line.split("=", 1)
            out[k] = v.strip()
    return out


def dev(*args: str, timeout: int = 90) -> str:
    cmd = " ".join(f'"{a}"' if " " in a else a for a in args)
    out = devhost.run(f'export PATH=$HOME/android-sdk/platform-tools:$PATH; cd /tmp && python3 emu_ui.py {cmd}',
                      timeout)
    return (out.stdout or "").strip()


def _screen_text() -> str:
    """On-screen text (visual order), through the shared A-293 multi-strategy reader.

    这条门禁原先只经**一种**读屏走法读屏（emu_ui 的「写 /sdcard/ui.xml 再 cat」）。该走法在 ROM
    把 dump 写到**别的**路径时（A-293：ZTE A2023P，dump 落 `/sdcard/window_dump.xml` 而非
    `/sdcard/ui.xml`）、或在靶忙时给回空串；空读会被后面每一条断言当成「会话没打开」，于是整道
    假红——正是 issue #830 的形状（2026-12-07 mini 池：`screen=[]`，PASS count 1）。`device_ui`
    已带 A-293 的兜底（ui_dump 的 exec-out-tty / 默认落点 / compressed 三种走法），读不到就交给它，
    不再自己维护第二份单走法实现（判据/断言一字未改，只把「读屏」换成共享的稳健读法）。
    """
    lines = [t for t in dev("dump").splitlines() if t.strip()]
    if lines:
        return " | ".join(lines)
    return device_ui.screen()


def screen() -> list[str]:
    return [t for t in _screen_text().split(" | ") if t.strip()]


def has(needle: str) -> bool:
    """Text OR content-description, via the resilient reader (see `_screen_text`).

    `emu_ui.py has` 在一张**读不出来**的屏上也回 "no" —— 与「读出来了但那个控件不在」不可分。
    所以主走法回 "no" 之后再经共享读法核一次：读不出来时给的是空表（于是老实回 False），读得出来
    时按 text / content-description 两处找（与 emu_ui 同一口径）。
    """
    if dev("has", needle) == "yes":
        return True
    return any(needle in (n.get("text") or "") or needle in (n.get("desc") or "")
               for n in device_ui.dump_nodes())


def open_chat() -> bool:
    """Open the endpoint chat by debug deep link; wait until the chat is on screen."""
    dev("force-stop")
    time.sleep(1.0)
    devhost.run("export PATH=$HOME/android-sdk/platform-tools:$PATH; "
                f"adb shell am start -n cd.hermes.hermeslink/.MainActivity "
                f"--es hl_open_profile {PROFILE} --es hl_open_node {NODE}", 90)
    for _ in range(10):
        time.sleep(1.5)
        if any(PROFILE in t for t in screen()):
            return True
    return False


# --- the real data source, loaded without the Hermes core -------------------------------
_RUNTIME_PATH = Path(__file__).resolve().parents[2] / "plugin" / "hermeslink" / "runtime.py"
_spec = importlib.util.spec_from_file_location("hermeslink_runtime", _RUNTIME_PATH)
runtime = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(runtime)


def make_db(path: Path, model: str) -> None:
    con = sqlite3.connect(path)
    try:
        con.execute("CREATE TABLE IF NOT EXISTS sessions "
                    "(session_key TEXT PRIMARY KEY, id TEXT, model TEXT)")
        con.execute("INSERT OR REPLACE INTO sessions (session_key, id, model) VALUES (?, ?, ?)",
                    (SESSION_KEY, "sess-1", model))
        con.commit()
    finally:
        con.close()


def set_model(path: Path, model: str) -> None:
    con = sqlite3.connect(path)
    try:
        con.execute("UPDATE sessions SET model = ? WHERE session_key = ?", (model, SESSION_KEY))
        con.commit()
    finally:
        con.close()


def read_current(path: Path) -> dict:
    """The badge's truth, through the SAME resolve_runtime the plugin runs."""
    return runtime.resolve_runtime(SESSION_KEY, path, {
        "model": {"default": CONFIG_DEFAULT, "provider": "stub",
                  "base_url": "https://stub.example/v1?api_key=secret"},
    })


async def subscribed(session: aiohttp.ClientSession, app_tok: str, timeout: float = 40.0) -> bool:
    """Wait until some App subscribed to this (node, profile) pair (crosstalk fan-out rule)."""
    pair = f"{NODE}/{PROFILE}"
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            async with session.get(BASE + "/api/v1/diagnostics",
                                   headers={"Authorization": f"Bearer {app_tok}"}) as resp:
                inv = await resp.json()
            for c in inv.get("clients") or []:
                if pair in (c.get("profiles") or []):
                    return True
        except Exception:  # noqa: BLE001 - a failed poll is "not yet", not "failed"
            pass
        await asyncio.sleep(1.5)
    return False


async def main() -> int:
    env = tokens()
    app_tok = env.get("HERMESLINK_APP_TOKEN", "")
    node_tok = devhost.node_credential(NODE)
    if not app_tok or not node_tok:
        print("!! tokens missing")
        return 1

    tmp = tempfile.mkdtemp(prefix="modelbadge-")
    db = Path(tmp) / "state.db"
    make_db(db, MODEL_A)

    async with aiohttp.ClientSession() as session:
        ws = await session.ws_connect(
            BASE.replace("http", "ws") + "/node",
            headers={"Authorization": f"Bearer {node_tok}"},
        )
        await ws.send_str(json.dumps({
            "op": "hello", "protocol": 1, "node": NODE, "profiles": [PROFILE], "since_seq": 0,
        }))
        await asyncio.sleep(0.5)

        # The pull path: answer the app's `runtime.get` with the CURRENT state.db model.
        async def responder() -> None:
            while True:
                try:
                    msg = await ws.receive()
                except Exception:  # noqa: BLE001 - socket teardown is not a failure to report
                    return
                if msg.type != aiohttp.WSMsgType.TEXT:
                    if msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED,
                                    aiohttp.WSMsgType.ERROR):
                        return
                    continue
                frame = json.loads(msg.data)
                if frame.get("op") == "runtime.get":
                    info = read_current(db)
                    await ws.send_str(json.dumps({
                        "op": "runtime", "node": NODE, "target": {"profile": PROFILE}, **info,
                    }))

        reader = asyncio.create_task(responder())

        try:
            # Open the chat (the app links, subscribes, and sends its own runtime.get).
            check("chat opens on the device", open_chat(), f"screen={screen()[:8]}")
            linked = await subscribed(session, app_tok)
            check("app subscribed to the (node, profile) pair", linked, f"pair={NODE}/{PROFILE}")

            # Phase 1 — the badge must equal the session model, not the config default.
            info_a = read_current(db)
            await ws.send_str(json.dumps({"op": "runtime", "node": NODE, "target": {"profile": PROFILE}, **info_a}))
            badge_a = await _wait_has(MODEL_A, 20.0)
            check("badge shows the session model, not the config default",
                  badge_a and not has(CONFIG_DEFAULT),
                  f"state.db={info_a['model']} config.default={CONFIG_DEFAULT} "
                  f"screen={screen()[:10]}")

            # Phase 2 — switch the model in the fixture DB and push; the badge follows, no restart.
            set_model(db, MODEL_B)
            info_b = read_current(db)
            await ws.send_str(json.dumps({"op": "runtime", "node": NODE, "target": {"profile": PROFILE}, **info_b}))
            badge_b = await _wait_has(MODEL_B, 15.0)
            check("badge follows the model switch without an app restart",
                  badge_b and not has(MODEL_A),
                  f"state.db={info_b['model']} screen={screen()[:10]}")
        finally:
            reader.cancel()
            with contextlib.suppress(Exception):
                await ws.close()

    # cleanup: the probe node's rows, the way the other device gates do it.
    # Import the store from the tree **under test**, not a hardcoded main checkout (M-800 口径，
    # 同 device_card_regression / device_adaptive）：lane 跑时被测树是工位，硬编码主仓路径会让
    # 清理用到另一份 `hermeslink_gateway`（读数与清理都不指向被测树，同「硬编码主机/串号」一类）。
    sys.path.insert(0, device_ui.gw_dir())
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

    ok = all(results)
    print("\n", "✅ DEVICE MODEL BADGE OK" if ok else "❌ FAILURES ABOVE")
    return 0 if ok else 1


async def _wait_has(needle: str, timeout: float) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        if has(needle):
            return True
        await asyncio.sleep(1.0)
    return False


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
