#!/usr/bin/env python3
"""media_janitor 门禁：孤立媒体被隔离、不误伤引用/年轻/.part，审计留痕，purge 清空。

夹具（只写 staging 的媒体目录，绝不碰生产目录）：
  * referenced  —— 被 messages.attachments 引用、mtime 老（25h）：不得被隔离
  * orphan      —— 未引用、mtime 老（25h）：唯一该被隔离的
  * young       —— 未引用、mtime 年轻（5min）：不得被隔离
  * orphan.part —— 未引用、mtime 老：`.part` 必须原地不动

断言链：
  --dry-run 报 1 个 → run 隔离 1 个、审计 +1 行、其余原地 → 再跑一次不重复记审计 →
  purge --days 0 清空隔离目录 → 复算同一判据 orphans=0（并跑 infra 巡检，路径缺失则跳过）。

    cd ~/hermes_space/hermeslink/gw/tests
    HERMES_DISABLE_LAZY_INSTALLS=1 ~/hermes_space/hermeslink/.venv/bin/python media_orphan_janitor.py
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import secrets
import shutil
import subprocess
import sys
import time
from pathlib import Path

import aiohttp

import devhost

JANITOR = str(Path(__file__).resolve().parents[1] / "tools" / "media_janitor.py")
INFRA_CHECK = Path("/home/user/hermes_space/hermeslink-infra/tools/check_orphan_media.py")
OLDER_THAN = "24h"
AUDIT_KIND = "media_quarantine"

results: list[bool] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f" — {detail}" if detail else ""))


def env() -> dict:
    data = {}
    for line in devhost.gw_env_file().read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            k, _, v = line.partition("=")
            data[k.strip()] = v.strip()
    return data


def janitor(*args: str, cwd: str = "") -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, JANITOR, *args], capture_output=True, text=True, cwd=cwd or None,
    )


async def _insert_reference(conn, node: str, profile: str, media_id: str) -> None:
    await conn.execute(
        "INSERT INTO messages (node_id, profile, direction, kind, attachments) "
        "VALUES ($1, $2, 'app', 'message', $3::jsonb)",
        node, profile, json.dumps([{"media_id": media_id}]),
    )


async def _audit_count(conn, media_id: str) -> int:
    return int(await conn.fetchval(
        "SELECT count(*) FROM audit WHERE tool_name = $1 AND args->>'media_id' = $2",
        AUDIT_KIND, media_id,
    ))


async def main() -> int:
    import asyncpg

    cfg = env()
    db_url = cfg.get("HERMESLINK_DB_URL", "")
    if not db_url:
        print("!! HERMESLINK_DB_URL missing in " + str(devhost.gw_env_file()))
        return 1
    media_dir = devhost.media_dir()
    media_dir.mkdir(parents=True, exist_ok=True)

    run = str(int(time.time()))
    node = f"janitor-{run}"
    referenced_id = secrets.token_urlsafe(18)   # 24 chars, referenced by a message
    orphan_id = secrets.token_urlsafe(18)        # 24 chars, unreferenced + old
    young_id = secrets.token_urlsafe(18)         # 24 chars, unreferenced + young
    part_id = secrets.token_urlsafe(18)          # 24 chars, only a .part
    stale_id = secrets.token_urlsafe(18)         # 24 chars, a hash row with no file on disk
    manifest_ref_id = secrets.token_urlsafe(18)  # 24 chars, referenced by the app manifest (release/patch)
    manifest_orphan_id = secrets.token_urlsafe(18)  # 24 chars, unreferenced + old (must be quarantined)

    now = time.time()
    old = now - 25 * 3600        # 25h — clearly older than --older-than 24h
    young = now - 5 * 60         # 5min — clearly younger

    files = {
        "referenced": (media_dir / f"{referenced_id}.jpg", b"x" * 10, old),
        "orphan": (media_dir / f"{orphan_id}.pdf", b"y" * 20, old),
        "young": (media_dir / f"{young_id}.png", b"z" * 30, young),
        "part": (media_dir / f"{part_id}.part", b"p" * 5, old),
    }
    for path, data, mtime in files.values():
        path.write_bytes(data)
        os.utime(path, (mtime, mtime))

    # 隔离目录放在 media 目录同一文件系统上（父目录），但不落进 media 目录本身。
    quarantine_dir = media_dir.parent / f"media-quarantine-gate-{run}"
    # #42：更新通道夹具的目录/清单/隔离区 —— 定义在 try 外，保证 finally 里一定能引用到。
    manifest_dir = media_dir.parent / f"media-app-manifest-gate-{run}"
    app_manifest = media_dir.parent / f"app-latest-gate-{run}.json"
    manifest_quarantine = media_dir.parent / f"media-quarantine-app-manifest-gate-{run}"

    conn = await asyncpg.connect(db_url)
    try:
        await _insert_reference(conn, node, run, referenced_id)

        # A. A hash row whose blob is gone must answer exists:false and be forgotten — otherwise the
        # client skips the upload and the attachment 404s forever (the 2026-11-05 image-gate red).
        stale_sha = hashlib.sha256(("check-orphan-" + run).encode()).hexdigest()
        await conn.execute(
            "INSERT INTO media_hashes (sha256, media_id, bytes) VALUES ($1, $2, $3)",
            stale_sha, stale_id, 7,
        )
        app_token = cfg.get("HERMESLINK_APP_TOKEN", "")
        async with aiohttp.ClientSession() as session:
            async with session.post(
                f"{devhost.gw_base()}/api/v1/media/check",
                json={"sha256": stale_sha},
                headers={"Authorization": f"Bearer {app_token}"},
            ) as resp:
                check_resp = await resp.json()
        check("check answers exists:false for a hash row with no file",
              check_resp.get("exists") is False, f"resp={check_resp}")
        check("check deletes the stale hash row",
              await conn.fetchrow("SELECT 1 FROM media_hashes WHERE sha256 = $1", stale_sha) is None)

        # B. Quarantining an orphan must forget its hash row too (same invariant, janitor side).
        orphan_sha = hashlib.sha256(("janitor-orphan-" + run).encode()).hexdigest()
        await conn.execute(
            "INSERT INTO media_hashes (sha256, media_id, bytes) VALUES ($1, $2, $3)",
            orphan_sha, orphan_id, 20,
        )

        dry = janitor("scan", "--dry-run", "--older-than", OLDER_THAN,
                      "--media-dir", str(media_dir), "--db-url", db_url)
        check("scan --dry-run rc=0", dry.returncode == 0, dry.stderr.strip())
        dry_n = _orphan_count(dry.stdout)
        check("scan --dry-run reports 1 orphan", dry_n == 1,
              f"stdout={dry.stdout.strip()!r} stderr={dry.stderr.strip()!r}")
        check("scan --dry-run reports the orphan's bytes",
              f"bytes={20}" in dry.stdout, dry.stdout.strip())

        before = await _audit_count(conn, orphan_id)
        check("audit has 0 media_quarantine rows for this id before run", before == 0, str(before))

        before_ids: set[str] | None = None
        if INFRA_CHECK.exists():
            before_ids = _infra_orphan_ids(media_dir, devhost.db_name())
            check("infra lists our orphan fixture before janitor runs", orphan_id in before_ids,
                  f"before={len(before_ids)}")

        moved = janitor("run", "--older-than", OLDER_THAN, "--media-dir", str(media_dir),
                        "--db-url", db_url, "--quarantine", str(quarantine_dir))
        check("run rc=0", moved.returncode == 0, moved.stderr.strip())

        quarantined = [p for p in quarantine_dir.iterdir() if p.is_file() and p.suffix != ".name"]
        check("quarantine dir holds exactly 1 media file", len(quarantined) == 1,
              str([p.name for p in quarantine_dir.iterdir()]))
        check("the moved file is the orphan", quarantined and quarantined[0].stem == orphan_id,
              str([p.name for p in quarantined]))

        check("referenced file stays in place", (media_dir / f"{referenced_id}.jpg").exists())
        check("young file stays in place", (media_dir / f"{young_id}.png").exists())
        check(".part file stays in place", (media_dir / f"{part_id}.part").exists())
        check("orphan is gone from media dir", not (media_dir / f"{orphan_id}.pdf").exists())
        check("janitor forgets the quarantined orphan's hash row",
              await conn.fetchrow("SELECT 1 FROM media_hashes WHERE media_id = $1", orphan_id) is None)

        after = await _audit_count(conn, orphan_id)
        check("audit gained exactly 1 media_quarantine row", after == before + 1,
              f"before={before} after={after}")

        # 幂等：再跑一次，文件已不在 media 目录 → 0 个命中，也不再记审计。
        again = janitor("run", "--older-than", OLDER_THAN, "--media-dir", str(media_dir),
                        "--db-url", db_url, "--quarantine", str(quarantine_dir))
        again_n = _orphan_count(again.stdout)
        again_after = await _audit_count(conn, orphan_id)
        check("second run quarantines nothing", again_n == 0, again.stdout.strip())
        check("second run writes no duplicate audit", again_after == after,
              f"after={after} again={again_after}")

        purged = janitor("purge", "--days", "0", "--quarantine", str(quarantine_dir),
                         "--db-url", db_url)
        check("purge rc=0", purged.returncode == 0, purged.stderr.strip())
        remaining = [p for p in quarantine_dir.iterdir()] if quarantine_dir.is_dir() else []
        check("purge --days 0 empties the quarantine dir", remaining == [], str(remaining))

        # 复算同一判据：跑完后媒体目录里"未引用且老"的文件应为 0。
        rescan = janitor("scan", "--dry-run", "--older-than", OLDER_THAN,
                         "--media-dir", str(media_dir), "--db-url", db_url)
        check("post-run rescan reports orphans=0", _orphan_count(rescan.stdout) == 0,
              rescan.stdout.strip())

        if INFRA_CHECK.exists():
            after_ids = _infra_orphan_ids(media_dir, devhost.db_name())
            check("infra no longer lists our orphan fixture", orphan_id not in after_ids,
                  f"after={len(after_ids)}")
            for label, mid in (("referenced", referenced_id), ("young", young_id),
                               ("part", part_id)):
                check(f"infra never lists the {label} fixture as orphan", mid not in after_ids)
            check("janitor introduced no new orphans (after ⊆ before)",
                  after_ids <= (before_ids or set()),
                  f"before={len(before_ids or set())} after={len(after_ids)}")
        else:
            print("skipped: infra check_orphan_media.py not present — rescan assertion stands in")

        # --- #42：更新通道的发布件/补丁不得被当孤儿隔离 ------------------------------
        # 清单由 publish.sh 写、handle_app_version 读；janitor 只扫消息两列会把发布件当孤儿。
        # A：清单 url 引用到的 media id 必须被算进引用集合 → 文件留在 media 目录、不进隔离区。
        # B：同一目录里不被任何东西引用的旧文件 → 必须仍被隔离（防「修成摆设」）。
        manifest_dir.mkdir(parents=True, exist_ok=True)
        app_manifest.write_text(json.dumps({
            "url": f"https://example.test/m/{manifest_ref_id}?exp=9999999999&sig=abc",
            "patch": {"url": f"https://example.test/m/{manifest_ref_id}?exp=9999999999&sig=def"},
        }))
        for mid, data in ((manifest_ref_id, b"r" * 64), (manifest_orphan_id, b"o" * 32)):
            p = manifest_dir / f"{mid}.bin"
            p.write_bytes(data)
            os.utime(p, (old, old))
        mrun = janitor("run", "--older-than", OLDER_THAN, "--media-dir", str(manifest_dir),
                       "--db-url", db_url, "--quarantine", str(manifest_quarantine),
                       "--app-manifest", str(app_manifest))
        check("A/B run rc=0", mrun.returncode == 0, mrun.stderr.strip())
        check("A: manifest-referenced release stays in media dir",
              (manifest_dir / f"{manifest_ref_id}.bin").exists(), mrun.stdout.strip())
        mq = [p for p in manifest_quarantine.iterdir() if p.is_file() and p.suffix != ".name"]
        check("B: unreferenced file is quarantined",
              not (manifest_dir / f"{manifest_orphan_id}.bin").exists() and len(mq) == 1,
              str([p.name for p in mq]))
        check("B: the quarantined file is exactly the unreferenced one",
              bool(mq) and mq[0].stem == manifest_orphan_id, str([p.name for p in mq]))
    finally:
        # 清理：只删本次夹具，绝不 glob 整个 staging 目录。
        for suffix in ("", ".jpg", ".pdf", ".png", ".name", ".part"):
            for mid in (referenced_id, orphan_id, young_id, part_id):
                (media_dir / f"{mid}{suffix}").unlink(missing_ok=True)
        if quarantine_dir.is_dir():
            shutil.rmtree(quarantine_dir, ignore_errors=True)
        if manifest_dir.is_dir():
            shutil.rmtree(manifest_dir, ignore_errors=True)
        app_manifest.unlink(missing_ok=True)
        if manifest_quarantine.is_dir():
            shutil.rmtree(manifest_quarantine, ignore_errors=True)
        await conn.execute("DELETE FROM messages WHERE node_id = $1", node)
        await conn.execute(
            "DELETE FROM audit WHERE tool_name = $1 AND args->>'media_id' = ANY($2::text[])",
            AUDIT_KIND, [referenced_id, orphan_id, young_id, part_id,
                         manifest_ref_id, manifest_orphan_id],
        )
        await conn.execute(
            "DELETE FROM media_hashes WHERE media_id = ANY($1::text[])",
            [referenced_id, orphan_id, young_id, part_id, stale_id,
             manifest_ref_id, manifest_orphan_id],
        )
        await conn.close()

    ok = all(results)
    print("\n", "✅ MEDIA ORPHAN JANITOR OK" if ok else "❌ FAILURES ABOVE")
    return 0 if ok else 1


def _orphan_count(stdout: str) -> int:
    import re
    m = re.search(r"orphans=(\d+)", stdout)
    return int(m.group(1)) if m else -1


def _infra_orphan_ids(media_dir: Path, db_name: str) -> set[str]:
    """跑一次 infra 巡检，返回它列为孤立的 media_id 集合（只读，不改盘）。"""
    import re
    infra_env = os.environ.copy()
    infra_env["HERMESLINK_MEDIA_DIR"] = str(media_dir)
    infra_env["HERMESLINK_DB"] = db_name
    proc = subprocess.run([sys.executable, str(INFRA_CHECK)], capture_output=True,
                          text=True, env=infra_env)
    return set(re.findall(r"ORPHAN\s+(\S+)\s+\d+\s+B", proc.stdout + proc.stderr))


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
