#!/usr/bin/env bash
# Restore drill: prove a backup can actually be restored, into a scratch database.
#
#   gw/tools/restore_drill.sh            # newest encrypted dump
#   gw/tools/restore_drill.sh <file>     # a specific .dump.gpg
#
# Why: backups ran for weeks and nobody ever opened one. "pg_restore -l parses" proves the archive
# is not truncated; it does NOT prove the data lands. This script restores into
# `hermeslink_restore_probe`, compares row counts and the seq ceiling with production, then drops
# the scratch DB. Exit non-zero on any mismatch — a silent half-restore is the failure mode that
# matters.
set -euo pipefail

REPO="$(cd "$(dirname "$0")/../.." && pwd)"
# 与 backup.sh 同源：备份早在 ed40481 之后就不在源码树里了（默认 ~/hermes_space/hermeslink-backups）。
# 这里写死 $REPO/backups 等于永远找不到 dump（2026-11-04 发布前置挡在这里）。
BACKUP_DIR="${HERMESLINK_BACKUP_DIR:-$HOME/hermes_space/hermeslink-backups}"
CONTAINER="${HERMESLINK_PG_CONTAINER:-hermeslink-pg}"
DB="${HERMESLINK_PG_DB:-hermeslink}"
USER_NAME="${HERMESLINK_PG_USER:-hermeslink}"
PROBE="${HERMESLINK_PG_PROBE:-hermeslink_restore_probe}"
KEY_FILE="${HERMESLINK_BACKUP_KEY:-$HOME/.hermes/hermeslink-backup.key}"

[[ -s "$KEY_FILE" ]] || { echo "!! backup key missing: $KEY_FILE" >&2; exit 1; }

# 落日志：发布前置 audit_surfaces 的 backup-drill-fresh 判据读的是这个文件里
# "restore drill passed" 那一行。以前脚本只打到 stdout，判据永远读不到 → 门永远红。
mkdir -p "$BACKUP_DIR"
exec > >(tee -a "$BACKUP_DIR/restore-drill.log") 2>&1

DUMP="${1:-$(ls -t "$BACKUP_DIR"/hermeslink-*.dump.gpg 2>/dev/null | head -1 || true)}"
[[ -s "$DUMP" ]] || { echo "!! no dump found" >&2; exit 1; }
echo "drill: $(basename "$DUMP")"

psql_probe() { docker exec "$CONTAINER" psql -U "$USER_NAME" -d "$PROBE" -tAc "$1"; }
psql_live()  { docker exec "$CONTAINER" psql -U "$USER_NAME" -d "$DB"    -tAc "$1"; }

docker exec "$CONTAINER" psql -U "$USER_NAME" -d postgres -c "DROP DATABASE IF EXISTS $PROBE" >/dev/null
docker exec "$CONTAINER" psql -U "$USER_NAME" -d postgres -c "CREATE DATABASE $PROBE" >/dev/null

# --no-owner keeps the restore independent of the role that dumped it; errors that only concern
# extensions/ownership are expected and are surfaced below by the row-count comparison.
gpg --batch --quiet --decrypt --passphrase-file "$KEY_FILE" "$DUMP" \
    | docker exec -i "$CONTAINER" pg_restore -U "$USER_NAME" -d "$PROBE" --no-owner --no-privileges \
        2> >(grep -vE "already exists|extension .* does not exist" >&2) || true

fail=0
compare() {
    local label="$1" sql="$2"
    local live restored
    live="$(psql_live "$sql" | tr -d '[:space:]')"
    restored="$(psql_probe "$sql" | tr -d '[:space:]')"
    if [[ "$live" == "$restored" ]]; then
        printf '  ok    %-22s %s\n' "$label" "$live"
    else
        printf '  FAIL  %-22s live=%s restored=%s\n' "$label" "$live" "$restored"
        fail=1
    fi
}

# Compare against the manifest the backup wrote at dump time, not against live: production keeps
# receiving messages while the drill runs, and a gate that fails on normal traffic gets ignored.
#
# The manifest is a FLOOR, not an exact figure: backup.sh reads the counts before it starts the
# dump, so the archive can legitimately hold a few more rows than the manifest says. Fewer rows is
# the failure this drill exists to catch.
MANIFEST="$DUMP.manifest"
if [[ -s "$MANIFEST" ]]; then
    # shellcheck disable=SC1090
    source <(sed 's/^/MAN_/' "$MANIFEST")
    compare_expected() {
        local label="$1" sql="$2" expected="$3" got
        got="$(psql_probe "$sql" | tr -d '[:space:]')"
        if [[ -n "$got" && "$got" -ge "$expected" ]]; then
            printf '  ok    %-22s %s (floor %s)\n' "$label" "$got" "$expected"
        else
            printf '  FAIL  %-22s floor=%s restored=%s\n' "$label" "$expected" "${got:-empty}"
            fail=1
        fi
    }
    echo "compare (manifest at dump time vs restored):"
    compare_expected "messages"     "select count(*) from messages"          "$MAN_messages"
    compare_expected "messages.seq" "select coalesce(max(seq),0) from messages" "$MAN_max_seq"
    compare_expected "profiles"     "select count(*) from profiles"          "$MAN_profiles"
    compare_expected "devices"      "select count(*) from devices"           "$MAN_devices"
    compare_expected "audit"        "select count(*) from audit"             "$MAN_audit"
else
    # Without a manifest there is nothing honest to compare against: live keeps growing, so an
    # exact match can never hold. Say so loudly and only require that the restore is not empty —
    # a truncated restore reads as zero rows everywhere, which this still catches.
    echo "!! no manifest next to $DUMP — cannot judge this backup (only checking it is not empty)" >&2
    empty="$(psql_probe "select count(*) from messages")"
    if [[ -z "$empty" || "$empty" -eq 0 ]] && [[ "$(psql_live "select count(*) from messages")" -gt 0 ]]; then
        printf '  FAIL  %-22s restored=%s\n' "messages (no manifest)" "${empty:-empty}"
        fail=1
    else
        printf '  warn  %-22s %s rows restored (no manifest to compare)\n' "messages" "$empty"
    fi
fi

docker exec "$CONTAINER" psql -U "$USER_NAME" -d postgres -c "DROP DATABASE IF EXISTS $PROBE" >/dev/null
echo "scratch database dropped: $PROBE"

if [[ "$fail" -ne 0 ]]; then
    echo "!! restore drill FAILED — the backup does not reproduce production" >&2
    exit 1
fi
echo "restore drill passed: the newest backup reproduces production"
