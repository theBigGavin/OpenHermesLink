#!/usr/bin/env bash
# Delete one conversation from the gateway database — every message and audit row for a single
# (node, profile) pair — after dumping a backup.
#
# Why this exists: the App's contact list previews the LAST message of a conversation, so a single
# probe sent to a real (node, profile) leaves test text sitting on the user's screen forever. Tests
# must use a throwaway namespace, but when something does leak this is the cleanup path.
#
#   gw/tools/purge_conversation.sh node-1 default              # delete messages + audit
#   gw/tools/purge_conversation.sh node-1 default --dry-run    # show what would go
#   gw/tools/purge_conversation.sh ui-probe p --drop-contact      # also remove the contact row
#
# --drop-contact additionally deletes the profiles row, so a probe conversation disappears from the
# App entirely instead of lingering as an empty "No messages yet" row.
set -euo pipefail

NODE="${1:-}"
PROFILE="${2:-}"
FLAG="${3:-}"
DRY=""
DROP_CONTACT=0
for arg in "$FLAG"; do
    case "$arg" in
        --dry-run) DRY="--dry-run" ;;
        --drop-contact) DROP_CONTACT=1 ;;
    esac
done

if [[ -z "$NODE" || -z "$PROFILE" ]]; then
    echo "usage: $0 <node_id> <profile> [--dry-run] [--drop-contact]" >&2
    exit 2
fi

CONTAINER="${HERMESLINK_PG_CONTAINER:-hermeslink-pg}"
DB="${HERMESLINK_PG_DB:-hermeslink}"
USER="${HERMESLINK_PG_USER:-hermeslink}"
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"

psql_run() {
    docker exec -i "$CONTAINER" psql -U "$USER" -d "$DB" -v ON_ERROR_STOP=1 "$@"
}

echo "== counts for ${NODE}/${PROFILE} =="
psql_run -A -F' | ' <<SQL
select 'messages' as what, count(*) from messages where node_id = '${NODE}' and profile = '${PROFILE}'
union all
select 'audit', count(*) from audit where node_id = '${NODE}' and profile = '${PROFILE}';
SQL

if [[ "$DRY" == "--dry-run" ]]; then
    echo "== messages that would be deleted =="
    psql_run -A -F' | ' <<SQL
select seq, direction, left(regexp_replace(coalesce(text, ''), '[\n\r]+', ' / ', 'g'), 60)
from messages where node_id = '${NODE}' and profile = '${PROFILE}' order by seq;
SQL
    echo "(dry run: nothing deleted)"
    exit 0
fi

mkdir -p "$ROOT/backups"
STAMP="$(date +%Y%m%d-%H%M%S)"
BACKUP="$ROOT/backups/purge-${NODE}-${PROFILE}-${STAMP}.sql"
docker exec "$CONTAINER" pg_dump -U "$USER" -d "$DB" -t messages -t audit --data-only > "$BACKUP"
echo "backup: $BACKUP ($(wc -c < "$BACKUP") bytes)"

psql_run <<SQL
begin;
delete from messages where node_id = '${NODE}' and profile = '${PROFILE}';
delete from audit where node_id = '${NODE}' and profile = '${PROFILE}';
$( [[ "$DROP_CONTACT" == "1" ]] && echo "delete from profiles where node_id = '${NODE}' and profile = '${PROFILE}';" )
commit;
SQL

echo "== after =="
psql_run -A -F' | ' <<SQL
select 'messages' as what, count(*) from messages where node_id = '${NODE}' and profile = '${PROFILE}'
union all
select 'audit', count(*) from audit where node_id = '${NODE}' and profile = '${PROFILE}';
SQL
echo "done. The gateway needs no restart; the App picks this up on refresh."
