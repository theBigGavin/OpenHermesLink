#!/usr/bin/env python3
"""「自己发的消息不该弹出 ↓ 浮动按钮」（owner 2026-11-03）。

浮动按钮是"你还没看到的别人的消息"的入口（Telegram/WhatsApp/Slack 一致）。发送本身就意味着
你在最新位置，所以自己的消息不进计数。旧实现是 `messages.count { seq > seenSeq }`，不分方向 ——
服务端回执那条 seq 更大，发完立刻弹「↓ 1」。

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_send_no_pill.py
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import aiohttp  # noqa: E402

import devhost  # noqa: E402
import device_ui  # noqa: E402

BASE = os.environ.get("HERMESLINK_GW_BASE", "http://127.0.0.1:9890")
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
RUN = str(int(time.time()))
NODE = f"np-node-{RUN}"
PROFILE = f"np-{RUN}"
# 必须 ASCII：`adb shell input text` 打不进非 ASCII，中文会让"文字落进输入框"那一步反复重试，
# 每次重试都要 dump 一次无障碍树 —— 整道门禁因此跑到 430s 超时（2026-11-03 实测两次）。
# 这条用例要验的是"自己发的不弹 ↓"，与文字内容无关。
SENT = f"sent by me {RUN}"
results: list[bool] = []
_labels: list[str] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    results.append(bool(ok))
    _labels.append(label)
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def env() -> dict:
    out = {}
    for line in ENV_FILE.read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            k, _, v = line.partition("=")
            out[k.strip()] = v.strip()
    return out


def texts() -> list[str]:
    return [n["text"] for n in device_ui.dump_nodes() if n["text"].strip()]


def pill() -> str | None:
    """屏幕上有没有 ↓ 浮动按钮（带数字或不带数字）。"""
    # 按钮在无障碍树里通常是**只有 content-desc 的图标**：dump 出来是 "Jump to newest"，
    # 不是 "↓"。只按字形找等于永远找不到 —— 这条门禁之前两格"没有 ↓"是**假绿**
    # （2026-11-03 实测：屏上明明有 "Jump to newest"，pill() 却返回 None）。
    for t in texts():
        s = t.strip()
        if s.startswith("↓") or s.startswith("\\u2193") or "Jump to newest" in s or "跳到最新" in s:
            return t
    return None


async def main() -> int:
    cfg = env()
    # Store 从**被测树**导入，不硬编码主仓路径（否则 lane 工位里跑的是主仓的 Store，读数不描述
    # 被测树）。同 M-774 口径：device_ui.gw_dir() = 本文件所在树的 gw/。
    sys.path.insert(0, device_ui.gw_dir())
    from hermeslink_gateway.store import Store

    store = Store(cfg["HERMESLINK_DB_URL"])
    await store.connect()
    await store.upsert_node(NODE, "test", [PROFILE])

    async with aiohttp.ClientSession() as session:
        node = await session.ws_connect(
            BASE.replace("http", "ws") + "/node",
            headers={"Authorization": "Bearer " + devhost.node_credential(NODE)},
        )
        await node.send_str(json.dumps({
            "op": "hello", "protocol": 1, "node": NODE, "profiles": [PROFILE], "since_seq": 0,
        }))
        await asyncio.sleep(1.0)
        for i in range(12):
            await node.send_str(json.dumps({
                "op": "message", "target": {"profile": PROFILE}, "node": NODE,
                "text": f"seed {i:02d}", "msg_id": f"np-{RUN}-{i}",
            }))
        await asyncio.sleep(1.5)

        device_ui.adb("shell", "am", "force-stop", "cd.hermes.hermeslink")
        time.sleep(1.0)
        device_ui.adb("shell", "am", "start", "-n", "cd.hermes.hermeslink/.MainActivity",
                      "--es", "hl_open_profile", PROFILE, "--es", "hl_open_node", NODE)

        # 等聊天打开（首屏最多 ~6s）
        opened = False
        for _ in range(12):
            await asyncio.sleep(1.0)
            if any(t.startswith("seed 11") for t in texts()):
                opened = True
                break
        check("the probe chat is open at the tail", opened, " | ".join(texts())[:100])
        # 先把会话带到**真正的尾部**：种子消息是入站的，打开会话会停在第一条未读，
        # 那时"有 ↓"是正确行为，拿它当发送前基线会把两个概念混在一起。
        for _ in range(4):
            p0 = pill()
            if p0 is None:
                break
            # pill() 返回的是 dump 里 text-or-desc：本行 App 的 ↓ 按钮是**只有 content-desc 的图标**
            # （ChatScreen.kt:1922 contentDescription=R.string.jump_to_newest），`tap-contains` 只匹配
            # text 字段 → 找不到；所以图标走 desc-contains，字形（"↓ N"）才走 tap-contains。
            # 旧代码这里调的是未定义的 `dev()`（NameError），一旦会话停在第一条未读、屏上有 ↓ 就整道崩。
            if "Jump" in (p0 or ""):
                device_ui.ui("desc-contains", "Jump to newest")
            else:
                device_ui.ui("tap-contains", "↓")
            await asyncio.sleep(1.2)
        check("no pill before sending (chat is at the tail, nothing unread below)",
              pill() is None, str(pill()))

        # 发一条自己的消息
        device_ui.ui("tap-contains", f"Message {PROFILE}")
        await asyncio.sleep(1.5)
        device_ui.ui("type", SENT)
        # 打字要落到输入框里才算数：键盘刚弹起来时 input text 会丢（实测两次都是"发送了空消息"）
        typed = False
        for _ in range(10):
            await asyncio.sleep(0.6)
            if SENT in " | ".join(texts()):
                typed = True
                break
            device_ui.ui("type", SENT)
        check("the text landed in the composer", typed, " | ".join(texts())[:80])
        device_ui.ui("desc", "Send")

        appeared = False
        for _ in range(12):
            await asyncio.sleep(1.0)
            if SENT in " | ".join(texts()):
                appeared = True
                break
        check("the message I sent is on screen", appeared, " | ".join(texts())[:120])

        # 关键判据：发完不许出现 ↓ 浮动按钮（自己的消息不算"没看到的新消息"）
        await asyncio.sleep(1.5)
        p = pill()
        check("sending does not raise the ↓ pill", p is None, f"pill={p!r}")
        # 并且视口仍在最新（自己刚发的那条在最下面可见）
        # 失败时要把"到底屏上有没有我这句"打出来：整屏前 120 字经常正好截掉刚发的那条，
        # 只看截断文本会把"在屏上但被截断"读成"不在屏上"。
        visible = texts()
        tail_seen = any(SENT in t for t in visible)
        # 失败时同时带出 app 自己的渲染行：`render profile=… msgs/outbox/timeline` 能区分
        # "列表被清空" 和 "列表还在、只是滚走了"。
        log = device_ui.adb("logcat", "-d", "-s", "HermesLink")
        renders = [l.split("HermesLink: ")[-1][:90] for l in log.splitlines() if "render profile=" in l][-3:]
        # 本道有 6 条 check，账本（hlopd）只留**末条 PASS/FAIL 的 detail** 当读数 —— 前 5 条谁红
        # 就会被末条盖掉、读不出来（2026-12-03 实测 run 20261203-010753-11c3：120s 红，读数却只
        # 显示本条 detail，看不出是"发送未上屏"）。把已失败的前置断言并进末条 detail，红时读数自明。
        failed_before = [l for l, r in zip(_labels, results) if not r]
        check("the viewport stayed at the tail after sending", tail_seen,
              f"sent_node={[t for t in visible if 'sent by me' in t][:2]} "
              f"last={visible[-3:] if visible else []} renders={renders}"
              + (f" failed_before={failed_before}" if failed_before else ""))

        await node.close()

    # 夹具必须自清（M-813，2026-12-11）：本道过去从不删服务端行，每跑一次就往**共享 staging
    # DB** 的 `profiles` 表漏一个 (node, profile)。App 把整张联系人表塞进**一个** hello/subscribe
    # 帧，一旦超过网关 `/app` 的 MAX_TEXT_LEN=65536 就被 1009 关链、什么都不订阅（实测 2026-12-11：
    # App logcat `unread counts n=1764` + 每 ~5s `link ended: closed 1009`）—— 这就是
    # device_contacts_subscribe 被读成产品红/抖动的放大器。按**前缀**删（不只删本轮 NODE）：一次
    # 清掉历史 run 泄漏的残留。设备门禁串行执行、前缀该门禁独占，不会误删并发夹具（同
    # device_queue_nav 的 drop_seed 口径）。
    async with store.pool.acquire() as conn:
        purged = 0
        for table in ("messages", "profiles", "nodes"):
            status = await conn.execute(f"DELETE FROM {table} WHERE node_id LIKE 'np-node-%'")
            try:
                purged += int(status.split()[-1])
            except (ValueError, IndexError):
                pass
    print(f"cleanup: purged {purged} leaked np-node-% rows", flush=True)

    passed = sum(results)
    print(f"\nPASS count: {passed}")
    if passed != len(results):
        print(f"FAIL count: {len(results) - passed}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
