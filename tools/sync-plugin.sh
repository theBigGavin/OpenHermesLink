#!/usr/bin/env bash
# Copy the repo's plugin into the directory Hermes actually loads, and say so when they differ.
#
# The two copies drifted: an edit made in the repo on 2026-10-27 (plugin version reporting) never
# reached ~/.hermes/plugins/hermeslink, so the change was neither live nor verified — it just
# looked like it had been done. Two copies with no link between them is the defect; this script
# is the link.
#
# It deliberately does NOT restart anything. A plugin change only takes effect on
# `hermes-gateway` restart, and restarting the gateway the moment a file is copied would drop
# whatever conversation is in flight. What it leaves behind is the *deployed batch*
# (`<plugin.yaml version>+<sha256(adapter.py)[:8]>`) in the expected file below — the single
# source the gateway's `plugin_expected` reads.
#
# "Did the running process actually load it?" is answered end-to-end by
# `ops/checks/plugin_reported_matches_expected.sh` (each node's self-reported `plugin_version`
# vs the expected string). There is deliberately no on-disk restart marker: M-451 deleted the
# old `~/.hermes/plugins/hermeslink.PENDING-RESTART` because nothing ever cleared it, so after a
# reload it kept claiming "restart pending" — a second source of truth contradicting the gate.
#
#   tools/sync-plugin.sh          # sync if needed
#   tools/sync-plugin.sh --check  # exit 1 if they differ, copy nothing
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
SRC="$REPO/plugin/hermeslink"
DEST="${HERMESLINK_PLUGIN_DIR:-$HOME/.hermes/plugins/hermeslink}"

[[ -d "$SRC" ]] || { echo "!! source plugin missing: $SRC" >&2; exit 1; }
[[ -d "$DEST" ]] || { echo "!! runtime plugin dir missing: $DEST" >&2; exit 1; }

if diff -r -q --exclude=__pycache__ --exclude='*.bak-*' "$SRC" "$DEST" > /dev/null 2>&1; then
    echo "plugin in sync: $DEST"
    exit 0
fi

if [[ "${1:-}" == "--check" ]]; then
    echo "!! runtime plugin differs from the repo: $DEST" >&2
    diff -r -q --exclude=__pycache__ --exclude='*.bak-*' "$SRC" "$DEST" 2>&1 | head -10 >&2
    exit 1
fi

# Keep one rollback copy per day; the old .bak-<stamp> files piling up are noise.
STAMP="$(date +%Y%m%d-%H%M%S)"
cp -a "$DEST/adapter.py" "$DEST/adapter.py.bak-$STAMP" 2>/dev/null || true
rsync -a --delete --exclude=__pycache__ --exclude='*.bak-*' "$SRC"/ "$DEST"/
echo "synced: $SRC -> $DEST"

# Record the deployed batch (A-424): the gateway's `plugin_expected` reads this, not the live repo.
YAML_VER="$(grep -m1 '^version:' "$SRC/plugin.yaml" 2>/dev/null | sed 's/^version:[[:space:]]*//')"
WANT="$(sha256sum "$SRC/adapter.py" | cut -c1-8)"
EXPECTED="${YAML_VER:-unknown}+$WANT"
EXPECTED_FILE="${HERMESLINK_PLUGIN_EXPECTED_FILE:-${HERMES_HOME:-$HOME/.hermes}/hermeslink-plugin-expected}"
mkdir -p "$(dirname "$EXPECTED_FILE")" && printf '%s\n' "$EXPECTED" > "$EXPECTED_FILE"
echo "expected: $EXPECTED -> $EXPECTED_FILE"

echo "loaded? verify end-to-end: ops/checks/plugin_reported_matches_expected.sh (node self-report vs expected)"
