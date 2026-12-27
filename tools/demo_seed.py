#!/usr/bin/env python3
"""演示数据：给截图用的干净内容（中性主机名、自洽的命令与说明）。

直接写库（seq 与时间都可控），节点 socket 只用来维持在线状态、typing 与审批卡。

    HERMESLINK_GW_ENV=~/.hermes/hermeslink-demo.env .venv/bin/python tools/demo_seed.py
"""

import asyncio
import datetime as dt
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, "/home/user/hermes_space/hermeslink/gw")

import aiohttp

from hermeslink_gateway.store import Store

ENV = Path("/home/user/.hermes/hermeslink-demo.env")
BASE = "http://127.0.0.1:8893"

cfg = {}
for line in ENV.read_text().splitlines():
    if "=" in line and not line.startswith("#"):
        k, _, v = line.partition("=")
        cfg[k.strip()] = v.strip()

NOW = int(time.time() * 1000)

# (node, profile, [(direction, text, minutes_ago)])
PLAN = [
    ("work-mac", "ops", [
        ("app", "帮我把 staging 的发布脚本跑一遍，先跑测试再发", 26),
        ("node", "先跑测试套件，349 个用例全绿，用时 2 分 11 秒。\n\n接下来是发布：构建 → 增量补丁 → 上传 → 校验。", 24),
        ("app", "测试过了就发", 23),
        ("node", "发布中：\n\n- 构建 0.9.1 (412)，10.3 MB\n- 增量补丁 2.7 MB，覆盖 412 台设备\n- 校验 sha256 与服务端一致", 21),
        ("node", "✅ 发布完成。灰度 10% 已经开始，回滚入口在维护页。", 20),
    ]),
    ("home-storage", "backup", [
        ("app", "昨晚的备份跑完了吗？", 8),
        ("node", "跑完了。\n\n- 归档 2.1 GB，耗时 4 分 12 秒\n- 校验：逐表计数与 manifest 一致\n- 保留最近 14 天", 6),
        ("app", "那顺手把三个月前的清理掉", 5),
        ("node", "要清理的归档有 3 个（合计 4.8 GB）。删掉不能恢复，我放进审批卡等你确认。", 4),
    ]),
    ("cloud-server", "deploy", [
        ("app", "网关内存现在多少？", 12),
        ("node", "常驻 412 MB，峰值 780 MB（昨天 21:40 的一次批量同步）。", 10),
        ("app", "重启一下网关", 3),
        ("node", "已重启：1.8 秒恢复，89 个会话无中断，连接数重新爬到 96。", 2),
    ]),
]


async def main() -> int:
    store = Store(cfg["HERMESLINK_DB_URL"])
    await store.connect()

    # 清掉上一轮演示数据（只动 demo 库）
    for node, profile, _ in PLAN:
        await store.pool.execute("DELETE FROM messages WHERE node_id=$1", node)
        await store.pool.execute("DELETE FROM profiles WHERE node_id=$1", node)

    for node, profile, turns in PLAN:
        await store.upsert_node(node, "demo", [profile])
        for direction, text, minutes_ago in turns:
            at = NOW - minutes_ago * 60_000
            when = dt.datetime.fromtimestamp(at / 1000, tz=dt.timezone.utc)
            await store.pool.execute(
                """INSERT INTO messages (node_id, profile, direction, msg_id, text, kind,
                                        created_at, client_at_ms)
                   VALUES ($1,$2,$3,$4,$5,'message',$6,$7)""",
                node, profile, direction, f"demo-{node}-{at}", text, when,
                at if direction == "app" else None,
            )

    async with aiohttp.ClientSession() as session:
        sockets = {}
        for node, profile, _ in PLAN:
            ws = await session.ws_connect(
                BASE.replace("http", "ws") + "/node",
                headers={"Authorization": "Bearer " + cfg["HERMESLINK_NODE_TOKEN"]},
            )
            await ws.send_str(json.dumps({
                "op": "hello", "protocol": 1, "node": node, "profiles": [profile], "since_seq": 0,
            }))
            sockets[node] = ws
        await asyncio.sleep(0.6)

        # 审批卡（cloud-server/deploy）
        await sockets["cloud-server"].send_str(json.dumps({
            "op": "approval", "target": {"profile": "deploy"}, "session_key": f"demo-{NOW}",
            "subkind": "exec",
            "command": "find /srv/backups -type f -mtime +90 -delete",
            "description": "清理 3 个超过 90 天的归档（4.8 GB）",
            "text": "这一步删掉就不能恢复。",
            "actions": [
                {"label": "Approve once", "style": "primary", "choice": "once"},
                {"label": "Deny", "style": "secondary", "choice": "deny"},
            ],
        }))
        await asyncio.sleep(0.5)
        # 列表里 work-mac 显示"正在干活"
        await sockets["work-mac"].send_str(json.dumps({
            "op": "typing", "target": {"profile": "ops"}, "node": "work-mac", "active": True,
        }))

        print(f"seeded {sum(len(t) for _, _, t in PLAN)} rows; sockets stay open 600s", flush=True)
        await asyncio.sleep(600)
        for ws in sockets.values():
            await ws.close()

    await store.close()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
