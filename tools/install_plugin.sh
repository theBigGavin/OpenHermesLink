#!/usr/bin/env bash
# Deploy the plugin from this repo into the copy Hermes actually loads.
#
# Hermes loads plugins from ~/.hermes/plugins/<name>/, NOT from the project tree. Editing
# plugin/hermeslink/ and restarting the gateway therefore changes nothing — the old copy keeps
# running, and the symptom is a tool or frame that "should" be there simply missing (measured: a
# tool was added, the gateway restarted, and the tool was still absent because the installed copy
# predated the edit by a day).
#
#   tools/install_plugin.sh            # install/refresh, then say whether a restart is needed
#   tools/install_plugin.sh --check    # exit 1 when the installed copy differs from the repo
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SRC="$REPO/plugin/hermeslink"
DST="${HERMES_HOME:-$HOME/.hermes}/plugins/hermeslink"

check_only=0
[[ "${1:-}" == "--check" ]] && check_only=1

if [[ ! -d "$SRC" ]]; then
    echo "!! no plugin source at $SRC" >&2
    exit 1
fi

if [[ ! -d "$DST" ]]; then
    echo "installed copy missing: $DST" >&2
    [[ $check_only == 1 ]] && exit 1
    mkdir -p "$(dirname "$DST")"
fi

# Compare ignoring caches: a stale __pycache__ is not a difference in code.
diff_out="$(diff -rq --exclude='__pycache__' "$SRC" "$DST" 2>&1 || true)"
if [[ -z "$diff_out" ]]; then
    echo "plugin: installed copy matches the repo ($DST)"
    exit 0
fi

if [[ $check_only == 1 ]]; then
    echo "!! installed plugin copy is out of date — run tools/install_plugin.sh, then restart the gateway"
    echo "$diff_out"
    exit 1
fi

echo "$diff_out"
mkdir -p "$DST"
cp -a "$SRC"/. "$DST"/
rm -rf "$DST/__pycache__"
echo "plugin: deployed to $DST"
echo "plugin: RESTART the gateway for it to take effect (plugin register() runs at startup)"
