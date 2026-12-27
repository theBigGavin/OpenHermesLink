#!/usr/bin/env python3
"""重复气泡：库里「同 base msg_id + 同方向 + 同文本 + 同媒体」的组数。

为什么要有它：HO-10 的判据是"库里组数=0"。这个数是**数据层**的事实，
两端客户端的折叠只是显示层的兜底 —— 用客户端看不到来证明"没有重复"会自欺。

用法（在网关机，需要 HERMESLINK_DB_URL）：

    python3 tools/check_duplicate_bubbles.py            # 只报数
    python3 tools/check_duplicate_bubbles.py --clean    # 备份后删掉每组里较晚的行

判据行：`dup_groups=N`，N 要能降到 0。

`--clean` 会先把要删的行整行复制到 `messages_dup_backup_<日期>`（同一 schema 里的真表），
再删原行：删错了可以从备份表插回去，不需要重放整个库。这是破坏性操作，脚本只在你显式
传 `--clean` 时动手。
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys

import asyncpg

GROUP_SQL = """
    select split_part(msg_id, ':n', 1) as base,
           direction,
           text,
           coalesce(media, '') as media,
           coalesce(attachments::text, '') as atts,
           count(*) as n,
           min(seq) as keep_seq,
           array_agg(seq order by seq) as seqs
      from messages
     where msg_id is not null and msg_id <> ''
     group by 1, 2, 3, 4, 5
    having count(*) > 1
     order by n desc
"""


async def main(clean: bool) -> int:
    url = os.environ.get("HERMESLINK_DB_URL", "")
    if not url:
        print("没有 HERMESLINK_DB_URL（先 source ~/.hermes/hermeslink-gw.env）")
        return 2
    conn = await asyncpg.connect(url)
    try:
        groups = await conn.fetch(GROUP_SQL)
        total_extra = sum(int(g["n"]) - 1 for g in groups)
        print(f"dup_groups={len(groups)} redundant_rows={total_extra}")
        for g in groups[:10]:
            print(f"  base={g['base'][:12]} dir={g['direction']} n={g['n']} "
                  f"keep_seq={g['keep_seq']} seqs={g['seqs']} text={ (g['text'] or '')[:40]!r}")
        if not clean or not groups:
            return 0 if not groups else 1

        drop = [int(s) for g in groups for s in g["seqs"] if int(s) != int(g["keep_seq"])]
        table = "messages_dup_backup_20261030"
        await conn.execute(f"""
            create table if not exists {table} (like messages including all)
        """)
        moved = await conn.execute(
            f"insert into {table} select * from messages where seq = any($1::bigint[])", drop)
        print(f"backup: {moved}")
        deleted = await conn.execute(
            "delete from messages where seq = any($1::bigint[])", drop)
        print(f"delete: {deleted}")
        left = await conn.fetchval("select count(*) from (" + GROUP_SQL + ") t")
        print(f"dup_groups={left}")
        return 0 if left == 0 else 1
    finally:
        await conn.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--clean", action="store_true", help="备份后删掉冗余行（破坏性）")
    sys.exit(asyncio.run(main(ap.parse_args().clean)))
