#!/usr/bin/env python3
"""Device check: the chat can reach the true BOTTOM when the last bubble is taller than the
viewport (owner report 2026-10-23: "没法滚动到底部，总是自动向上滚动到最后一个气泡顶部" — only
when the screen is too short for the bubble).

Root cause: every tail scroll used `animateScrollToItem(index)` with the default offset 0, which
pins the row's TOP to the viewport top. For a row taller than the viewport that is not the end of
the content: the tail lines stay below the fold, and each arriving stream chunk re-fired the
follow effect and yanked the view back to the bubble's head. Fix: offset Int.MAX_VALUE, clamped
to the real maximum scroll = last row bottom-aligned (scrollToTail, the grow-follow effect, and
the initial jump when it targets the tail).

Why the assertion is a screenshot equivalence, not a text/bounds read:
  * uiautomator reports a long bubble as ONE node carrying the whole text, so "the last line is
    visible" cannot be read from the dump (all 200 lines are "present");
  * its bounds are the clipped intersection with the list, which is identical whether the list
    sits at the tail or in the middle of the bubble.
  Ground truth is therefore pixels: capture the state under test, then scroll by hand until the
  content stops moving (the true bottom), and require the two frames of the chat area to match.
  Head-anchored vs tail-anchored frames differ by hundreds of text rows — impossible to confuse.

Measured A/B on 0.1.107 -> 0.1.108 with this scenario (screenshots, read back with vision):
  0.1.107: open showed T004..T046 of a 200-line answer (bubble head; tail unreachable);
  0.1.108: open showed T157..T200 (tail).

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_tall_bubble.py
"""

import asyncio
import json
import os
import re
import subprocess
import sys
import tempfile
import time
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
    if os.environ.get("HERMESLINK_TALL_BUBBLE_BOOTSTRAPPED") == "1":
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
        env["HERMESLINK_TALL_BUBBLE_BOOTSTRAPPED"] = "1"
        sys.stderr.write(f"device_tall_bubble: {sys.executable} lacks aiohttp/asyncpg — "
                         f"re-exec under {cand} (PYTHONPATH={VENV_SP or '<none>'})\n")
        sys.stderr.flush()
        os.execve(str(cand), [str(cand), "-u", str(Path(__file__).resolve()), *sys.argv[1:]], env)


_bootstrap()

import aiohttp
from PIL import Image, ImageChops

import devhost

HOST = devhost.HOST  # "" = 本机 adb；远端由 HERMESLINK_DEV_HOST 指定（见 devhost.py）
BASE = os.environ.get("HERMESLINK_GW_BASE", "http://127.0.0.1:9890")
RUN = str(int(time.time()))
NODE = f"tb-node-{RUN}"
PROFILE = f"tb-{RUN}"
SEED = "tall bubble seed " + RUN
LINES = [f"T{i:03d} tall-bubble line {RUN}" for i in range(1, 201)]
FINAL = "\n".join(LINES)

# The chat area between the top bar and the composer (measured on this emulator: bar ends 278,
# composer starts 2204). Cropped to the bubble's own column so the FAB cannot skew the diff.
CROP = (74, 300, 832, 2150)
MAX_MEAN_DIFF = 6.0     # same scroll position; JPEG-free PNG should be ~0, allow AA slop
MIN_MEAN_DIFF = 3.0     # a genuinely different scroll position is hundreds of rows apart

results = []
shots = []


def check(label, ok, detail=""):
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def tokens():
    """保留名字给调用点：配置改从 devhost 读（文件优先，退回进程环境）。"""
    return {"HERMESLINK_DB_URL": devhost.db_url()}


def adb(*args: str, timeout: int = 60) -> str:
    """设备侧 adb；本机还是远端由 devhost 决定。"""
    return devhost.shell("adb " + " ".join(args), timeout).strip()


def ui_dump() -> str:
    adb("shell", "uiautomator", "dump", "/sdcard/ui.xml")
    return adb("shell", "cat", "/sdcard/ui.xml", timeout=30)


def shot(tag: str) -> Image.Image:
    remote = f"/tmp/tb-{tag}.png"
    devhost.run(f"export PATH=$HOME/android-sdk/platform-tools:$PATH; adb exec-out screencap -p > {remote}", 90)
    local = os.path.join(tempfile.gettempdir(), f"tb-{tag}.png")
    devhost.pull(remote, local)
    shots.append(local)
    return Image.open(local).convert("RGB").crop(CROP)


def mean_diff_body(a: Image.Image, b: Image.Image) -> float:
    """比较"会话主体"，忽略底部最后一行的高度带。

    打字指示器（三点动画）是流式期间的瞬态行：它出现或消失会让整段内容上下位移一行
    （12dp×2.75 ≈ 33px —— 正是门禁反复出现的 34.02）。断言的是"视口还在不在尾部"，
    不是"打字行在不在"，所以把它裁掉；真滚走是几百行的差别，裁掉底部不会误判。
    """
    h = min(a.size[1], b.size[1])
    band = max(0, h - 150)
    return mean_diff(a.crop((0, 0, a.size[0], band)), b.crop((0, 0, b.size[0], band)))


def mean_diff(a: Image.Image, b: Image.Image) -> float:
    diff = ImageChops.difference(a, b)
    hist = diff.convert("L").histogram()
    total = sum(i * n for i, n in enumerate(hist))
    return total / float(a.size[0] * a.size[1])


def _composer_top(xml: str) -> int:
    """输入框顶端 y：FAB 一定在它**上面**。"""
    m = re.search(r'<node[^>]*text="Message[^"]*"[^>]*bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', xml)
    if not m:
        m = re.search(r'<node[^>]*text="消息[^"]*"[^>]*bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', xml)
    return int(m.group(2)) if m else 10_000


def _fab_box(xml: str):
    """跳到最新的那个圆钮：小、可点、在下半屏、且在输入框上方最靠右的一个。

    以前只按"下半屏里第一个 90–400px 的可点节点"取，取的其实是回形针附件按钮 ——
    于是"点 ↓"把附件面板点开了，截图差 100（实测 2026-11-02，back 那张里躺着 Attach image 弹窗）。
    """
    top = _composer_top(xml)
    best = None
    for m in re.finditer(r'<node[^>]*clickable="true"[^>]*bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', xml):
        x1, y1, x2, y2 = map(int, m.groups())
        if not (90 <= x2 - x1 <= 400 and 90 <= y2 - y1 <= 400):
            continue
        if y2 > top - 8 or y1 < 1200:
            continue
        if best is None or x1 > best[0]:
            best = (x1, (x1, y1, x2, y2))
    return best[1] if best else None


def fab_present(xml: str) -> bool:
    """The jump-to-bottom control: a small clickable icon above the composer."""
    return _fab_box(xml) is not None


def fab_center(xml: str):
    box = _fab_box(xml)
    if box is None:
        return None
    x1, y1, x2, y2 = box
    return (x1 + x2) // 2, (y1 + y2) // 2


def wait_until_still(tag: str, timeout: float = 8.0) -> Image.Image:
    """等画面停下来，再当成"滚动结束"的定格。

    点「↓」之后是 `animateScrollToItem`，动画时长随距离走；热机器上固定睡 2.2 秒经常拍在动画
    中途，于是"回到底部"被读成"没回到"（实测 2026-11-02 全量扫描 mean_diff=33.68，单跑却绿）。
    断言的目的地，所以必须等它停。
    """
    prev = shot(f"{tag}-settle0")
    deadline = time.time() + timeout
    i = 0
    while time.time() < deadline:
        time.sleep(0.8)
        i += 1
        cur = shot(f"{tag}-settle{i}")
        if mean_diff(prev, cur) < 1.0:
            return cur
        prev = cur
    return prev


def scroll_to_true_bottom(tag: str) -> Image.Image:
    """Swipe up in the gutter until the chat area stops changing; return that frame."""
    prev = shot(f"{tag}-seek0")
    for i in range(1, 9):
        adb("shell", "input", "swipe", "1000", "1600", "1000", "700", "250")
        time.sleep(0.9)
        cur = shot(f"{tag}-seek{i}")
        d = mean_diff(prev, cur)
        if d < 1.0:
            return cur
        prev = cur
    return prev


async def main():
    env = tokens()
    # 共享 node token 在 STRICT=1 下被网关拒绝（401）；给本次一次性节点自己 mint。
    node_tok = devhost.node_credential(NODE)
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
            await node.send_str(json.dumps({
                "op": "message", "target": {"profile": PROFILE}, "node": NODE,
                "text": SEED, "msg_id": f"tb-seed-{RUN}",
            }))
            await asyncio.sleep(0.8)
            await node.send_str(json.dumps({
                "op": "message", "target": {"profile": PROFILE}, "node": NODE,
                "text": FINAL, "msg_id": f"tb-final-{RUN}", "reply_to": f"tb-seed-{RUN}",
            }))
            await asyncio.sleep(1.2)

            adb("shell", "am", "force-stop", "cd.hermes.hermeslink")
            await asyncio.sleep(1.5)
            adb("shell", "am", "start", "-n", "cd.hermes.hermeslink/.MainActivity",
                "--es", "hl_open_profile", PROFILE, "--es", "hl_open_node", NODE)
            # 等的是**气泡**，不是标题栏里的 profile 名：深链一落到会话，标题栏立刻显示
            # `PROFILE`，而 200 行的气泡要等缓存/首屏布局才上屏（本靶实测 ~5–6s）。
            # 旧写法只看到 profile 名就 `shot("open")`，拍到的是**空会话**，再和"手滑到真底"
            # 的那一帧比 → mean_diff ~47（limit 6）→ #1 假红。2026-11-18 实测：at+2s
            # `profile=True bubble=False`；等气泡上屏后 open↔手滑真底 = 0.00（产品无 bug）。
            marker = f"tall-bubble line {RUN}"
            opened = False
            # 有界轮询等气泡上屏：18s 在忙机器上不够（实测 12-11 `chat not laid out after open`），
            # 放到 45s；断言（气泡文本在不在）一字未改 —— 只是给它时间。
            for _ in range(30):
                await asyncio.sleep(1.5)
                xml = ui_dump()
                if PROFILE in xml and marker in xml:
                    opened = True
                    break
            if not opened:
                check("probe chat opened", False,
                      "chat not laid out after open (need profile header + bubble text)")
                return 1
            at_open = shot("open")
            bottom = scroll_to_true_bottom("open")
            # 用 mean_diff_body（裁掉底部最后一行的高度带）而不是整幅 mean_diff：打字指示器等瞬态行
            # 只活在**底部**，它的出现/消失会让整段内容相对参照位移一行（≈33px），整幅比较读到
            # `mean_diff≈35`（12-11 多次红读数 35.18–36.37 全在同一量级）。本体的既有 rationale
            # （见上面 mean_diff_body 的注释）正是「断言的是'视口还在不在尾部'，不是'打字行在不在'」——
            # #2/#3 一直用 mean_diff_body，#1 漏了。位移到别处（真滚走）是几百行的差别，裁底部不会误判。
            d = mean_diff_body(at_open, bottom)
            check("open lands at the true bottom of a taller-than-viewport bubble",
                  d < MAX_MEAN_DIFF, f"mean_diff={d:.2f} (limit {MAX_MEAN_DIFF})")

            # 2) A stream chunk arriving while at the bottom must stay at the bottom.
            await node.send_str(json.dumps({
                "op": "stream", "target": {"profile": PROFILE}, "node": NODE,
                "text": FINAL + "\nT201 streamed line " + RUN, "final": False,
            }))
            # 「typing.」指示器是流式期间的一行，它的出现/消失会让整段内容位移一行
            # （12dp×2.75 ≈ 33px，正是反复出现的差值）。而"跟随"的判据只能拿手滑到底的帧当参照，
            # 所以测量前必须让两帧处在同一状态：把这一轮流式结束（final），等打字行消失、画面停住。
            # 断言因此精确表述为：**流式到达并结束之后，视口仍在真底** —— 这正是 owner 报的那个
            # "它自己跳走"，也覆盖"根本没跟随"。
            stream_frame = {
                "op": "stream", "target": {"profile": PROFILE}, "node": NODE,
                "text": FINAL + "\nT201 streamed line " + RUN, "final": True,
            }
            await node.send_str(json.dumps(stream_frame))
            for _ in range(20):
                if "typing" not in " ".join(ui_dump().splitlines()).lower():
                    break
                await asyncio.sleep(0.5)
            # 探针草稿是**瞬态行**：`STREAM_SILENCE_MS`（10s，Link.kt:81）内没有新帧就自毁。
            # 而这里的参照帧 `bottom2` 要等一串「手滑到底」的截图才拿到 —— 忙机器上（m1-avd 单帧
            # screenshot ~2s）总耗时跨过 10s，草稿在参照帧里已消失，于是「有草稿的 after_chunk」和
            # 「只剩 seed 的 bottom2」逐点比出 ~36 的差（实测 run 20261211-183143-e8cd：d1=0.00、
            # dy=0 —— **不是滚动位移，是内容变了**）。真节点在流式期间每 ~0.8s 就续帧（正是自毁
            # 计时器的存在理由），夹具也照做：测量期间持续续帧让草稿存活。断言 / 阈值一字未改。
            async def _keep_stream_alive():
                while True:
                    await asyncio.sleep(2.0)
                    try:
                        await node.send_str(json.dumps(stream_frame))
                    except Exception:                              # noqa: BLE001
                        return
            keepalive = asyncio.create_task(_keep_stream_alive())
            try:
                # 阻塞的读屏 / 手滑放到线程里跑：否则这串同步循环占住事件循环，上面的续帧任务
                # 一次都排不上（`create_task` 只把协程排进 loop，要等主协程 await 才轮得到），
                # 草稿照样会在测量中途自毁。放线程后 loop 活着，续帧才真正按 2s 生效。
                after_chunk = await asyncio.to_thread(wait_until_still, "chunk", 14)
                bottom2 = await asyncio.to_thread(scroll_to_true_bottom, "chunk")
            finally:
                keepalive.cancel()
                try:
                    await keepalive
                except asyncio.CancelledError:
                    pass
            d2 = mean_diff_body(after_chunk, bottom2)
            check("stream growth stays pinned to the bottom", d2 < MAX_MEAN_DIFF,
                  f"mean_diff={d2:.2f}")

            # 3) Scroll away -> the affordance appears; tapping it returns to the same bottom.
            for _ in range(3):
                adb("shell", "input", "swipe", "1000", "900", "1000", "1700", "250")
            await asyncio.sleep(1.2)
            xml = ui_dump()
            away_shot = shot("away")
            has_fab = fab_present(xml)
            left = mean_diff(away_shot, bottom) > MIN_MEAN_DIFF
            center = fab_center(xml)
            if center is None:
                print("      (no fab box; composer_top=%d)" % _composer_top(xml), flush=True)
                for m in re.finditer(
                        r'<node[^>]*clickable="true"[^>]*bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', xml):
                    a1, b1, a2, b2 = map(int, m.groups())
                    print(f"        clickable box=({a1},{b1},{a2},{b2}) size={a2-a1}x{b2-b1}", flush=True)
            if center:
                adb("shell", "input", "tap", str(center[0]), str(center[1]))
            back = wait_until_still("back")
            # 参照改成"在**同一时刻**用手滑到底"的那一帧：隔着几十秒去比旧的 bottom2，
            # 期间任何瞬态行（typing 三点、草稿行）消失都会让整段内容位移，读成"没回到底"
            # （实测 2026-11-02：三次都是 ~33.5 的稳定差，正好是一行打字指示器的高度）。
            check_bottom = scroll_to_true_bottom("back-check")
            # 参照必须是**当前内容**的底部：前面第 2 步往这个气泡里 stream 了一行，
            # 拿最早的 bottom 当参照，差的那 101 就是新增的文字，不是滚动位置
            # （实测 2026-11-02：mean_diff=101.43 而 left_tail=True，说明确实滑走了也回来了）。
            d3 = mean_diff_body(back, check_bottom)
            check("jump-to-bottom returns to the same bottom",
                  has_fab and left and d3 < MAX_MEAN_DIFF,
                  f"fab={has_fab} left_tail={left} mean_diff={d3:.2f}")

            # 4) Reaching the bottom BY HAND must not be followed by a second, self-inflicted
            #    scroll (owner: "已经到底了，还会马上下滚一下到底，表现为跳一下"). Park the view by
            #    dragging up to the end, then require the frame to stay pixel-identical while
            #    nothing arrives. Before the fix `userScrolledAway` was a key of the follow
            #    effect, so the flag flip re-scrolled once more.
            for _ in range(3):
                adb("shell", "input", "swipe", "1000", "900", "1000", "1700", "250")
            await asyncio.sleep(0.8)
            for _ in range(6):
                adb("shell", "input", "swipe", "1000", "1700", "1000", "900", "250")
                await asyncio.sleep(0.35)
            await asyncio.sleep(1.5)
            parked = shot("parked")
            await asyncio.sleep(2.5)
            still = shot("parked-idle")
            d4 = mean_diff(parked, still)
            check("no self-inflicted jump after reaching the bottom by hand",
                  d4 < 1.0, f"mean_diff={d4:.2f} over 2.5s idle")

            await node.close()
    finally:
        async with store.pool.acquire() as conn:
            await conn.execute("DELETE FROM messages WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM profiles WHERE node_id = $1", NODE)
            await conn.execute("DELETE FROM nodes WHERE node_id = $1", NODE)
        await store.close()

    bad = results.count(False)
    print(f"\n{len(results) - bad}/{len(results)} passed")
    print("shots: " + ", ".join(shots))
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
