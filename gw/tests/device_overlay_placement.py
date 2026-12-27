#!/usr/bin/env python3
"""Device gate: the chat status overlay must occupy layout space, not cover the first bubble (#108).

实测量法：浮层（模型/provider 条）与列表里**视觉最上面那条**消息气泡各取一个矩形，
判据是 `overlay.bottom + 4 <= bubble.top`（4px 抗锯齿余量）。失败时打印
`OVERLAP overlapPx=<n>` 并以 1 退出。

夹具：建一个一次性 (node, profile)，用节点 WS 播 30 条 `seed NN`，深链进会话。
收尾时删掉本节点的 messages/profiles/nodes，不留噪音给 owner。

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_overlay_placement.py
    python3 gw/tests/device_overlay_placement.py --self-check   # 只验矩形判据，不碰设备
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import time
from pathlib import Path

import devhost  # 硬护栏：导入即拒绝指向生产的 base

BASE = devhost.gw_base()
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
RUN = str(int(time.time()))
NODE = f"ovl-node-{RUN}"
PROFILE = f"ovl-{RUN}"
ROWS = 30
MARGIN_PX = 4
OVERLAY_WORDS = ("send /model to see", "发 /model 查看")
results: list[bool] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def judge(overlay: tuple[int, int, int, int], bubble: tuple[int, int, int, int]) -> tuple[bool, int]:
    """(气泡是否完全在浮层下方, 交叠像素)。允许 MARGIN_PX 的抗锯齿误差。"""
    overlap = max(0, overlay[3] + MARGIN_PX - bubble[1])
    return overlap == 0, overlap


def titlebar_texts(nodes: list[dict], overlay_top: int) -> list[str]:
    """标题栏的文本：完全落在状态浮层**上方**的非空文本节点（浮层在标题栏之下、列表之上）。

    #124：标题栏把 node 名打了两次 —— 标题行「profile · node」一次、副标题「node · 在线态」
    一次。判据不能用 `in` 判存在（副标题里恰好含同样的词也会让 `in` 为真，读成"有"），
    必须对标题栏文本**数出现次数**：正确渲染下 node 只出现 1 次。
    """
    return [n["text"] for n in nodes
            if n["text"].strip() and n["box"][3] > n["box"][1] and n["box"][3] <= overlay_top]


def count_occurrences(texts: list[str], needle: str) -> int:
    """needle 在所有标题栏文本里出现的总次数（子串计数，不是 `in` 判存在）。"""
    return sum(t.count(needle) for t in texts)


def self_check() -> int:
    cases = [
        ("clear gap", (0, 100, 980, 136), (0, 160, 980, 220), True),
        ("exactly at margin", (0, 100, 980, 136), (0, 140, 980, 220), True),
        ("covered by overlay", (0, 100, 980, 136), (0, 120, 980, 220), False),
        ("bubble above overlay (bad rects)", (0, 100, 980, 136), (0, 40, 980, 120), False),
    ]
    ok = True
    for name, ovl, bub, want in cases:
        got, overlap = judge(ovl, bub)
        good = got == want
        ok = ok and good
        print(f"{'PASS' if good else 'FAIL'}  {name} — overlay.bottom+{MARGIN_PX} <= "
              f"bubble.top={bub[1]} -> overlapPx={overlap} (want {'pass' if want else 'fail'})")
    # #124: the title-bar occurrence count must flag two renders and pass one, and must NOT
    # mistake "online"/"offline" (or a different node) for a second occurrence of the node.
    n = "ovl-node-42"
    tb_cases = [
        ("duplicate node (title + subtitle)", ["ovl-42", " · ", n, f"{n} · online"], n, 2),
        ("node once (subtitle has only state)", ["ovl-42", " · ", n, "online"], n, 1),
        ("offline state is not a node match", ["ovl-42", " · ", n, "offline"], n, 1),
        ("other node is not a match", ["ovl-42", " · ", n, "ovl-node-99 · online"], n, 1),
    ]
    for name, texts, needle, want in tb_cases:
        got = count_occurrences(texts, needle)
        good = got == want
        ok = ok and good
        print(f"{'PASS' if good else 'FAIL'}  {name} — occurrences({needle!r})={got} "
              f"(want {want})")
    print(f"\nself-check: overlay.bottom + {MARGIN_PX} <= bubble.top, rectangles must not intersect;"
          " node appears exactly once in the title bar")
    return 0 if ok else 1


async def seed(node_tok: str) -> None:
    import aiohttp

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
        for i in range(ROWS):
            await ws.send_str(json.dumps({
                "op": "message", "target": {"profile": PROFILE},
                "msg_id": f"ovl-{RUN}-{i:02d}", "text": f"seed {i:02d}",
            }))
            await asyncio.sleep(0.05)
        await asyncio.sleep(0.5)
        await ws.close()


def cleanup() -> None:
    try:
        import devhost
        db = devhost.db_name()
    except Exception:
        return
    sql = (f"DELETE FROM messages WHERE node_id = '{NODE}';"
           f"DELETE FROM profiles WHERE node_id = '{NODE}';"
           f"DELETE FROM nodes WHERE node_id = '{NODE}';")
    subprocess.run(["docker", "exec", "hermeslink-pg", "psql", "-U", "hermeslink",
                    "-d", db, "-qc", sql], check=False, capture_output=True)


async def main() -> int:
    import device_ui
    import devhost

    node_tok = devhost.node_credential(NODE)
    await seed(node_tok)

    device_ui.adb("shell", "am", "force-stop", device_ui.PKG)
    device_ui.launch_app("--es", "hl_open_profile", PROFILE,
                         "--es", "hl_open_node", NODE, wait=2.0)
    device_ui.dismiss_system_dialogs()

    nodes: list[dict] = []
    for _ in range(12):
        time.sleep(1.5)
        nodes = device_ui.dump_nodes()
        if (any(any(w in n["text"] for w in OVERLAY_WORDS) for n in nodes)
                and any(n["text"].startswith("seed ") for n in nodes)):
            break
    overlay = next((n for n in nodes
                    if n["box"][3] > n["box"][1]
                    and any(w in n["text"] for w in OVERLAY_WORDS)), None)
    bubbles = [n for n in nodes
               if n["box"][3] > n["box"][1] and n["text"].startswith("seed ")]
    if overlay is None or not bubbles:
        check("浮层与首条气泡都在 a11y 树里", False,
              f"overlay={overlay is not None} bubbles={len(bubbles)}")
        return 1
    # reverseLayout 的 XML 行序是自下而上；按 y 取视觉最上面那条才是"首条气泡"。
    bubble = min(bubbles, key=lambda n: n["box"][1])
    ov, bu = overlay["box"], bubble["box"]
    print(f"overlay bounds={ov}  bubble bounds={bu}  text={bubble['text']!r}")

    # #124: node name must appear exactly once in the title bar (title row only). Counting
    # occurrences across the title-bar text — not `in` — so the old subtitle "node · online"
    # reads as a SECOND occurrence and fails, while "online"/"offline" alone passes.
    tb = titlebar_texts(nodes, ov[1])
    occurrences = count_occurrences(tb, NODE)
    check("标题栏里 node 只出现一次", occurrences == 1,
          f"NODE={NODE!r} 出现 {occurrences} 次；标题栏文本={tb!r}")
    ok, overlap = judge(ov, bu)
    check("浮层与首条气泡矩形不相交", ok, f"overlay.bottom={ov[3]} + {MARGIN_PX} vs bubble.top={bu[1]}")
    if not ok:
        print(f"OVERLAP overlapPx={overlap}")
    return 0 if all(results) else 1


if __name__ == "__main__":
    if "--self-check" in sys.argv[1:]:
        sys.exit(self_check())
    try:
        code = asyncio.run(main())
    except Exception:
        import traceback
        traceback.print_exc()
        code = 1
    finally:
        cleanup()
    sys.exit(code)
