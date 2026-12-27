#!/usr/bin/env python3
"""Device check: a long-labelled choice card keeps every button readable.

Owner, on the first card the new tool produced: two buttons looked right and "B 成了竖线". The row
laid two Buttons side by side with no width constraint, so the first long label took the remaining
space and the second was measured against nothing — one character per line.

Cells:
  * each of three long options draws a button at least 60% of the card's width;
  * each button is taller than a sliver (>= 40 px), i.e. it is a button, not a vertical line;
  * the three buttons stack (one per row), which is what long labels get.

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_choice_card.py
"""

import asyncio
import os
import re
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent          # <repo>/gw/tests
GW = HERE.parent                                 # <repo>/gw
REPO = GW.parent                                 # <repo>
VENV_PY = REPO / ".venv" / "bin" / "python"
# 完整检出只作解释器兜底（同 device_keyboard_scroll.py 口径；不写死 /home/<user>）。
SRC_REPO = Path(os.environ.get("HERMESLINK_SRC_REPO") or (Path.home() / "hermes_space" / "hermeslink"))


def _deps_ok(python: str) -> bool:
    """本解释器能否导入这条门禁需要的**全部**第三方？缺任一即需自举。

    探整条链真正会导入的第三方，不只 aiohttp：本道要 `from hermeslink import adapter`（插件），
    它拉 `gateway.config`（adapter.py:64）→ `hermes_cli.config` → `hermes_yaml` → `ruamel.yaml`，
    而 lane 工位的最小 `.venv` 只有 aiohttp + asyncpg、**没有 ruamel** —— 只探 aiohttp/asyncpg 时
    自举不触发，导入插件直接在 ruamel 上 `ModuleNotFoundError`，壳折成 `fails=1`（读数像产品红）。
    同 e2e_test.py:45-54 / plugin_send_video_test.py 的同一口径。
    """
    try:
        return subprocess.run(
            [python, "-c", "import aiohttp, asyncpg, ruamel.yaml"], capture_output=True, timeout=90,
        ).returncode == 0
    except Exception:
        return False


def _bootstrap() -> None:
    """按需 re-exec 到一个能导入 aiohttp/asyncpg 的解释器，无论我们是怎么被拉起来的。

    设备壳取**被测树**的 `.venv`，缺了回退 `command -v python3`；lane 工位 / 沙箱没有 `.venv`，
    回退的系统 python3 缺 aiohttp，于是本体以 `ModuleNotFoundError` 秒败 —— 一道形如产品红、
    实为启动解释器的假红。同类/同修：device_keyboard_scroll（M-901）、device_gw_restart（M-805）。
    """
    # 本道要 `from hermeslink import adapter`（插件）——导入会触发 hermes-agent 的 lazy-install
    # **换解释器**（re-launch 到不带 aiohttp 的 hermes-agent 解释器），换完后本脚本从头再跑、
    # 卡在 `import aiohttp`（ModuleNotFoundError），壳折成 fails=1（读数像产品红）。完整设备扫
    # （run_device_gates.sh:43）导出了这个开关所以从不复发，只有 `--kind check` 单独跑才踩到。
    # 口径同 e2e_test.py:71 / plugin_send_video_test.py：在导入插件**之前**关掉 lazy-install。
    os.environ["HERMES_DISABLE_LAZY_INSTALLS"] = "1"
    if _deps_ok(sys.executable):
        return
    if os.environ.get("HERMESLINK_CHOICE_CARD_BOOTSTRAPPED") == "1":
        return  # 已经 re-exec 过一次 —— 绝不循环
    me = os.path.abspath(sys.executable)
    for cand in (VENV_PY, SRC_REPO / ".venv" / "bin" / "python"):
        if not cand.exists() or os.path.abspath(str(cand)) == me:
            continue
        if not _deps_ok(str(cand)):
            continue
        env = dict(os.environ, HERMESLINK_CHOICE_CARD_BOOTSTRAPPED="1")
        env.pop("PYTHONPATH", None)  # 继承来的 PYTHONPATH 会把树解析错
        sys.stderr.write(f"device_choice_card: {sys.executable} lacks aiohttp/asyncpg/ruamel — "
                         f"re-exec under {cand}\n")
        sys.stderr.flush()
        os.execve(str(cand), [str(cand), "-u", str(Path(__file__).resolve()), *sys.argv[1:]], env)


_bootstrap()

HERMES = "/home/user/.hermes/hermes-agent"
# Plugin from the tree under test, not a hardcoded main checkout (same 口径 as
# plugin_send_document_test.py, M-786): a lane runs this body out of its worktree, and a sandbox does
# not even mount the main worktree, so the old literal `/home/user/hermes_space/hermeslink/plugin`
# was a dead path and `from hermeslink import adapter` failed.
sys.path.insert(0, HERMES)
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "plugin"))

import aiohttp  # noqa: E402

from hermeslink import adapter as adapter_module  # noqa: E402

import devhost

HOST = devhost.HOST  # "" = 本机 adb；远端由 HERMESLINK_DEV_HOST 指定（见 devhost.py）
BASE = os.environ.get("HERMESLINK_GW_BASE", "http://127.0.0.1:9890")
RUN = str(int(time.time()))
NODE = f"cc-node-{RUN}"
PROFILE = f"cc-{RUN}"

OPTIONS = [
    {"value": "A", "label": "A · 「停止」按钮（§15 A2）：顶栏一键叫停正在跑的任务", "style": "primary"},
    {"value": "B", "label": "B · 产物管道（§9-3）：node 生成的文件/截图走正路进 App"},
    {"value": "C", "label": "C · 全量回归体检：设备门禁 + 单测全跑一遍"},
]

results = []


def check(label, ok, detail=""):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def env() -> dict:
    """网关配置：env 文件优先、进程环境兜底（`devhost.env_value`，A-503/M-521 族）。

    旧版直接 `ENV_FILE.read_text()`：宿主/沙箱上 staging env 文件不可读时在 `read_text` 里
    `FileNotFoundError`，**跑在任何断言之前** —— 既不是产品失败也不是断言失败，只是「夹具建不起来」，
    hlopd 只能兜底记 `fails=1`，读起来像产品红（同 device_keyboard_scroll / device_chat_dates 的修复）。
    """
    return {k: devhost.env_value(k)
            for k in ("HERMESLINK_APP_TOKEN", "HERMESLINK_DB_URL")}


def summary() -> int:
    """打收尾 `fails=N` 行 —— 门禁壳（ops/checks/device_choice_card.sh）按它判红/绿。

    为什么 SKIP 也要打（M-901/M-889 同族）：本壳是**手写壳**（不 source device_gate_shell.sh），
    不吃 runner 的 `exit 77 = SKIP` 约定，本体一 `return 77` 就被兜底成 `fails=1`（假红）。
    这里补一行与标准壳同口径的收尾，使 `--kind check` 不再把「设备靶未就绪」读成产品红。
    **exit 77 原样保留**。判据断言/阈值一字未改。
    """
    bad = results.count(False)
    print(f"fails={bad}", flush=True)
    return bad


def ssh(cmd: str, timeout: int = 120) -> str:
    """设备侧命令；本机还是远端由 devhost 决定。"""
    return devhost.shell(cmd, timeout)


def adb(*args: str, timeout: int = 90) -> str:
    return ssh("export PATH=$HOME/android-sdk/platform-tools:$PATH; adb " + " ".join(args), timeout)


def dump_xml() -> str:
    return ssh("export PATH=$HOME/android-sdk/platform-tools:$PATH; adb shell uiautomator dump "
               "/sdcard/c.xml >/dev/null 2>&1; adb shell cat /sdcard/c.xml")


def app_linked(timeout: float = 45.0) -> bool:
    """前置（M-471，**不是断言**）：靶上 App 与网关**真正握手成功**（日志 `linked (hello.ack)`）。

    本道要经网关把一张选择卡送到某 profile、再打开会话读屏；只有 App **已配对并握手成功**这张卡
    才同步得进来。未配对（冷启停在设置页）/ 网关不可达时，旧版把这种**夹具/环境未就绪**读成看起来
    像产品缺陷的 FAIL（"the card was posted"/找不到按钮）。只认握手完成的 `linked (hello.ack)`：
    拨号期的 `endpoint …` 行不算连上（网关不可达时照样打）。SKIP(77) 交回（同 device_keyboard_scroll）。
    """
    deadline = time.time() + timeout
    while True:
        logs = adb("shell", "logcat", "-d", "-s", "HermesLink:V")
        if "linked (hello.ack)" in (logs or ""):
            return True
        if time.time() >= deadline:
            return False
        time.sleep(2.0)


class FakeConfig:
    def __init__(self, extra):
        self.extra = extra


def bounds_of(xml: str, needle: str):
    """(x1, y1, x2, y2) of the button that shows `needle`, or None.

    uiautomator reports the clickable Button and its inner Text as separate nodes, and which one
    matches first depends on the label's length — so take the WIDEST match, which is the button.
    """
    boxes = [
        tuple(int(v) for v in m.groups())
        for m in re.finditer(
            r'text="' + re.escape(needle) + r'[^"]*"[^>]*bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"',
            xml,
        )
    ]
    if not boxes:
        return None
    return max(boxes, key=lambda b: (b[2] - b[0]) * (b[3] - b[1]))


async def main() -> int:
    # 前置（M-471 同族，**不是断言**）：`--kind check` 的设备 run 从设备壳直达本体、**绕过** guarded
    # 入口的装包/env_repair。靶上（本机 adb）没有在线设备时，旧版走本机/远端 adb → `devhost.ToolError`
    # 冒成 traceback，被**手写壳**折成 `fails=1`（假红）。`device_present()` 只问「宿主上有没有设备」
    # （<0.1s，`check_serial=False`，不抛）—— 没有就 SKIP（同 device_keyboard_scroll / device_app_not_prod）。
    if not devhost.device_present():
        print("SKIP  device_choice_card: 靶上（或本机 adb）没有在线设备 —— 未配置设备靶，本道判不了，"
              "属夹具/环境未就绪，不判产品红（先 `ops/dev.sh probe` 确认靶在线 + prepare_device 重配）",
              flush=True)
        summary()
        return 77
    if not devhost.require_app_installed():
        return 1
    if not devhost.require_gateway_env():
        return 1
    # 干净日志窗口 + 冷启，等握手完成的 `linked (hello.ack)`（只认它，拨号期 `endpoint …` 行不算连上）。
    adb("shell", "logcat", "-c")
    adb("shell", "am", "force-stop", "cd.hermes.hermeslink")
    adb("shell", "am", "start", "-n", "cd.hermes.hermeslink/.MainActivity")
    if not app_linked():
        print("SKIP  靶上 App 未连上网关（未配对/未链接）：冷启后 45s 内日志里没有 `linked (hello.ack)`"
              " —— 探针会话同步不进来，本道判不了，属夹具/环境未就绪，不判产品红（先 prepare_device 重配靶）",
              flush=True)
        summary()
        return 77

    cfg = env()
    adapter = adapter_module.HermesLinkAdapter(FakeConfig({
        "server": BASE.replace("http://", "ws://"),
        "token": devhost.node_credential(NODE),
        "node": NODE,
        "profiles": [PROFILE],
        "reconnect_backoff": "0.5",
    }))
    assert await adapter.connect(), "adapter failed to connect"
    await asyncio.sleep(1.0)
    res = await adapter.send_choice_options(chat_id=PROFILE, title="接下来先做哪一项？",
                                            text="", options=OPTIONS)
    check("the card was posted", res.success, str(res.error or ""))
    await asyncio.sleep(1.0)

    adb("shell", "am", "force-stop", "cd.hermes.hermeslink")
    await asyncio.sleep(1.0)
    adb("shell", "am", "start", "-n", "cd.hermes.hermeslink/.MainActivity",
        "--es", "hl_open_profile", PROFILE, "--es", "hl_open_node", NODE)
    # 前置（**不是断言**）：等卡渲染出来再读屏。旧版固定等 7s 再单次 dump —— 冷启动慢 /
    # 消息同步 + 插入动画期间会读成 "label not found in the dump"（实测 run 20261210-145042-3aeb
    # FAIL 50.6s，而同一本体在 run 20261210-143307-0444 通过 ⇒ 抖动）。同 device_chat_dates 的
    # open_chat() 轮询、device_client_at_order 的 seed 前置（M-801 同族）。**下面宽度 / 堆叠 /
    # 挤压断言一字未改**，只把「等卡出现」改成有界轮询。
    await asyncio.sleep(7.0)
    deadline = time.time() + 30.0
    xml = dump_xml()
    while not any(bounds_of(xml, o["label"][:6]) for o in OPTIONS) and time.time() < deadline:
        await asyncio.sleep(1.0)
        xml = dump_xml()

    screen = re.search(r'bounds="\[0,0\]\[(\d+),(\d+)\]"', xml)
    screen_w = int(screen.group(1)) if screen else 1080

    # The button, not its label: uiautomator emits the inner Text as its own node, and a one-line
    # label reports the text's own width while a wrapped one reports the button's — measuring those
    # two against each other says "the third button is narrow" when it is only centred.
    clickable = [
        tuple(int(v) for v in m.groups())
        for m in re.finditer(r'clickable="true"[^>]*bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', xml)
    ]

    def button_for(box):
        x1, y1, x2, y2 = box
        holders = [c for c in clickable
                   if c[0] <= x1 and c[1] <= y1 and c[2] >= x2 and c[3] >= y2]
        return min(holders, key=lambda c: (c[2] - c[0]) * (c[3] - c[1])) if holders else None

    boxes = []
    for opt in OPTIONS:
        needle = opt["label"][:6]
        text_box = bounds_of(xml, needle)
        box = button_for(text_box) if text_box else None
        boxes.append(box)
        if box:
            x1, y1, x2, y2 = box
            w, h = x2 - x1, y2 - y1
            check(f"option {opt['value']} is a real button", w >= 0.6 * screen_w and h >= 40,
                  f"{w}x{h}px of {screen_w}px wide")
        else:
            check(f"option {opt['value']} is on screen", False, "label not found in the dump")

    if all(boxes):
        ys = [b[1] for b in boxes]
        check("long labels stack one per row", ys == sorted(ys) and len(set(ys)) == 3, f"tops={ys}")
        widths = [b[2] - b[0] for b in boxes]
        check("no option is squeezed to a sliver",
              min(widths) >= 0.6 * screen_w, f"widths={widths}")

    await adapter.disconnect()
    subprocess.run(
        ["docker", "exec", "hermeslink-pg", "psql", "-U", "hermeslink", "-d", devhost.db_name(), "-qc",
         f"DELETE FROM messages WHERE node_id = '{NODE}';"
         f"DELETE FROM profiles WHERE node_id = '{NODE}';"
         f"DELETE FROM manifest WHERE node_id = '{NODE}';"
         f"DELETE FROM nodes WHERE node_id = '{NODE}';"],
        check=False, capture_output=True,
    )
    print("cleanup: probe rows removed")

    bad = results.count(False)
    print(f"\n{len(results) - bad}/{len(results)} passed")
    summary()
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
