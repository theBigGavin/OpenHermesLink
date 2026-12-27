#!/usr/bin/env bash
# HermesLink 数据库备份（R7）：custom-format dump + AES-256 加密，保留最近 14 份。
#
#   gw/tools/backup.sh                 # 备份到 backups/，保留最近 14 份
#   gw/tools/backup.sh --verify-only   # 只校验最新一份能否解密并被 pg_restore 读完
#
# 为什么加密：早先这里写着「里面没有凭据」，实测相反——dump 里有 21 条明文设备密钥和明文主
# token，文件权限还是 664（同机任意用户可读）。备份会被拷走、会挂到备份盘，这是凭据最容易外流
# 的一条路。密钥放在本机 ~/.hermes/hermeslink-backup.key（600），与备份分开保管：只拿到备份
# 文件解不开。
#
# 价值全在「能恢复」，所以坚持三件事：pg_dump 退出码、文件非空、**解密后** pg_restore -l 能完整
# 列出目录；任一失败就非零退出，cron 日志会看见。恢复演练见 gw/tools/restore_drill.sh。
set -euo pipefail

REPO="$(cd "$(dirname "$0")/../.." && pwd)"
# 备份不进源码树：default 落到与源码仓同级的 hermeslink-backups（可被 HERMESLINK_BACKUP_DIR 覆盖）。
# 2026-11-03 实测：清仓四小时后 backup.sh 又建了一个 backups/（299 MB），因为默认值还指着仓内。
BACKUP_DIR="${HERMESLINK_BACKUP_DIR:-$HOME/hermes_space/hermeslink-backups}"
CONTAINER="${HERMESLINK_PG_CONTAINER:-hermeslink-pg}"
DB="${HERMESLINK_PG_DB:-hermeslink}"
USER_NAME="${HERMESLINK_PG_USER:-hermeslink}"
KEEP="${HERMESLINK_BACKUP_KEEP:-14}"
KEY_FILE="${HERMESLINK_BACKUP_KEY:-$HOME/.hermes/hermeslink-backup.key}"
STAMP="$(date +%Y%m%d-%H%M%S)"
TARGET="$BACKUP_DIR/hermeslink-$STAMP.dump.gpg"

mkdir -p "$BACKUP_DIR"

if [[ ! -s "$KEY_FILE" ]]; then
    echo "!! backup key missing: $KEY_FILE" >&2
    echo "   openssl rand -base64 48 > $KEY_FILE && chmod 600 $KEY_FILE" >&2
    exit 1
fi
chmod 600 "$KEY_FILE" 2>/dev/null || true

decrypt() { gpg --batch --quiet --yes --decrypt --passphrase-file "$KEY_FILE" "$1"; }

verify() {
    local f="$1"
    [[ -s "$f" ]] || { echo "!! empty dump: $f" >&2; return 1; }
    # Decrypt to a temp file, THEN parse. `pg_restore -l` stops after the table of contents, so a
    # pipe from gpg dies with EPIPE ("error writing to '-'") and fails the check on a perfectly
    # good backup — measured, and it made --verify-only useless.
    local tmp rc=0
    tmp="$(mktemp -p "$BACKUP_DIR" .verify-XXXXXX)"
    chmod 600 "$tmp"
    if ! decrypt "$f" > "$tmp" 2>/dev/null; then rc=1; fi
    if [[ $rc -eq 0 ]] && ! docker exec -i "$CONTAINER" pg_restore -l < "$tmp" > /dev/null 2>&1; then rc=1; fi
    rm -f "$tmp"
    if [[ $rc -ne 0 ]]; then
        echo "!! dump cannot be decrypted or read by pg_restore: $f" >&2
        return 1
    fi
    chmod 600 "$f"
    echo "verified: $(basename "$f") ($(du -h "$f" | cut -f1))"
}

if [[ "${1:-}" == "--verify-only" ]]; then
    latest="$(ls -t "$BACKUP_DIR"/hermeslink-*.dump.gpg 2>/dev/null | head -1 || true)"
    [[ -n "$latest" ]] || { echo "!! no encrypted dump in $BACKUP_DIR" >&2; exit 1; }
    verify "$latest"
    exit $?
fi

# A manifest is written next to every dump. The restore drill and `backup_restore_test.py` compare
# the restored database against THIS, not against live production — live moves on between the dump
# and the drill, and a gate that fails on normal traffic teaches everyone to ignore it.
#
# The counts are read BEFORE the dump on purpose: taken after, they can be one row ahead of the
# file (measured 2026-11-02: manifest audit=38613 vs restored 38612, a single audit row written
# between the dump and the count), which turns "backup is fine" into a flaky red. Read first and
# the numbers are a **floor** — the restore may legitimately hold a few more rows, never fewer.
# `gw/tools/restore_drill.sh` and `gw/tests/backup_restore_test.py` assert `restored >= floor`.
#
# Tables that actually live in the gateway database. `sessions` is the App's local Room table and
# does not exist here — asking for it made this block silently write empty counts.
counts_sql="select (select count(*) from messages)||' '||(select coalesce(max(seq),0) from messages)||' '||(select count(*) from devices)||' '||(select count(*) from audit)||' '||(select count(*) from profiles)"
if ! counts="$(docker exec "$CONTAINER" psql -U "$USER_NAME" -d "$DB" -tAc "$counts_sql")" || [[ -z "$counts" ]]; then
    echo "!! could not read counts for the manifest — refusing to keep a backup nobody can verify" >&2
    exit 1
fi
read -r C_MESSAGES C_SEQ C_DEVICES C_AUDIT C_PROFILES <<< "$counts"

docker exec "$CONTAINER" pg_dump -U "$USER_NAME" -d "$DB" -Fc --no-owner --no-privileges \
    | gpg --batch --quiet --yes --symmetric --cipher-algo AES256 \
        --passphrase-file "$KEY_FILE" -o "$TARGET"
verify "$TARGET"

printf 'messages=%s\nmax_seq=%s\ndevices=%s\naudit=%s\nprofiles=%s\n' \
    "$C_MESSAGES" "$C_SEQ" "$C_DEVICES" "$C_AUDIT" "$C_PROFILES" > "$TARGET.manifest"
chmod 600 "$TARGET.manifest"

# Rotation: keep the newest $KEEP by name sort (timestamped), delete the rest.
ls -t "$BACKUP_DIR"/hermeslink-*.dump.gpg | tail -n "+$((KEEP + 1))" | while read -r old; do
    rm -f "$old" "$old.manifest"
    echo "pruned: $(basename "$old")"
done

echo "backup -> $TARGET"
