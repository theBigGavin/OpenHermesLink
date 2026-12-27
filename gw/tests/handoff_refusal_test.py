#!/usr/bin/env python3
"""门禁：「立即交接」被拒绝时，网关必须说清是哪一种拒绝。

owner 2026-11-02 的真实场景：在一个**没有待交接**的会话里，从会话详情页点「立即交接」，
界面显示"交接已在其他端处理"，聊天里却一条交接消息都没有 —— 因为 CAS 根本没抢到，
而拒绝原因以前被压成 started=false，客户端只能一律翻译成"别处在跑"。

修复后 /api/v1/handoff/start 未抢到时必须回 why：
  no_pending        这个会话没有待交接（点错了地方）
  claimed_elsewhere 另一台设备正在跑（等它跑完）
两者的界面文案完全不同，所以这条区分必须由网关给出、不能靠客户端猜。

链路全真：假节点 hello 注册 profile（不带任何交接状态）→ 真 HTTP POST → 读 why；
然后直接在库里造一条 running 记录 → 再 POST → 读 why。跑完删掉自己造的行。

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/handoff_refusal_test.py
"""

import asyncio
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import aiohttp
import asyncpg

import devhost

BASE = os.environ.get("HERMESLINK_GW_BASE", "http://127.0.0.1:9890")
ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
RUN = str(int(time.time()))
NODE = f"refusal-probe-{RUN}"
PROFILE = f"refusal-probe-{RUN}"

results = []


def check(label, ok, detail=""):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def tokens():
    out = {}
    for line in ENV_FILE.read_text().splitlines():
        if "=" in line and line.startswith("HERMESLINK_"):
            k, v = line.split("=", 1)
            out[k] = v.strip()
    return out


def get_detail(app_token, node, profile):
    req = urllib.request.Request(
        f"{BASE}/api/v1/chats/{node}/{profile}",
        headers={"Authorization": f"Bearer {app_token}"},
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read())


def post_start(app_token, node, profile, manual=False):
    body = {"profile": profile}
    if manual:
        body["manual"] = True
    if node:
        body["node"] = node
    req = urllib.request.Request(
        f"{BASE}/api/v1/handoff/start",
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {app_token}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def resolve(app_token, node, profile):
    req = urllib.request.Request(
        f"{BASE}/api/v1/handoff/resolve",
        data=json.dumps({"node": node, "profile": profile}).encode(),
        headers={"Authorization": f"Bearer {app_token}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


async def register_node(node_token):
    """假节点上报一次 hello，让 /api/v1/handoff/start 认得这个 profile。"""
    async with aiohttp.ClientSession() as session:
        async with session.ws_connect(
            BASE.replace("http", "ws") + "/node",
            headers={"Authorization": f"Bearer {node_token}"},
        ) as ws:
            await ws.send_str(json.dumps({
                "op": "hello", "protocol": 1, "node": NODE,
                "profiles": [PROFILE], "since_seq": 0,
            }))
            await asyncio.sleep(0.8)


def instruction_checks():
    """主动交接的指令不能冒充压缩告警 —— 用户一眼就能看出没有告警（owner 2026-11-02）。"""
    import sys as _sys
    _sys.path.insert(0, "/home/user/hermes_space/hermeslink/gw")
    from hermeslink_gateway.app import _handoff_instruction
    manual = _handoff_instruction("/tmp/h.md", True)
    alert = _handoff_instruction("/tmp/h.md")
    check("主动交接的指令不写「压缩被阻塞」", "压缩阈值" not in manual, manual.splitlines()[0])
    check("主动交接的指令说明是用户要求", "用户要求" in manual, manual.splitlines()[0])
    check("压缩告警路径的指令保持原口径", "压缩阈值" in alert, alert.splitlines()[0])
    check("两条指令都要求写到同一路径并回报 HANDOFF_READY",
          "HANDOFF_READY /tmp/h.md" in manual and "HANDOFF_READY /tmp/h.md" in alert)


async def main():
    env = tokens()
    app_token = env["HERMESLINK_APP_TOKEN"]
    node_token = devhost.node_credential(NODE)
    instruction_checks()
    url = [l.split("=", 1)[1].strip() for l in ENV_FILE.read_text().splitlines()
           if l.startswith("HERMESLINK_DB_URL=")][0]
    conn = await asyncpg.connect(url)
    try:
        await register_node(node_token)

        # 1) 从来没有待交接 —— owner 点的那一次就是这个状态。
        code, body = post_start(app_token, NODE, PROFILE)
        check("从来没 pending 时 started=false", code == 200 and body.get("started") is False,
              f"HTTP {code} {body}")
        check("从来没 pending 时 why=no_pending", body.get("why") == "no_pending", str(body.get("why")))
        # 详情页要能自己读到状态：广播只发给当时订阅了这一对的设备，冷启动的那台收不到。
        detail = get_detail(app_token, NODE, PROFILE)
        check("详情响应里没待交接时 handoff_state 为空",
              detail.get("handoff_state") in (None, "", "resolved"), str(detail.get("handoff_state")))

        # 2) 另一台设备正在跑（running，未过租约）。
        await conn.execute(
            "insert into handoff_state (node_id, profile, state, updated_at) "
            "values ($1, $2, 'running', now()) "
            "on conflict (node_id, profile) do update set state='running', updated_at=now()",
            NODE, PROFILE,
        )
        code, body = post_start(app_token, NODE, PROFILE)
        check("别处在跑时 started=false", code == 200 and body.get("started") is False,
              f"HTTP {code} {body}")
        check("别处在跑时 why=claimed_elsewhere", body.get("why") == "claimed_elsewhere",
              str(body.get("why")))
        detail = get_detail(app_token, NODE, PROFILE)
        check("详情响应里 handoff_state=running（页面据此禁用按钮）",
              detail.get("handoff_state") == "running", str(detail.get("handoff_state")))

        # 3) 主动交接（manual=true）：没有上下文告警也要能开始 —— 主动权在用户手里。
        await conn.execute("delete from handoff_state where node_id=$1 and profile=$2", NODE, PROFILE)
        code, body = post_start(app_token, NODE, PROFILE, manual=True)
        check("主动交接在没有待交接时也能开始", code == 200 and body.get("started") is True,
              f"HTTP {code} {body}")
        resolve(app_token, NODE, PROFILE)

        # 4) 已处理（resolved）读作"没有待交接"，而不是"别处在跑"。
        await conn.execute(
            "update handoff_state set state='resolved', updated_at=now() "
            "where node_id=$1 and profile=$2", NODE, PROFILE)
        code, body = post_start(app_token, NODE, PROFILE)
        check("resolved 时 why=no_pending（不是 claimed_elsewhere）",
              body.get("why") == "no_pending", str(body))
    finally:
        await conn.execute("delete from handoff_state where node_id=$1", NODE)
        await conn.execute("delete from messages where node_id=$1", NODE)
        await conn.execute("delete from nodes where node_id=$1", NODE)
        await conn.close()

    print(f"\n{sum(results)}/{len(results)} passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
