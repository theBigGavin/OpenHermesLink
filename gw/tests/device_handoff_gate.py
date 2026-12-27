#!/usr/bin/env python3
"""门禁：会话详情页的「立即交接」是**用户手里的主动权**，不要求先出现上下文告警。

owner 2026-11-02 的拍板：立即交接就是把主动权交给用户，不能再像智能交接那样「等出现上下文
告警才能触发」；助手在干活也不拦，只把"会先停它"说清楚。所以本门禁断言的是**按钮可点**，
而不是"没有待交接所以禁用"（那是被否决的旧口径，见 §5 已否决）。三条断言：

  1. 没有上下文告警、助手空闲：详情页按钮可点，且不显示「没有待交接」；
  2. 助手正在干活（typing 心跳）：按钮仍可点，文案说明会先停掉当前这一轮；
  3. 节点报压缩阻塞（真有待交接）：交接横幅出现，详情页按钮仍可点。

链路全真：假节点 hello + 种子消息 → App 真进会话 → 点标题进详情页 → 读控件状态。

前置：靶上 App 必须已配对并连上网关。未配对时（重装 / 冷启动后，屏上是设置页「未配置」）
会话列表里不会出现夹具会话 —— 这是**夹具/环境未就绪**，记 SKIP(77) 不判产品红（M-471；
与 device_forward 同口径）。

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_handoff_gate.py
"""

import asyncio
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

# 被测树 / 完整检出（解释器兜底用；同 device_favorites_attachment_send(M-909) / device_bubble_menu
# (M-810) / device_attachment_save(M-809) 口径）。
REPO = Path(__file__).resolve().parents[2]
SRC_REPO = Path(os.environ.get("HERMESLINK_SRC_REPO") or (Path.home() / "hermes_space" / "hermeslink"))


def _deps_ok(python: str) -> bool:
    """本解释器能否导入本道需要的全部第三方？（节点 socket 的 aiohttp + 收尾清理用的 asyncpg）"""
    try:
        return subprocess.run([python, "-c", "import aiohttp, asyncpg"],
                              capture_output=True, timeout=90).returncode == 0
    except Exception:
        return False


def _bootstrap() -> None:
    """按需 re-exec 到能 `import aiohttp, asyncpg` 的解释器，无论我们是怎么被拉起来的。

    标准设备壳（device_gate_shell.sh）在被测树没有 `.venv` 时回退 `command -v python3`；lane 工位 /
    沙箱没有 `.venv`，系统 python3 缺 aiohttp ⇒ 本体在 `import aiohttp` 处即崩（假产品红，账本落成裸
    `fails=1`；#576）。同类/同修：device_bubble_menu（M-810）/ device_attachment_save（M-809）/
    device_chat_dates（M-812）/ device_catchup_poll（M-811）/ device_composer_typing（M-813）/
    device_favorites_attachment_send（M-909）。
    """
    if _deps_ok(sys.executable):
        return
    if os.environ.get("HERMESLINK_HANDOFF_GATE_BOOTSTRAPPED") == "1":
        return  # 已经 re-exec 过一次 —— 绝不循环
    me = os.path.abspath(sys.executable)
    for cand in (REPO / ".venv" / "bin" / "python", SRC_REPO / ".venv" / "bin" / "python"):
        if not cand.exists() or os.path.abspath(str(cand)) == me:
            continue
        if not _deps_ok(str(cand)):
            continue
        env = dict(os.environ, HERMESLINK_HANDOFF_GATE_BOOTSTRAPPED="1")
        env.pop("PYTHONPATH", None)  # 继承来的 PYTHONPATH 会把树解析错
        sys.stderr.write(f"device_handoff_gate: {sys.executable} lacks aiohttp/asyncpg — "
                         f"re-exec under {cand}\n")
        sys.stderr.flush()
        os.execve(str(cand), [str(cand), "-u", str(Path(__file__).resolve()), *sys.argv[1:]], env)


_bootstrap()

try:
    import aiohttp  # noqa: E402
except Exception as exc:  # noqa: BLE001 — 缺依赖 = 夹具/工具未就绪，不判产品红
    # 标准壳（device_gate_shell.sh）认「带理由的 SKIP（runner 约定 exit 77）」为 skip、不当红：
    # 打 SKIP 行 + exit 77 即绿（**不**打 `fails=`，否则壳会按 rc=77 兜底成 FAIL）。
    print(f"SKIP  device_handoff_gate: 缺运行依赖（aiohttp/asyncpg：{exc}）—— 夹具/工具未就绪，"
          "不判产品红（先给被测树接上 .venv）", flush=True)
    sys.exit(77)

import devhost  # noqa: E402
import device_ui as ui  # noqa: E402

BASE = "http://127.0.0.1:9890"
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
RUN = str(int(time.time()))
NODE = f"hd-gate-{RUN}"
PROFILE = f"hd-gate-{RUN}"
NONE_LABELS = ("这个会话当前没有待交接", "No handoff is pending for this chat")
BUSY_LABELS = ("需二次确认 · 会先停掉助手当前这一轮",
               "Confirm first · stops the current turn")
START_LABELS = ("立即交接", "Start handoff", "开始交接", "Hand off")
BLOCKED_WARNING = (
    "⚠ Context is over the compression threshold and compression is currently blocked. "
    "Please hand off to a new session."
)

results = []


def check(label, ok, detail=""):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def tokens():
    """Gateway config for the fixture: the staging env file first, then the process environment.

    Reading ENV_FILE with a bare `read_text()` crashes with FileNotFoundError *before the first
    assertion* wherever the config is injected as HERMESLINK_* (or the sandbox does not mount the
    file) — the fixture then dies with `PASS count: 0` and the runner records a red that judged
    nothing (run 20261120-105206-ed24; same class as device_forward / device_diagnostics_snapshot,
    M-521 / M-517). devhost.env_value() is the suite's one source with that file-then-environment
    fallback, so use it instead of a second copy of the read.
    """
    out = {}
    try:
        for line in ENV_FILE.read_text().splitlines():
            if "=" in line and line.startswith("HERMESLINK_"):
                k, v = line.split("=", 1)
                out[k] = v.strip()
    except OSError:
        pass
    for key in ("HERMESLINK_APP_TOKEN", "HERMESLINK_DB_URL"):
        out.setdefault(key, devhost.env_value(key))
    return out


def nodes_now():
    return ui.dump_nodes()


def node_by_text(text):
    for n in nodes_now():
        if (n.get("text") or "").strip() == text:
            return n
    return None


def tap_text(text, contains=False):
    # contains 走 emu_ui 的 `tap-contains` 命令，**不是**给 `tap` 多塞一个参数：emu_ui 只读
    # argv[2]，多塞的 "true"/"false" 被静默忽略 → 实际仍是精确匹配（与列表行 "node · profile"
    # 的坑同源，见 open_chat_and_profile）。
    return ui.ui("tap-contains", text) if contains else ui.ui("tap", text)


def app_linked() -> bool:
    """Is the target app actually linked to the gateway under test?

    Two same-source signals, either present means "the app reached the gateway":
      * an `endpoint …` logcat line — devhost.app_endpoint(), the same signal device_pad_three_column uses;
      * the canonical `linked (hello.ack)` line prepare_device.sh / the runbook judge "paired" by.

    Only when NEITHER is present is the app unpaired (fixture/environment → SKIP, M-471). When it IS
    linked but the fixture chat never appears, that is a product failure, not a fixture one. The
    earlier check used the endpoint line alone, so a linked app that logged hello.ack but no endpoint
    line was misread as "unpaired" and a real product failure got masked as a SKIP. Same口径 as
    device_forward (M-521).
    """
    if devhost.app_endpoint():
        return True
    logs = devhost.shell("adb logcat -d -s HermesLink:V", 45)
    return "linked (hello.ack)" in (logs or "")


class Node:
    """A fake node whose socket stays open for the whole gate."""

    def __init__(self):
        self.ws = None
        self.session = None

    async def connect(self, token):
        self.session = aiohttp.ClientSession()
        self.ws = await self.session.ws_connect(
            BASE.replace("http", "ws") + "/node",
            headers={"Authorization": f"Bearer {token}"},
        )
        await self.ws.send_str(json.dumps({
            "op": "hello", "protocol": 1, "node": NODE,
            "profiles": [PROFILE], "since_seq": 0,
        }))
        await asyncio.sleep(0.6)

    async def send_typing(self, active: bool):
        """助手的"正在干活"帧：核心每 ~2s 刷一次，客户端据此禁用交接入口。"""
        await self.ws.send_str(json.dumps({
            "op": "typing", "node": NODE, "target": {"profile": PROFILE}, "active": active,
        }))

    async def send_text(self, text, msg_id):
        await self.ws.send_str(json.dumps({
            "op": "message", "target": {"profile": PROFILE}, "node": NODE,
            "text": text, "msg_id": msg_id,
        }))

    async def close(self):
        if self.ws is not None:
            await self.ws.close()
        if self.session is not None:
            await self.session.close()


def resolve_handoff(app_token):
    req = urllib.request.Request(
        BASE + "/api/v1/handoff/resolve",
        data=json.dumps({"node": NODE, "profile": PROFILE}).encode(),
        headers={"Authorization": f"Bearer {app_token}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def open_chat_and_profile() -> bool:
    """列表里点开这个会话，再点标题进详情页。

    三个实测坑（与 device_handoff_stop_first 13edc3b 同族，别再各写一份）：
      * 冷启动后 App 的联系人列表要等一轮同步（~15s）才出现本次夹具会话 —— 只 Refresh 一次
        就判「进不去」，会把「还没同步」读成产品失败。这里轮询到 ~40s。
      * 会话越攒越多，目标行常在折叠线以下：dump 里有、按坐标点却落到视口外。先 scroll_until
        把它滚到屏幕上再点。
      * 列表行标题是 "node · profile" 拼的（Contact.displayTitle，见 ContactsScreen/显示层），
        精确 tap(profile) 找不到 → 一路判「没看到按钮」；按 contains 点那一行，精确只作兜底。
    """
    if PROFILE not in ui.screen():
        ui.ui("desc", "Refresh")
        deadline = time.time() + 40
        while time.time() < deadline and PROFILE not in ui.screen():
            time.sleep(2)
    if PROFILE not in ui.screen():
        return False
    ui.scroll_until(PROFILE, max_swipes=6)
    opened = ui.ui("tap-contains", PROFILE)
    if opened != "tapped":
        opened = ui.ui("tap", PROFILE)
    if opened != "tapped":
        return False
    time.sleep(3.0)
    # 标题栏是 "profile · node"；点标题才进详情页（AppTopBar.onTitleClick）。
    ui.ui("tap", PROFILE)
    time.sleep(2.0)
    return True


def _clickable_owner(nodes, node):
    """Compose 的按钮：文字是 TextView 子节点（clickable=false），真正可点的是包住它的 View。

    只看文字节点会把**启用**的按钮读成不可点 —— 实测 0.7.44 在待交接时父 View clickable=true、
    文字节点 clickable=false。所以按 bounds 包含关系往上找那个可点的祖先；禁用时祖先自己也是
    clickable=false。
    """
    x0, y0, x1, y1 = node["box"]
    cx, cy = (x0 + x1) // 2, (y0 + y1) // 2
    best = None
    for m in nodes:
        if str(m.get("clickable", "false")).lower() != "true":
            continue
        a0, b0, a1, b1 = m["box"]
        if a0 <= cx <= a1 and b0 <= cy <= b1:
            area = (a1 - a0) * (b1 - b0)
            if best is None or area < best[0]:
                best = (area, m)
    return best[1] if best else None


def handoff_button():
    """详情页那颗按钮：(文字, 是否可点, 是否有'没有待交接'文案)。"""
    nodes = ui.dump_nodes()
    has_none = any((n.get("text") or "").strip() in (NONE_LABELS + BUSY_LABELS) for n in nodes)
    btn = None
    for n in nodes:
        label = (n.get("text") or "").strip()
        if label in START_LABELS or label in (NONE_LABELS + BUSY_LABELS):
            btn = n
            break
    if btn is None:
        return None, False, has_none
    owner = _clickable_owner(nodes, btn)
    clickable = owner is not None and str(owner.get("enabled", "true")).lower() == "true"
    return (btn.get("text") or "").strip(), clickable, has_none


async def main() -> int:
    # 夹具 env 读不到（app token / DB 缺失）→ SKIP(77)，不判产品红：node_credential() 直接
    # RuntimeError("app token 缺失") traceback → 没有任何 PASS/FAIL 行，账本兜底记红（judged
    # nothing；M-471 禁止 —— 夹具/工具故障不许读成产品红）。与 device_forward / device_notification
    # 同口径（见 devhost.require_gateway_env / infra runbook staging.md）。
    if not devhost.env_value("HERMESLINK_APP_TOKEN") or not devhost.env_value("HERMESLINK_DB_URL"):
        print("SKIP  the gateway fixture env is available — 环境未配置：HERMESLINK_APP_TOKEN / "
              "HERMESLINK_DB_URL 读不到；夹具/环境未就绪，不判产品红"
              "（见 devhost.require_gateway_env / infra runbook staging.md）", flush=True)
        return 77
    env = tokens()
    app_token = env.get("HERMESLINK_APP_TOKEN", "")
    node_tok = devhost.node_credential(NODE)
    node = Node()
    try:
        await node.connect(node_tok)
        await node.send_text("handoff gate seed " + RUN, f"hd-seed-{RUN}")
        await asyncio.sleep(1.0)

        ui.adb("shell", "am", "force-stop", ui.PKG)
        # 干净日志窗口：下面用 App 自己的 `endpoint …` 行判「靶上客户端有没有连上网关」，
        # 旧会话残留的 endpoint 行会把「未配对」误读成「已连接」（logcat 不随重装清）。
        ui.adb("shell", "logcat", "-c")
        ui.adb("shell", "am", "start", "-n", f"{ui.PKG}/.MainActivity")
        time.sleep(4.0)

        # ---- 1) 没有待交接 + 助手空闲：主动权在用户，按钮必须可用 ----
        # owner 2026-11-02：「立即交接就是把主动权交给用户……不能再像智能交接那样等出现
        # 上下文告警才能触发」。所以这里断言的是**可点**，不是"没有待交接所以禁用"。
        ok_open = open_chat_and_profile()
        # 靶上 App 没连上网关（重装 / 冷启动后未配对，屏上是设置页「未配置」）时，会话列表里
        # 根本不会出现这次夹具的会话 —— 这是**夹具/环境未就绪**（runner 的 env_repair 负责重建
        # 「已配对 + 能 link」），与本体的交接行为无关。M-471：夹具/工具故障不许读成产品红。
        if not ok_open and not app_linked():
            print("SKIP  能进到这个会话的详情页 — 靶上 App 未连上网关（未配对 / 未链接）：设备日志里"
                  "既无 `endpoint …` 行也无 `linked (hello.ack)`；属夹具/环境未就绪，不判产品红 "
                  f"screen={ui.screen()[:200]}", flush=True)
            return 77
        check("能进到这个会话的详情页", ok_open, ui.screen()[:160])
        label, clickable, blocked = handoff_button()
        check("没有上下文告警时按钮也可点（主动权在用户）", label is not None and clickable,
              f"label={label!r} clickable={clickable}")
        check("没有告警时不显示「没有待交接」", not blocked,
              "" if not blocked else ui.screen()[:200])

        # ---- 2) 助手正在干活：仍可点，只是文案要说明会先停它 ----
        # 客户端把 typing 当"心跳"：5 秒没有新帧就当这一轮结束了（Link.TYPING_TTL_MS）。
        # 所以整个检查期间必须持续发，跟核心每 ~2s 刷一次是同一个口径。
        ui.ui("back")
        time.sleep(1.5)
        typing_on = True

        async def keep_typing():
            while typing_on:
                await node.send_typing(True)
                await asyncio.sleep(1.5)

        typing_task = asyncio.create_task(keep_typing())
        time.sleep(2.0)
        ui.ui("tap", PROFILE)
        time.sleep(2.5)
        label, clickable, blocked = handoff_button()
        # 主动权在用户：助手正在干活也不拦，只把"会先停它"说清楚（owner 2026-11-02）。
        check("助手在干活时按钮仍可点（交接会先停当前回合）", label is not None and clickable,
              f"label={label!r} clickable={clickable} hint_shown={blocked}")
        typing_on = False
        typing_task.cancel()
        await node.send_typing(False)
        time.sleep(1.5)
        ui.ui("back")
        time.sleep(1.5)

        # ---- 3) 真有待交接（节点报压缩阻塞）也要可点：两套入口互不影响 ----
        await node.send_text(BLOCKED_WARNING, f"hd-warn-{RUN}")
        deadline = time.time() + 30
        banner = False
        while time.time() < deadline and not banner:
            for lbl in START_LABELS:
                if lbl in ui.screen():
                    banner = True
                    break
            if not banner:
                time.sleep(2)
        check("节点报压缩阻塞后会话里出现交接横幅", banner, ui.screen()[:200])

        ui.ui("tap", PROFILE)
        time.sleep(2.5)
        label, clickable, blocked = handoff_button()
        check("有待交接时按钮可点", label is not None and clickable,
              f"label={label!r} clickable={clickable}")
    finally:
        try:
            resolve_handoff(app_token)
        except Exception:
            pass
        await node.close()
        # Store comes from the tree under test, not a hardcoded path to the main repo: a lane runs
        # this body out of its worktree (and a sandbox does not mount the main worktree -> the
        # literal "/home/user/hermes_space/hermeslink/gw" raised ModuleNotFoundError after the
        # assertions, killing the summary line too). Same口径 as device_forward / device_adaptive.
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
        from hermeslink_gateway.store import Store
        store = Store(env.get("HERMESLINK_DB_URL", ""))
        await store.connect()
        try:
            async with store.pool.acquire() as conn:
                await conn.execute("DELETE FROM handoff_state WHERE node_id = $1", NODE)
                await conn.execute("DELETE FROM messages WHERE node_id = $1", NODE)
                await conn.execute("DELETE FROM profiles WHERE node_id = $1", NODE)
                await conn.execute("DELETE FROM nodes WHERE node_id = $1", NODE)
        finally:
            await store.close()
        ui.ui("back")
        ui.ui("back")

    print(f"\n{sum(results)}/{len(results)} passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
