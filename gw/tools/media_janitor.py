#!/usr/bin/env python3
"""媒体生命周期 janitor：隔离无人引用的媒体，**不删**，只有显式 --purge 才清。

背景（issue #27）：巡检每小时红 —— media 目录里躺着 13 个没有任何 `messages.attachments`
引用的文件（最大 2.6MB，最早 2400+ 分钟前上传）。上传成功 ≠ 送达：agent 上传了文件、核了
sha、日志说"已挂进附件"，但 `messages.attachments` 里一条都没有，用户什么也没收到。

口径（owner 拍板）：**24 小时未被引用 → 隔离（移动，不删）；隔离 7 天后才允许清**。

子命令：
    scan    找出"未引用且 mtime 早于 --older-than（默认 24h）"的媒体文件，只读。
            --dry-run 只打印 `orphans=N bytes=M`，不列明细、不改盘。
    run     把命中的文件**原子移动**到隔离目录，每个文件写一条审计事件，**不删任何文件**。
            --dry-run 打印 `orphans=N bytes=M` 但不移动、不写审计。
    purge   清隔离目录里 mtime 早于 --days（默认 7）的文件。这是唯一会删文件的地方。

隔离目录默认在媒体目录**外面**（同一文件系统）：
    <media_dir>/../media-quarantine/<YYYYMMDD>/
不能放在 media 目录里：巡检 `check_orphan_media.py` 用 `MEDIA_DIR.glob("*")`，子目录会被当成
一个孤立文件（马上又变新红）。可用 --quarantine 覆盖。

幂等：同一 media_id 重复跑不重复记审计事件；`.name` / `.part` 跳过；不跟随符号链接。

    PYTHONPATH=gw .venv/bin/python gw/tools/media_janitor.py scan --dry-run
    PYTHONPATH=gw .venv/bin/python gw/tools/media_janitor.py run
    PYTHONPATH=gw .venv/bin/python gw/tools/media_janitor.py purge --days 7
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Set

DEFAULT_MEDIA_DIR = Path(os.environ.get("HERMESLINK_MEDIA_DIR", "/home/user/hermeslink/media"))
DEFAULT_APP_MANIFEST = Path("~/.hermes/hermeslink-latest-app.json").expanduser()
DEFAULT_ENV_FILE = Path(os.environ.get("HERMESLINK_GW_ENV", "~/.hermes/hermeslink-gw.env")).expanduser()
DEFAULT_OLDER_THAN = "24h"
DEFAULT_PURGE_DAYS = 7
QUARANTINE_PARENT = "media-quarantine"
AUDIT_KIND = "media_quarantine"

# media_id 是 secrets.token_urlsafe(18)，恒为 24 个 [A-Za-z0-9_-]。与巡检同一判据：
# 只扫 attachments/media 两列（不扫 text），避免正文里的 24 字符串误判为引用。
MEDIA_ID_RE = re.compile(r"[A-Za-z0-9_-]{24}")
SKIPPED_SUFFIXES = (".name", ".part")


def parse_duration(spec: str) -> int:
    """`24h` / `7d` / `30m` / `900s` / `900` → 秒。纯数字当秒。"""
    spec = str(spec).strip().lower()
    if not spec:
        raise ValueError("empty duration")
    m = re.fullmatch(r"(\d+)([smhdw])?", spec)
    if not m:
        raise ValueError(f"bad duration: {spec!r} (use e.g. 24h, 7d, 900s)")
    value = int(m.group(1))
    unit = m.group(2) or "s"
    return value * {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}[unit]


def read_env_file(path: Path) -> Dict[str, str]:
    """KEY=VALUE 行，缺文件不报错。"""
    data: Dict[str, str] = {}
    if not path.exists():
        return data
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        data[key.strip()] = value.strip().strip('"').strip("'")
    return data


def resolve_db_url(cli: Optional[str]) -> str:
    if cli:
        return cli
    env = os.environ.get("HERMESLINK_DB_URL", "").strip()
    if env:
        return env
    return read_env_file(DEFAULT_ENV_FILE).get("HERMESLINK_DB_URL", "").strip()


def resolve_media_dir(cli: Optional[str]) -> Path:
    if cli:
        return Path(cli).expanduser()
    return Path(os.environ.get("HERMESLINK_MEDIA_DIR", str(DEFAULT_MEDIA_DIR))).expanduser()


def resolve_app_manifest(cli: Optional[str]) -> Path:
    """`--app-manifest` 显式路径优先，否则 `$HERMESLINK_APP_LATEST_FILE`，再否则缺省路径。"""
    if cli:
        return Path(cli).expanduser()
    return Path(os.environ.get("HERMESLINK_APP_LATEST_FILE", str(DEFAULT_APP_MANIFEST))).expanduser()


def default_quarantine_dir(media_dir: Path, now: Optional[datetime] = None) -> Path:
    day = (now or datetime.now()).strftime("%Y%m%d")
    return media_dir.parent / QUARANTINE_PARENT / day


def media_files(media_dir: Path) -> List[Path]:
    """媒体目录里的正牌媒体文件：跳过 `.name`/`.part`、跳过目录、不跟随符号链接。"""
    if not media_dir.is_dir():
        return []
    out: List[Path] = []
    for entry in media_dir.iterdir():
        if entry.suffix in SKIPPED_SUFFIXES:
            continue
        if entry.is_symlink():
            continue
        if not entry.is_file():
            continue
        out.append(entry)
    return out


def find_orphans(
    media_dir: Path, referenced: Set[str], cutoff_s: float
) -> List[Path]:
    """未引用且 mtime 早于 cutoff 的媒体文件（含 .name 侧车一起移，但只按主文件判）。"""
    return [
        p for p in media_files(media_dir)
        if p.stat().st_mtime < cutoff_s and p.stem not in referenced
    ]


async def referenced_ids(conn) -> Set[str]:
    """所有消息引用过的 media_id。扫 attachments + 旧 media 两列的文本，与巡检同判据。"""
    ids: Set[str] = set()
    rows = await conn.fetch(
        "SELECT COALESCE(attachments::text, '') || ' ' || COALESCE(media, '') AS blob FROM messages"
    )
    for row in rows:
        ids.update(MEDIA_ID_RE.findall(row["blob"] or ""))
    return ids


def manifest_referenced_ids(path: Path) -> Set[str]:
    """App 更新清单里引用到的 media id —— 与消息同一套 `MEDIA_ID_RE` 判据（#42）。

    发布件/补丁是「用户装 App」的产物，不是消息附件；janitor 只扫 `messages.attachments`
    与 `messages.media` 两列会把它们当孤儿隔离，等于更新通道自己吃掉自己。清单由
    `app/tools/publish.sh` 写、`handle_app_version` 读，`url` / `patch.url` 里的 id 在
    `/m/<id>` 段（可能是带 `exp/sig` 的签名链接），所以直接对清单文本跑 MEDIA_ID_RE 抓 id，
    不另写一套解析。

    清单不存在/读不到 → **不算引用**，但打印一行说明：『查不到』不等于『没问题』，也不该
    让 janitor 直接崩。返回空集。巡检侧（`check_orphan_media.py`）复用本函数，不要各写一遍。
    """
    if not path.exists():
        print(f"!! app manifest not found: {path} — its media ids are NOT counted as referenced",
              file=sys.stderr)
        return set()
    try:
        text = path.read_text()
    except OSError as exc:
        print(f"!! cannot read app manifest {path}: {exc} — its media ids are NOT counted as referenced",
              file=sys.stderr)
        return set()
    return set(MEDIA_ID_RE.findall(text))


async def audit_recorded(conn, media_id: str) -> bool:
    """该 media_id 是否已经记过 media_quarantine 事件（幂等）。"""
    return bool(await conn.fetchval(
        "SELECT 1 FROM audit WHERE tool_name = $1 AND args->>'media_id' = $2 LIMIT 1",
        AUDIT_KIND, media_id,
    ))


async def forget_hash_rows(conn, media_ids: List[str]) -> int:
    """删除 `media_hashes` 里这些 media_id 的行，返回删除的行数。

    与 `gw/hermeslink_gateway/store.py::media_forget_hash` 同一不变量：宁可有文件没行，
    不能有行没文件 —— 有行没文件会让 `/media/check` 永远答 exists，客户端跳过上传，
    链接 404 到永远（且重传也无法修复）。janitor 挪走或删掉一份媒体时，必须把它的
    hash 行一起抹掉。
    """
    if not media_ids:
        return 0
    rows = await conn.fetch(
        "DELETE FROM media_hashes WHERE media_id = ANY($1::text[]) RETURNING media_id",
        list(media_ids),
    )
    return len(rows)


async def record_quarantine(conn, media_id: str, nbytes: int, reason: str,
                            src: Path, dst: Path) -> bool:
    """写一条审计事件；已记过则跳过（返回 False 表示未新增）。"""
    if await audit_recorded(conn, media_id):
        return False
    args = {
        "media_id": media_id,
        "bytes": nbytes,
        "reason": reason,
        "path": str(dst),
        "from": str(src),
    }
    await conn.execute(
        """
        INSERT INTO audit (node_id, tool_name, args, result_summary)
        VALUES ($1, $2, $3::jsonb, $4)
        """,
        "gateway", AUDIT_KIND, json.dumps(args),
        f"media {media_id} quarantined ({nbytes} bytes)",
    )
    return True


def atomic_move(src: Path, dst: Path) -> None:
    """同一文件系统上的原子移动（os.replace）。带 .name 侧车一起搬。"""
    dst.parent.mkdir(parents=True, exist_ok=True)
    os.replace(src, dst)
    sidecar = src.with_suffix(".name")
    if sidecar.exists():
        os.replace(sidecar, dst.with_suffix(".name"))


def quarantine_orphans(orphans: List[Path], quarantine_dir: Path) -> Dict[str, object]:
    """把孤立文件移进隔离目录；返回 {moved, bytes, skipped}。"""
    moved = 0
    nbytes = 0
    for src in orphans:
        dst = quarantine_dir / src.name
        nbytes += src.stat().st_size
        atomic_move(src, dst)
        moved += 1
    return {"moved": moved, "bytes": nbytes}


def purge_quarantine(quarantine_dir: Path, days: int) -> Dict[str, object]:
    """删隔离目录里 mtime 早于 `days` 天的文件（含 .name 侧车）。这是唯一删文件的路径。"""
    if not quarantine_dir.is_dir():
        return {"deleted": 0, "bytes": 0, "ids": []}
    cutoff = time.time() - days * 86400
    deleted = 0
    nbytes = 0
    ids: List[str] = []
    for entry in quarantine_dir.iterdir():
        if entry.is_symlink() or not entry.is_file():
            continue
        if entry.suffix == ".name":
            continue
        if entry.stat().st_mtime >= cutoff:
            continue
        nbytes += entry.stat().st_size
        ids.append(entry.stem)
        entry.unlink()
        sidecar = entry.with_suffix(".name")
        if sidecar.exists():
            sidecar.unlink()
        deleted += 1
    return {"deleted": deleted, "bytes": nbytes, "ids": ids}


async def _run(args: argparse.Namespace) -> int:
    media_dir = resolve_media_dir(args.media_dir)

    if args.command in ("scan", "run"):
        db_url = resolve_db_url(args.db_url)
        if not db_url:
            print("!! no HERMESLINK_DB_URL (pass --db-url or set the env file)", file=sys.stderr)
            return 2
        import asyncpg
        conn = await asyncpg.connect(db_url)
        try:
            referenced = await referenced_ids(conn)
            referenced |= manifest_referenced_ids(resolve_app_manifest(args.app_manifest))
            cutoff = time.time() - parse_duration(args.older_than)
            orphans = find_orphans(media_dir, referenced, cutoff)
            total = sum(p.stat().st_size for p in orphans)

            if args.command == "scan":
                if args.dry_run:
                    print(f"orphans={len(orphans)} bytes={total}")
                else:
                    for p in orphans:
                        print(f"ORPHAN {p.stem} {p.stat().st_size} B  {p}")
                    print(f"orphans={len(orphans)} bytes={total}")
                return 0

            # run
            if args.dry_run:
                print(f"orphans={len(orphans)} bytes={total}")
                return 0

            quarantine_dir = (Path(args.quarantine).expanduser() if args.quarantine
                              else default_quarantine_dir(media_dir))
            # 移动前先记下 (media_id, bytes, src, dst)：移动后 src 已不在，读不到大小。
            moved = [(p.stem, p.stat().st_size, p, quarantine_dir / p.name) for p in orphans]
            result = quarantine_orphans(orphans, quarantine_dir)

            # 文件已经挪走了，现在把 hash 行一起抹掉：宁可有文件没行，不能有行没文件
            # （否则 /media/check 会一直答 exists，客户端跳过上传，链接 404 到永远）。
            forgot = await forget_hash_rows(conn, [media_id for media_id, _, _, _ in moved])

            recorded = 0
            for media_id, size, src, dst in moved:
                if await record_quarantine(
                    conn, media_id, size, f"unreferenced for {args.older_than}", src, dst,
                ):
                    recorded += 1
        finally:
            await conn.close()

        print(f"orphans={result['moved']} bytes={result['bytes']} "
              f"quarantine={quarantine_dir} audit_events={recorded} hash_rows_forgotten={forgot}")
        return 0

    # purge
    quarantine_dir = (Path(args.quarantine).expanduser() if args.quarantine
                      else default_quarantine_dir(media_dir))
    result = purge_quarantine(quarantine_dir, args.days)
    forgot = 0
    if result["ids"]:
        db_url = resolve_db_url(args.db_url)
        if db_url:
            import asyncpg
            try:
                conn = await asyncpg.connect(db_url)
            except Exception as exc:  # purge 主职是删文件；db 不可达只跳过 hash 清理
                print(f"!! cannot reach db to forget hash rows: {exc}", file=sys.stderr)
            else:
                try:
                    forgot = await forget_hash_rows(conn, result["ids"])
                finally:
                    await conn.close()
        else:
            print("!! no HERMESLINK_DB_URL for purge; hash rows left untouched", file=sys.stderr)
    print(f"purged={result['deleted']} bytes={result['bytes']} "
          f"hash_rows_forgotten={forgot} quarantine={quarantine_dir}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", metavar="{scan,run,purge}")

    for name in ("scan", "run"):
        sp = sub.add_parser(name, help="find / quarantine unreferenced media")
        sp.add_argument("--media-dir", default=None, help="media dir (default $HERMESLINK_MEDIA_DIR)")
        sp.add_argument("--app-manifest", default=None,
                        help="app update manifest (default $HERMESLINK_APP_LATEST_FILE / ~/.hermes/hermeslink-latest-app.json)")
        sp.add_argument("--older-than", default=DEFAULT_OLDER_THAN, help="age threshold (default 24h)")
        sp.add_argument("--db-url", default=None, help="postgres DSN (default $HERMESLINK_DB_URL / env file)")
        sp.add_argument("--dry-run", action="store_true", help="print orphans=N bytes=M only, write nothing")
        if name == "run":
            sp.add_argument("--quarantine", default=None,
                            help="quarantine dir (default <media>/../media-quarantine/<YYYYMMDD>)")

    pp = sub.add_parser("purge", help="delete quarantine files older than --days")
    pp.add_argument("--media-dir", default=None, help="media dir (only used for the default quarantine path)")
    pp.add_argument("--quarantine", default=None, help="quarantine dir (default <media>/../media-quarantine/<YYYYMMDD>)")
    pp.add_argument("--db-url", default=None, help="postgres DSN (used to forget orphaned hash rows)")
    pp.add_argument("--days", type=int, default=DEFAULT_PURGE_DAYS, help="delete files older than N days (default 7)")

    args = ap.parse_args()
    if not args.command:
        ap.print_help()
        return 2
    return asyncio.run(_run(args))


if __name__ == "__main__":
    raise SystemExit(main())
