#!/usr/bin/env python3
"""R7 恢复演练：备份的价值只在「能恢复」这一刻存在。

做法：跑一次备份 → **解密** → 恢复进一个临时库 → 按备份时写下的 manifest 逐表对比行数 →
抽样核对最新一条消息的正文 → 删掉临时库。任何一步失败都说明备份不可用，而不是「差不多能用」。

两个刻意的设计（都是踩过的坑）：

* **必须先解密**。备份产物是 `pg_dump -Fc | gpg --symmetric`，直接喂给 pg_restore 的是一段
  密文，它只会报 `relation "nodes" does not exist` —— 门禁把「忘了解密」读成「备份坏了」。
  解密方式与 `gw/tools/backup.sh` 的 verify 段、`gw/tools/restore_drill.sh` 完全一致，
  用同一个 `HERMESLINK_BACKUP_KEY`（默认 ~/.hermes/hermeslink-backup.key）。
* **对比基准是 manifest，不是生产库**。dump 完成到演练开始之间生产库还在写，拿 live 当基准
  会周期性地红；manifest 是 backup.sh 在 dump 那一刻取的行数快照，才是「这一份备份应该
  还原出什么」的权威答案。

    ~/hermes_space/hermeslink/.venv/bin/python gw/tests/backup_restore_test.py
"""

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path("/home/user/hermes_space/hermeslink")
CONTAINER = os.environ.get("HERMESLINK_PG_CONTAINER", "hermeslink-pg")
SRC_DB = os.environ.get("HERMESLINK_PG_DB", "hermeslink")
PG_USER = os.environ.get("HERMESLINK_PG_USER", "hermeslink")
KEY_FILE = Path(os.environ.get("HERMESLINK_BACKUP_KEY", str(Path.home() / ".hermes/hermeslink-backup.key")))
SCRATCH = f"hermeslink_restore_check_{int(time.time())}"
results = []


def check(label, ok, detail=""):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)


def psql(db: str, sql: str) -> str:
    p = subprocess.run(
        ["docker", "exec", CONTAINER, "psql", "-U", PG_USER, "-d", db, "-tAc", sql],
        capture_output=True, text=True, timeout=120,
    )
    if p.returncode != 0:
        raise RuntimeError(p.stderr.strip()[:300])
    return p.stdout.strip()


def read_manifest(dump: Path) -> dict:
    """backup.sh 写在 dump 旁边的 key=value 快照。"""
    m = Path(str(dump) + ".manifest")
    if not m.exists():
        return {}
    out = {}
    for line in m.read_text().splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def decrypt(dump: Path) -> bytes:
    """与 backup.sh / restore_drill.sh 同一口径：gpg --batch --decrypt --passphrase-file。"""
    p = subprocess.run(
        ["gpg", "--batch", "--quiet", "--yes", "--decrypt", "--passphrase-file", str(KEY_FILE), str(dump)],
        capture_output=True, timeout=600,
    )
    if p.returncode != 0:
        raise RuntimeError(p.stderr.decode(errors="replace").strip()[:300])
    return p.stdout


def main() -> int:
    # 1) 与 cron 同一个脚本产出的新备份
    run = subprocess.run([str(REPO / "gw/tools/backup.sh")], capture_output=True, text=True, timeout=600)
    check("backup script succeeds", run.returncode == 0, (run.stderr or run.stdout).strip()[-160:])

    # 备份是加密产物（.dump.gpg）；也认未加密的 .dump，免得老产物被读成「没有备份」。
    # 备份产物自 ed40481 起落在仓外（`$HERMESLINK_BACKUP_DIR`，默认 ~/hermes_space/hermeslink-backups）：
    # 此前默认还指着仓内 backups/，于是这道门禁在「备份成功」之后仍读 0 个文件（2026-11-04 实测）。
    backup_dir = Path(os.environ.get("HERMESLINK_BACKUP_DIR",
                                     str(Path.home() / "hermes_space" / "hermeslink-backups")))
    dumps = sorted(
        [p for p in backup_dir.glob("hermeslink-*.dump*") if not p.name.endswith((".sha256", ".manifest"))],
        key=lambda p: p.stat().st_mtime,
    )
    check("a dump file exists", bool(dumps), str(len(dumps)))
    if not dumps:
        print(f"\n{sum(results)}/{len(results)} passed")
        return 1
    dump = dumps[-1]
    check("the dump is not empty", dump.stat().st_size > 100_000, f"{dump.stat().st_size // 1024} KB")

    manifest = read_manifest(dump)
    check("the dump has a manifest", bool(manifest), str(sorted(manifest)))

    # 2) 解密 —— 直接读密文就是上一版门禁红的那 3 条
    tmp_path = None
    try:
        if dump.name.endswith(".gpg"):
            check("the backup key is present", KEY_FILE.exists(), str(KEY_FILE))
            raw = decrypt(dump)
            fd, tmp_path = tempfile.mkstemp(prefix=".restore-plain-", suffix=".dump", dir=str(backup_dir))
            os.chmod(tmp_path, 0o600)
            with os.fdopen(fd, "wb") as fh:
                fh.write(raw)
            # custom-format 的 pg_dump 以 "PGDMP" 开头；解出来是密文时这一步就会红。
            check("the dump decrypts to a pg_dump archive", raw[:5] == b"PGDMP", raw[:8].hex())
        else:
            check("the dump is plain (no decryption needed)", True, dump.name)

        # 3) 恢复进临时库
        psql("postgres", f"DROP DATABASE IF EXISTS {SCRATCH}")
        psql("postgres", f"CREATE DATABASE {SCRATCH}")
        if tmp_path:
            restore = subprocess.run(
                ["docker", "exec", "-i", CONTAINER, "pg_restore", "-U", PG_USER, "-d", SCRATCH,
                 "--no-owner", "--no-privileges"],
                stdin=open(tmp_path, "rb"), capture_output=True, text=True, timeout=900,
            )
        else:
            restore = subprocess.run(
                ["docker", "exec", "-i", CONTAINER, "pg_restore", "-U", PG_USER, "-d", SCRATCH,
                 "--no-owner", "--no-privileges"],
                stdin=dump.open("rb"), capture_output=True, text=True, timeout=900,
            )
        # pg_restore 在有 extension/owner 告警时退 1；数据是否真的落地由下面的比对回答。
        check("restore completes", restore.returncode in (0, 1), (restore.stderr or "").strip()[-160:])

        # 4) 按 dump 前的 manifest 做**下限**比对（不是 live：dump 之后生产还在写；也不是等号：
        #    backup.sh 先读计数再 dump，归档里可以合理地多出几行，少一行才是要抓的失败）
        wanted = {
            "messages": ("messages", "select count(*) from messages"),
            "max_seq": ("messages.seq", "select coalesce(max(seq),0) from messages"),
            "profiles": ("profiles", "select count(*) from profiles"),
            "devices": ("devices", "select count(*) from devices"),
            "audit": ("audit", "select count(*) from audit"),
        }
        for key, (label, sql) in wanted.items():
            if key not in manifest:
                continue
            dst_text = psql(SCRATCH, sql)
            try:
                ok = bool(dst_text) and int(dst_text) >= int(manifest[key])
            except ValueError:
                ok = False
            check(f"{label}: at least {manifest[key]} rows restored", ok,
                  f"floor={manifest[key]} restored={dst_text or 'empty'}")

        # 5) 抽样：最新一条消息的正文必须一字不差
        if manifest.get("max_seq"):
            seq = manifest["max_seq"]
            src_text = psql(SRC_DB, f"SELECT text FROM messages WHERE seq = {seq}")
            dst_text = psql(SCRATCH, f"SELECT text FROM messages WHERE seq = {seq}")
            check("the newest message survives intact", src_text == dst_text,
                  f"seq={seq} len {len(src_text)} vs {len(dst_text)}")
    finally:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        try:
            psql("postgres", f"DROP DATABASE IF EXISTS {SCRATCH}")
        except Exception as e:  # noqa: BLE001
            print(f"!! could not drop scratch db {SCRATCH}: {e}")
    check("the scratch database is gone",
          psql("postgres", f"SELECT count(*) FROM pg_database WHERE datname='{SCRATCH}'") == "0")

    print(f"\n{sum(results)}/{len(results)} passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
