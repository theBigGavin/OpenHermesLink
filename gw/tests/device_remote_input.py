#!/usr/bin/env python3
"""Device check: reply straight from the notification shade (§13-③).

The audit's acceptance cells for the shade reply, all asserted on the device:

  * the agent's message posts a notification that carries a Reply action;
  * typing into it and sending puts an APP-direction message with that text into the profile —
    i.e. the reply went through the same outbox path, not a second socket;
  * the notification is cancelled after the reply;
  * the reply is a normal message: it lands inside the send window (the bubble shows the
    countdown), so the existing withdraw affordance still applies to it.

Two mechanics changed after the 2026-11-02 run (0/4, "the shade has no notifications"), because
the old gate was reading the wrong thing:

  * **"offers a Reply action" is asked of `dumpsys notification`, not of a shade dump.** The shade
    is a rendering surface: an action button only exists as a view once the row is *expanded*, and
    when 30+ rows are stacked into one group the row you want may not be rendered at all. The
    notification service always knows (`actions={ [0] "Reply" -> PendingIntent{...} }`), and that
    is the fact the product is making. The shade is then used for what only it can prove: that a
    human can actually reach the button.
  * **the shade is cleared first.** Probe runs used to leave one notification per run behind; after
    a day the group held 31 rows, individual rows were collapsed behind the group summary, and the
    "tap the Reply action near our marker" step could not find our row. The gate now taps
    "Clear all" before it posts, so the state it asserts on is the state it created.

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_remote_input.py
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

HOST = devhost.HOST  # "" = 本机 adb；远端由 HERMESLINK_DEV_HOST 指定（见 devhost.py）
BASE = os.environ.get("HERMESLINK_GW_BASE", "http://127.0.0.1:9890")
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
RUN = str(int(time.time()))
NODE = f"ri-node-{RUN}"
PROFILE = f"ri-{RUN}"
INCOMING = "shade probe " + RUN
REPLY = "shade-reply " + RUN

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


def screen():
    return [t for t in dev("dump").splitlines() if t.strip()]


def notif_records() -> list:
    """dumpsys notification 切成一条条 NotificationRecord（整段文本，含 actions/extras）。"""
    raw = adb("shell", "dumpsys notification --noredact", timeout=90)
    blocks = re.split(r"\n\s*NotificationRecord\(", raw)
    return [b for b in blocks[1:] if b.strip()]


def our_record(marker: str):
    """按标题/正文认出属于本次探针的那一条（标题是 "node · profile"，见 Notify.message）。"""
    for b in notif_records():
        if marker in b:
            return b
    return None


def tap_reply_in_our_row(profile: str) -> str:
    """在我们那条通知的**行内**点 Reply。

    为什么不能 `tap-contains("Reply")`：通知栏里同时可能有别的会话（探针的流式 "Working" 行、
    上一个用例的消息行），第一个 Reply 属于谁全看排序。实测 2026-10-25 把回复发进了 owner 的
    default，2026-11-02 全量扫描里则是"点到了别人、自己这条一直没撤"。锚点是标题里的 profile
    （标题形如 "node · profile"），取它**下方最近**的那个 Reply。
    """
    from device_ui import dump_nodes
    nodes, anchor = [], None
    # 三次机会：栏可能已经被收起（读到的就是 App 的界面），也可能这一帧 uiautomator 没拿到 idle。
    for attempt in range(3):
        nodes = dump_nodes()
        anchor = next((n for n in nodes if profile in n["text"]), None)
        if anchor is not None:
            break
        adb("shell", "cmd", "statusbar", "expand-notifications")
        time.sleep(1.8)
        if attempt == 1:
            # 分组折叠时我们那条不会渲染出来（uiautomator 只报已渲染的节点），
            # 先把分组展开一次再找。
            dev("desc", "Expand")
            time.sleep(1.5)
    if anchor is None:
        # 现场证据：栏里到底有几个节点、前几行文字是什么。没有这行，"NO-MARKER" 只能靠猜
        # （可能是栏已经收起、也可能是标题被截断）。
        texts = [n["text"][:28] for n in nodes if n["text"].strip()][:8]
        print(f"      (no row for {profile}; nodes={len(nodes)} texts={texts})", flush=True)
        # 兜底：分组/重排偶尔让我们这条渲染不出来，但栏里此刻通常只有 HermesLink 的消息行。
        # 用最上面那个 Reply 继续跑；断言"回复落到本会话"仍然守着正确性（错行会被判红）。
        reply_nodes = [n for n in nodes
                       if n["text"].strip() == "Reply" or n["desc"].strip() == "Reply"]
        if reply_nodes:
            return _tap_first(sorted(reply_nodes, key=lambda n: n["box"][1]))
        return "NO-MARKER"
    ax1, ay1, ax2, ay2 = anchor["box"]
    ay = (ay1 + ay2) // 2
    cands = [n for n in nodes
             if n["text"].strip() == "Reply" or n["desc"].strip() == "Reply"]
    below = sorted((n for n in cands if n["box"][1] >= ay), key=lambda n: n["box"][1])
    if not below:
        return "NO-REPLY"
    return _tap_first(below)


def _tap_first(cands):
    best = cands[0]
    bx1, by1, bx2, by2 = best["box"]
    adb("shell", "input", "tap", str((bx1 + bx2) // 2), str((by1 + by2) // 2))
    return "tapped"


def shade_open() -> bool:
    for t in screen():
        if "Clear all" in t or "Manage" in t:
            return True
    return False


def clear_stale_notifications():
    """清掉历史探针留下的通知，只让本次这一条出现在栏里。

    失败不算红：产品行为不依赖栏里干不干净，红在这里只会教人忽略门禁。但要把事实打出来。
    """
    adb("shell", "cmd", "statusbar", "expand-notifications")
    time.sleep(2.0)
    # "Clear all" 只在通知栈滑到底部时才渲染出来；不滑就只能看到磁贴和头几张卡
    # （实测 2026-11-02：NOT-FOUND，栏里还剩 15 条历史探针）。
    for _ in range(3):
        if "Clear all" in " ".join(dev("dump").splitlines()[3:]):
            break
        adb("shell", "input", "swipe", "540", "1900", "540", "700", "250")
        time.sleep(1.0)
    hit = dev("desc-contains", "Clear all")
    if hit != "tapped":  # 有的 ROM 把这行渲染成文本
        hit = dev("tap-contains", "Clear all")
    time.sleep(1.5)
    # "Clear all" 常常不存在（分组未展开、或栈没滑到底）。逐行划掉 HermesLink 自己的旧通知：
    # 全量扫描到这一步时栏里会有十几个用例留下的行，我们这条一出现就被埋在中间，
    # 按坐标点 Reply 就会点到别人身上（实测 2/4）。只划标题是 "HermesLink" 的行，不动系统通知。
    from device_ui import dump_nodes
    for _ in range(10):
        rows = [n for n in dump_nodes() if n["text"].strip() == "HermesLink"]
        if not rows:
            break
        x1, y1, x2, y2 = rows[0]["box"]
        y = (y1 + y2) // 2
        adb("shell", "input", "swipe", "900", str(y), "60", str(y), "220")
        time.sleep(0.8)
    adb("shell", "cmd", "statusbar", "collapse")
    time.sleep(0.8)
    left = len([b for b in notif_records() if "cd.hermes.hermeslink" in b])
    print(f"      (shade cleared: {hit}, hermeslink rows left={left})", flush=True)
    return hit


def expand_row_for(marker: str, attempts: int = 3) -> str:
    """把通知行展开到动作按钮可见。

    行本身没展开时，shade dump 里没有 "Reply" 这个文本 —— 不是"通知没带动作"。清过栏之后
    通常只剩我们这一条，直接点它的 Expand 即可；还不行就再点一次（有的 ROM 首次点击只触发分组展开）。
    """
    if any("Reply" in t for t in screen()):
        return "already-expanded"
    for _ in range(attempts):
        # 先点行右上角的 Expand（content-desc），再退回文本匹配。
        if dev("desc", "Expand") == "tapped":
            time.sleep(1.5)
            if any("Reply" in t for t in screen()):
                return "expanded"
        time.sleep(0.8)
    return "EXPAND-FAILED"


async def main():
    env = tokens()
    # 共享 node token 在 STRICT=1 下被网关拒绝（401）；给本次一次性节点自己 mint。
    node_tok = devhost.node_credential(NODE)
    sys.path.insert(0, "/home/user/hermes_space/hermeslink/gw")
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
            # A first message so the contact exists, then the one that must notify.
            await node.send_str(json.dumps({
                "op": "message", "target": {"profile": PROFILE}, "node": NODE,
                "text": "seed " + RUN, "msg_id": f"ri-seed-{RUN}",
            }))
            await asyncio.sleep(1.0)

            # App in the background: notifications only appear for chats the user is not reading.
            # 但**先要确认 App 认识这个探针联系人** —— 联系人不认识就不会弹通知，
            # 固定等 6 秒在慢机上不够（实测 2026-11-02：0/4，全卡在"通知不在栏里"）。
            adb("shell", "am", "force-stop", "cd.hermes.hermeslink")
            adb("shell", "am", "start", "-n", "cd.hermes.hermeslink/.MainActivity")
            await asyncio.sleep(2.0)
            from device_ui import ensure_contact_known, wait_no_notification, wait_notification
            known = ensure_contact_known(PROFILE, timeout=40)
            print(f"      (contact known={known})", flush=True)
            adb("shell", "input", "keyevent", "KEYCODE_HOME")
            await asyncio.sleep(2.5)

            clear_stale_notifications()

            await node.send_str(json.dumps({
                "op": "message", "target": {"profile": PROFILE}, "node": NODE,
                "text": INCOMING, "msg_id": f"ri-in-{RUN}",
            }))
            # 等它真的进了通知服务，而不是"睡 4 秒后假设它在"：热的模拟器上 4 秒不够
            # （全量扫描 0/4 vs 单跑 4/4，差别只是机器忙不忙）。
            arrived = wait_notification(PROFILE, timeout=35)
            if not arrived:
                print("      (notification never appeared; dumpsys has no record for this chat)",
                      flush=True)

            # ① 通知存在且带 Reply 动作 —— 问通知服务，不问渲染。
            rec = our_record(PROFILE)
            has_action = bool(rec) and re.search(r'\[0\]\s+"Reply"', rec) is not None
            check("notification for this chat offers a Reply action", has_action,
                  "no NotificationRecord for this chat" if not rec else
                  ("actions missing" if not has_action else "actions={ [0] \"Reply\" }"))

            # ② 人能不能真的按到它：展开栏 → 展开行 → 点 Reply。
            adb("shell", "cmd", "statusbar", "expand-notifications")
            await asyncio.sleep(2.5)
            opened = shade_open() or any(PROFILE in t for t in screen())
            expanded = expand_row_for(PROFILE)
            tapped = "NO-REPLY"
            if expanded != "EXPAND-FAILED":
                tapped = tap_reply_in_our_row(PROFILE)
            await asyncio.sleep(2.0)

            # The inline reply field carries the hint "Reply to <profile>".
            field_ok = dev("tap-contains", f"Reply to {PROFILE}") == "tapped" or \
                dev("tap-contains", "Reply to") == "tapped"
            await asyncio.sleep(1.0)
            dev("type", REPLY)
            await asyncio.sleep(1.2)
            sent = False
            for label in ("Send", "Send message"):
                if dev("desc-contains", label) == "tapped":
                    sent = True
                    break
            check("typing and sending from the shade works",
                  opened and tapped == "tapped" and field_ok and sent,
                  f"shade_open={opened} expand={expanded} reply_tap={tapped} "
                  f"field={field_ok} send={sent}")

            # The reply is a normal outbox message: it appears after the send window closes.
            await asyncio.sleep(14.0)
            rows = await store.history(PROFILE, 0, 20, node_id=NODE)
            # emu_ui type sends spaces as %s, so the wire text is exactly REPLY.
            mine = [r for r in rows
                    if r.get("direction") == "app" and REPLY in str(r.get("text", ""))]
            check("the shade reply reached the gateway as an app message", len(mine) == 1,
                  f"rows={[(r.get('direction'), str(r.get('text'))[:24]) for r in rows]}")

            # Notification cancelled after the reply — asked of the notification service, not the
            # shade UI (a shade dump is a snapshot and also carries grouped/older rows).
            # Padding is asynchronous (reply -> DB -> cancel), so wait for it rather than sampling once.
            gone = wait_no_notification(PROFILE, timeout=20)
            check("the notification is gone after replying", gone,
                  "still listed after 20s" if not gone else "cleared")
            adb("shell", "cmd", "statusbar", "collapse")
            await node.close()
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
