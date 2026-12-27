#!/usr/bin/env python3
"""会话详情页的聚合端点：``GET /api/v1/chats/{node}/{profile}``（设计见 ``docs/PROFILE-PAGE.md``）。

判据四组：
  1. 鉴权：不带 token → 401（公开路由清单里没有它）；
  2. 身份：不存在的 (node, profile) → 404，而不是 200 + 空数字；
  3. 形状：真会话返回身份/在线/最近活动/模型目录（带 ``fetched_at``）/附件四桶；
  4. 计数：四桶之和 == 库里这套 (node, profile) 的附件条目总数（同一次请求的读数，
     不拿客户端缓存目录的数冒充）。

桶的判据（扩展名优先于 MIME）单独用同一批样例断言 —— 服务端是这套判据的唯一实现，
S3 客户端只显示它给的四桶，不另写一套分类。

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/chat_detail_test.py

需要 hermeslink-gw.service 在跑。只读：不写任何行、不改设备状态。
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import devhost  # noqa: E402  (硬护栏：导入即拒绝指向生产的 base)

import aiohttp  # noqa: E402
import asyncpg  # noqa: E402

from hermeslink_gateway.app import Gateway  # noqa: E402

ENV_FILE = Path("/home/user/.hermes/hermeslink-gw-staging.env")
BASE = devhost.gw_base()

results: list[bool] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f" — {detail}" if detail else ""))


def env() -> dict:
    data = {}
    for line in ENV_FILE.read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            k, _, v = line.partition("=")
            data[k.strip()] = v.strip()
    return data


# 同一批样例两端共用（客户端在 S3 用它筛 tab；服务端用它算计数）。
BUCKET_SAMPLES = [
    ("photo.JPG", "application/octet-stream", "image"),
    ("scan.heic", "", "image"),
    ("clip.mov", "", "video"),
    ("talk.webm", "application/octet-stream", "video"),
    ("report.md", "application/octet-stream", "document"),
    ("notes.txt", "text/plain", "document"),
    ("book.xlsx", "", "document"),
    ("backup.zip", "", "archive"),
    ("data.tar.gz", "", "archive"),
    ("dump.7z", "application/octet-stream", "archive"),
    ("blob", "image/png", "image"),
    ("blob-no-type", "", "document"),
]


async def db_attachment_total(dsn: str, node: str, profile: str) -> int:
    conn = await asyncpg.connect(dsn)
    try:
        rows = await conn.fetch(
            "SELECT attachments FROM messages WHERE node_id = $1 AND profile = $2"
            " AND attachments IS NOT NULL", node, profile,
        )
    finally:
        await conn.close()
    total = 0
    for row in rows:
        atts = row["attachments"]
        if isinstance(atts, str):
            try:
                atts = json.loads(atts)
            except (TypeError, ValueError):
                continue
        total += len([a for a in (atts or []) if isinstance(a, dict)])
    return total


async def main() -> int:
    cfg = env()
    token = cfg["HERMESLINK_APP_TOKEN"]
    headers = {"Authorization": f"Bearer {token}"}

    async with aiohttp.ClientSession() as session:
        # 1) 鉴权
        async with session.get(f"{BASE}/api/v1/chats/node-1/default") as r:
            check("无 token → 401", r.status == 401, f"status={r.status}")

        # 2) 未知身份 → 404
        async with session.get(
            f"{BASE}/api/v1/chats/no-such-node/no-such-profile", headers=headers
        ) as r:
            body = await r.text()
            check("未知 (node, profile) → 404", r.status == 404, f"status={r.status} {body[:80]}")

        # 3) 真会话：先从 contacts 里挑一对真实存在、且带附件的
        async with session.get(f"{BASE}/api/v1/contacts", headers=headers) as r:
            contacts = (await r.json()).get("contacts") or []
        check("contacts 有会话可测", bool(contacts), f"{len(contacts)} 行")

        dsn = cfg["HERMESLINK_DB_URL"]
        # 挑附件最多的那对：只有 1 条附件的会话翻不出第 2 页，"翻页不丢不重"就等于没测。
        pair = None
        best = 0
        for row in contacts:
            node, profile = row["node_id"], row["profile"]
            total_here = await db_attachment_total(dsn, node, profile)
            if total_here > best:
                best = total_here
                pair = (node, profile)
        pair = pair or ((contacts[0]["node_id"], contacts[0]["profile"]) if contacts else None)
        check("找到一对真实会话", pair is not None, str(pair))

        if pair:
            node, profile = pair
            async with session.get(f"{BASE}/api/v1/chats/{node}/{profile}", headers=headers) as r:
                detail = await r.json()
                status = r.status
            check("真会话 → 200", status == 200, f"status={status}")
            check(
                "身份字段齐全",
                detail.get("node") == node and detail.get("profile") == profile,
                f"{detail.get('node')}/{detail.get('profile')}",
            )
            check("online 是布尔", isinstance(detail.get("online"), bool), str(detail.get("online")))
            check("带 last_seen 键（值可为 null）", "last_seen" in detail, str(detail.get("last_seen")))

            ver = detail.get("versions") or {}
            check(
                "组件版本三字段齐全（hermes / plugin / plugin_expected）",
                {"hermes", "plugin", "plugin_expected"} <= set(ver),
                str(ver),
            )
            check(
                "插件版本来自节点上报（未上报时为空串，不编造）",
                isinstance(ver.get("plugin"), str),
                repr(ver.get("plugin")),
            )

            model = detail.get("model") or {}
            providers = model.get("providers") or []
            check(
                "模型目录带 providers + 上报时间",
                isinstance(providers, list) and "fetched_at" in model,
                f"providers={len(providers)} fetched_at={model.get('fetched_at')}",
            )
            if providers:
                check(
                    "有目录就必须有上报时间（否则前端无法显示\"最后上报 N 分钟前\"）",
                    isinstance(model.get("fetched_at"), int),
                    str(model.get("fetched_at")),
                )

            counts = (detail.get("counts") or {}).get("attachments") or {}
            want = {"image", "video", "document", "archive"}
            check("四桶齐全", set(counts) == want, str(sorted(counts)))
            check(
                "四桶都是整数",
                all(isinstance(v, int) for v in counts.values()),
                str(counts),
            )
            total = await db_attachment_total(dsn, node, profile)
            check(
                "四桶之和 == 库里的附件条目数",
                sum(counts.values()) == total,
                f"sum={sum(counts.values())} db={total}",
            )

            # 3b) 附件分页（S3）：翻完每一桶，条目数必须等于该桶的计数，且 (seq,index) 不重复。
            for bucket in sorted(want):
                seen: list[tuple[int, int]] = []
                names: list[str] = []
                cursor = None
                pages = 0
                while True:
                    query = f"?bucket={bucket}&limit=5"
                    if cursor:
                        query += f"&cursor={cursor}"
                    async with session.get(
                        f"{BASE}/api/v1/chats/{node}/{profile}/attachments{query}", headers=headers
                    ) as r:
                        body = await r.json()
                    pages += 1
                    for it in body.get("items") or []:
                        seen.append((int(it["seq"]), int(it["index"])))
                        names.append(str(it.get("name") or ""))
                        if it.get("bucket") != bucket:
                            check(f"{bucket} 桶里混入了 {it.get('name')}（{it.get('bucket')}）", False)
                    cursor = body.get("next")
                    if not cursor or pages > 200:
                        break
                check(
                    f"{bucket} 分页总数 == 计数",
                    len(seen) == counts.get(bucket, 0),
                    f"pages={pages} items={len(seen)} count={counts.get(bucket)}",
                )
                check(f"{bucket} 分页无重复", len(seen) == len(set(seen)), f"{len(seen)} vs {len(set(seen))}")
                if bucket == "archive":
                    exts = (".zip", ".rar", ".7z", ".tar", ".gz", ".tgz", ".bz2", ".xz")
                    bad = [n for n in names if not n.lower().endswith(exts)]
                    check("压缩包桶里每条都是压缩扩展名", not bad, "; ".join(bad[:3]))
                if bucket == "image":
                    exts = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic", ".bmp")
                    bad = [n for n in names if not n.lower().endswith(exts)]
                    check("图片桶里每条都是图片扩展名", not bad, "; ".join(bad[:3]))

            # 3c) 畸形参数 → 400（不是静默退回默认值，更不是 500）
            async with session.get(
                f"{BASE}/api/v1/chats/{node}/{profile}/attachments?bucket=weird", headers=headers
            ) as r:
                check("未知桶 → 400", r.status == 400, f"status={r.status}")
            async with session.get(
                f"{BASE}/api/v1/chats/{node}/{profile}/attachments?limit=abc", headers=headers
            ) as r:
                check("limit=abc → 400", r.status == 400, f"status={r.status}")
            async with session.get(
                f"{BASE}/api/v1/chats/{node}/{profile}/attachments?cursor=zzz", headers=headers
            ) as r:
                check("cursor=zzz → 400", r.status == 400, f"status={r.status}")

    # 4) 桶判据（扩展名优先于 MIME）
    bad = []
    for name, mime, expected in BUCKET_SAMPLES:
        got = Gateway._attach_bucket(name, mime)
        if got != expected:
            bad.append(f"{name}({mime or '-'}) → {got}, 期望 {expected}")
    check(f"桶判据 {len(BUCKET_SAMPLES)} 条样例", not bad, "; ".join(bad))

    passed, total_checks = sum(results), len(results)
    print(f"\n{passed}/{total_checks} … {total_checks - passed} failed")
    return 0 if passed == total_checks else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
